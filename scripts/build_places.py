#!/usr/bin/env python3
"""Build places/places.json: named towns, villages, neighbourhoods and peaks in Tenerife.

Source: OpenStreetMap via the Overpass API (run occasionally, not on every update).
Output: a compact JSON array of [name, lat, lon, kind, extra], where extra is the
height in metres for peaks and the population (if tagged) for settlements.
"""
import json
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

BBOX = "27.98,-16.95,28.62,-16.08"  # Tenerife only (La Gomera and Gran Canaria fall outside)
QUERY = f"""[out:json][timeout:120];
(
  node["place"~"^(city|town|village|hamlet|suburb|quarter|neighbourhood|locality)$"]["name"]({BBOX});
  node["natural"~"^(peak|volcano)$"]["name"]({BBOX});
  node["natural"="beach"]["name"]({BBOX});
  way["natural"="beach"]["name"]({BBOX});
  relation["boundary"="administrative"]["admin_level"="8"]["name"]({BBOX});
);
out center tags;"""
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
GEONAMES = "https://download.geonames.org/export/dump/ES.zip"
LAT0, LON0, LAT1, LON1 = 27.98, -16.95, 28.62, -16.08
UA = "tenerife-microclimate/1.0 (https://github.com/Stigg86/tenerife-microclimate; one-off place list)"
# Common short names people type, mapped to the place they mean.
ALIASES = [["La Laguna", 28.4874, -16.3159, "town", None], ["Santa Cruz", 28.4636, -16.2518, "city", None],
           ["Puerto Cruz", 28.4140, -16.5480, "town", None], ["Las Américas", 28.0602, -16.7310, "suburb", None]]
RANK = {"municipality": 1, "city": 0, "town": 1, "village": 2, "suburb": 3, "quarter": 4, "hamlet": 5, "neighbourhood": 6,
        "beach": 7, "peak": 8, "volcano": 8, "locality": 9}


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def fetch():
    body = urllib.parse.urlencode({"data": QUERY}).encode()
    for url in SERVERS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": UA, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=180) as r:
                    data = json.load(r)
                if data.get("elements"):
                    print(f"Overpass OK via {url}: {len(data['elements'])} elements")
                    return data
            except Exception as e:  # try again, then the next server
                print(f"{url} attempt {attempt + 1}: {e}", file=sys.stderr)
            time.sleep(8 * (attempt + 1))
    print("All Overpass servers failed; falling back to GeoNames", file=sys.stderr)
    return geonames()


def geonames():
    """Same shape as an Overpass reply, built from the GeoNames Spain dump."""
    import io
    import zipfile
    req = urllib.request.Request(GEONAMES, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=300) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    els = []
    with z.open("ES.txt") as f:
        for raw in io.TextIOWrapper(f, encoding="utf-8"):
            c = raw.rstrip("\n").split("\t")
            if len(c) < 17:
                continue
            lat, lon = float(c[4]), float(c[5])
            if not (LAT0 <= lat <= LAT1 and LON0 <= lon <= LON1):
                continue
            fcl, code, pop = c[6], c[7], int(c[14] or 0)
            ele = c[15] or c[16]
            tags = {"name": c[1]}
            if fcl == "P":
                if code in ("PPLC", "PPLA", "PPLA2") or pop >= 50000:
                    tags["place"] = "city" if pop >= 50000 else "town"
                elif code in ("PPLA3", "PPLA4") or pop >= 2000:
                    tags["place"] = "town"
                elif code == "PPLX":
                    tags["place"] = "suburb"
                elif code == "PPLL":
                    tags["place"] = "hamlet"
                else:
                    tags["place"] = "village"
                if pop:
                    tags["population"] = str(pop)
            elif code in ("PK", "MT", "VLC", "CONE", "CRTR"):
                tags["natural"] = "peak"
                if ele and ele != "-9999":
                    tags["ele"] = ele
            elif code == "ADM3":
                tags["boundary"] = "administrative"
            elif code == "BCH":
                tags["natural"] = "beach"
            else:
                continue
            els.append({"type": "node", "lat": lat, "lon": lon, "tags": tags})
    print(f"GeoNames: {len(els)} places in Tenerife")
    if not els:
        sys.exit("No places found; place list not rebuilt.")
    return {"elements": els}


def main(out_path):
    data = fetch()
    rows, seen = [], set()
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        name = (tags.get("name") or "").strip()
        lat = el.get("lat", el.get("center", {}).get("lat"))
        lon = el.get("lon", el.get("center", {}).get("lon"))
        if not name or lat is None or lon is None:
            continue
        kind = tags.get("place") or tags.get("natural")
        if tags.get("boundary") == "administrative":
            kind = "municipality"
        if kind not in RANK:
            continue
        extra = None
        if kind in ("peak", "volcano"):
            try:
                extra = round(float(str(tags.get("ele", "")).replace(",", ".").split()[0]))
            except (ValueError, IndexError):
                extra = None
            if extra is not None and extra < 300:
                continue  # skip small coastal hills
        else:
            try:
                extra = int(str(tags.get("population", "")).replace(".", "").replace(",", ""))
            except ValueError:
                extra = None
        key = (fold(name), round(lat, 2), round(lon, 2))
        if key in seen:
            continue
        seen.add(key)
        rows.append([name, round(lat, 5), round(lon, 5), "peak" if kind == "volcano" else kind, extra])
    names = {fold(r[0]) for r in rows}
    for a in ALIASES:
        if fold(a[0]) not in names:
            rows.append(a)
    # a municipality that shares its name with a town/village we already have is redundant
    settled = {fold(r[0]) for r in rows if r[3] != "municipality"}
    rows = [r for r in rows if not (r[3] == "municipality" and fold(r[0]) in settled)]
    rows.sort(key=lambda r: (RANK[r[3]], -(r[4] or 0) if r[3] not in ("peak",) else 0, fold(r[0])))
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    counts = {}
    for r in rows:
        counts[r[3]] = counts.get(r[3], 0) + 1
    print(f"Wrote {len(rows)} places to {out_path}: {counts}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "places/places.json")
