#!/usr/bin/env python3
"""Open the live page in headless Chromium and print what a visitor would get."""
import sys
from playwright.sync_api import sync_playwright

url = (sys.argv[1] if len(sys.argv) > 1 else "") or "https://stigg86.github.io/tenerife-microclimate/"
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, vp in (("phone", {"width": 390, "height": 844}), ("desktop", {"width": 1280, "height": 900})):
        pg = b.new_page(viewport=vp)
        errs, failed = [], []
        pg.on("console", lambda m: m.type in ("error", "warning") and errs.append(f"{m.type}: {m.text}"))
        pg.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        pg.on("requestfailed", lambda r: failed.append(f"{r.url[:110]} {r.failure}"))
        pg.on("response", lambda r: r.status >= 400 and failed.append(f"{r.status} {r.url[:110]}"))
        pg.goto(url, wait_until="networkidle", timeout=60000)
        pg.locator("#map").scroll_into_view_if_needed()
        pg.wait_for_timeout(4000)
        info = pg.evaluate("""() => ({
          leaflet: typeof L !== 'undefined' && !!L.version, version: window.L && L.version,
          mapBox: (()=>{const r=document.querySelector('#map').getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]})(),
          tilesLoaded: document.querySelectorAll('.leaflet-tile-loaded').length,
          tilesTotal: document.querySelectorAll('.leaflet-tile').length,
          markers: document.querySelectorAll('.st').length,
          symbols: [...document.querySelectorAll('#ikey span')].map(e=>e.textContent),
          stamp: document.querySelector('#stamp')?.textContent,
          here: document.querySelector('#here')?.textContent?.slice(0,140),
          mapMsg: document.querySelector('.mapmsg')?.textContent || null })""")
        print(f"== {name}: {info}")
        if name == "phone":  # drop a test pin near Los Cristianos and report what the panel says
            pg.evaluate("window.__mct.dropPin(28.052, -16.716)")  # Los Cristianos
            pg.wait_for_timeout(9000)
            print("  pin panel:", [x for x in pg.inner_text("#panel").split("\n") if x.strip()][:5])
            print("  pin forecast:", pg.inner_text("#fc").split("\n")[:3] if pg.locator("#fc").count() else "none")
            for code in ("SANTA_CRUZ", "ALCALA", "GCXO"):  # what the Station block really shows
                pg.evaluate("document.getElementById('px')?.click()")
                st = pg.evaluate(f"(async()=>{{const d=await (await fetch('data/latest.json?'+Date.now())).json();return d.stations.find(s=>s.code==='{code}')}})()")
                if not st:
                    print(f"  muni {code}: station not in data"); continue
                pg.evaluate("n=>{const r=[...document.querySelectorAll('#rows tr')].find(r=>r.querySelector('td')&&r.querySelector('td').firstChild&&r.querySelector('td').firstChild.textContent===n);r&&r.click()}", st["name"])
                pg.wait_for_timeout(600)
                rows = pg.evaluate("[...document.querySelectorAll('#panel dl.rows dt')].map(dt=>[dt.textContent, dt.nextElementSibling&&dt.nextElementSibling.textContent, dt.nextElementSibling&&getComputedStyle(dt.nextElementSibling).color])")
                print(f"  muni {code}: data={st.get('muni')!r} panel={[r for r in rows if r[0] in ('Municipality','Municipio')]}")
            pg.evaluate("document.getElementById('px')?.click()")
            pg.fill("#town", "masca")
            pg.wait_for_timeout(1500)
            print("  search 'masca':", pg.inner_text("#townlist").replace("\n", " | ")[:200])
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(5000)
            print("  search pick panel:", [x for x in pg.inner_text("#panel").split("\n") if x.strip()][:5])
            pg.wait_for_timeout(4000)
            print("  forecast:", pg.inner_text("#fc").replace("\n", " | ")[:220] if pg.locator("#fc").count() else "none")
        for e in errs[:15]:
            print("  console", e)
        for f in failed[:15]:
            print("  failed ", f)
        import base64
        for k in (("map", "sat", "osm") if name == "phone" else ("map",)):
            pg.click(f'.bases button[data-b="{k}"]')
            pg.wait_for_timeout(3500)
            shot = pg.locator(".mapwrap").screenshot(type="jpeg", quality=50)
            print(f"SHOT-{name}-{k}:" + base64.b64encode(shot).decode())
        srcs = pg.evaluate("[...new Set([...document.querySelectorAll('.leaflet-tile')].map(i=>i.src.split('/').slice(0,5).join('/')))]")
        print("  tile sources:", srcs)
    b.close()
