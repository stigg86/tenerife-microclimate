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
);
out center tags;"""
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
UA = "tenerife-microclimate/1.0 (https://github.com/Stigg86/tenerife-microclimate; one-off place list)"
RANK = {"city": 0, "town": 1, "village": 2, "suburb": 3, "quarter": 4, "hamlet": 5, "neighbourhood": 6,
        "beach": 7, "peak": 8, "volcano": 8, "locality": 9}


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def fetch():
    body = urllib.parse.urlencode({"data": QUERY}).encode()
    for url in SERVERS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=180) as r:
                    return json.load(r)
            except Exception as e:  # try again, then the next server
                print(f"{url} attempt {attempt + 1}: {e}", file=sys.stderr)
                time.sleep(10 * (attempt + 1))
    sys.exit("Overpass unavailable; place list not rebuilt.")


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
    rows.sort(key=lambda r: (RANK[r[3]], -(r[4] or 0) if r[3] not in ("peak",) else 0, fold(r[0])))
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    counts = {}
    for r in rows:
        counts[r[3]] = counts.get(r[3], 0) + 1
    print(f"Wrote {len(rows)} places to {out_path}: {counts}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "places/places.json")
