#!/usr/bin/env python3
"""Fetch live weather-station readings for Tenerife and write one JSON file.

Sources
- AgroCabildo (Cabildo de Tenerife): https://datos.tenerife.es/api/meteo/latest
  Public, no key. ~68 stations, 10-minute readings.
- AEMET OpenData (optional): set AEMET_API_KEY to add official stations
  such as Izaña, Los Rodeos and Tenerife Sur.

Usage: python scripts/fetch_stations.py <output.json>
Standard library only.
"""
import json
import math
import os
import sys
import time
import http.client
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = "https://datos.tenerife.es/api/meteo/latest"
LOCAL = ZoneInfo("Atlantic/Canary")
UA = "tenerife-microclimate/1.0 (GitHub Actions; open-source weather map)"
WANTED = ("TEMP", "HUM", "WSP", "WDR", "RAIN", "RAD")
BBOX = (27.95, 28.65, -16.98, -16.05)  # lat min, lat max, lon min, lon max
TEIDE = (28.2723, -16.6425)
WORKERS = 4
SENSOR_CACHE_URL = os.environ.get("SENSOR_CACHE_URL", "")
SENSOR_MAP_OUT = None


def log(*a):
    print(*a, file=sys.stderr, flush=True)


_local = threading.local()


def _conn(host):
    pool = getattr(_local, "pool", None)
    if pool is None:
        pool = _local.pool = {}
    c = pool.get(host)
    if c is None:
        c = pool[host] = http.client.HTTPSConnection(host, timeout=45)
    return c


def get_raw(url, tries=5, extra_headers=None):
    """GET with one kept-alive HTTPS connection per thread and host.

    The Cabildo server is slow to accept new TLS handshakes, so reusing
    connections matters far more than parallelism.
    """
    u = urllib.parse.urlsplit(url)
    path = u.path + ("?" + u.query if u.query else "")
    for k in range(tries):
        c = _conn(u.netloc)
        try:
            c.request("GET", path, headers={"User-Agent": UA, "Accept": "application/json", "Connection": "keep-alive", **(extra_headers or {})})
            r = c.getresponse()
            body = r.read()
            if r.status == 200:
                return body
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                return get_raw(urllib.parse.urljoin(url, r.getheader("Location")), tries - 1, extra_headers)
            if r.status in (400, 404, 422):
                return None
            log("HTTP", r.status, url)
            time.sleep(1.5 * 2 ** k)
        except (OSError, http.client.HTTPException) as e:
            try:
                c.close()
            finally:
                _local.pool.pop(u.netloc, None)
            if k == tries - 1:
                log("net error", e, url)
            time.sleep(1 + k)
    return None


def get_json(url, extra_headers=None):
    raw = get_raw(url, extra_headers=extra_headers)
    if raw is None:
        return None
    for enc in ("utf-8", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None


def as_list(x):
    """API responses may be a bare list or wrapped in an object."""
    if x is None:
        return []
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("data", "items", "results", "readings", "stations"):
            if isinstance(x.get(k), list):
                return x[k]
        for v in x.values():
            if isinstance(v, list):
                return v
        return [x]
    return []


def num(v):
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", ".").strip())
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def parse_time(s):
    if not s:
        return None
    s = str(s).strip().replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)  # Cabildo timestamps are UTC
    return d.astimezone(timezone.utc)


def utm_to_latlon(x, y, zone=28):
    """UTM (northern hemisphere, WGS84/REGCAN95) -> lat, lon."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    x -= 500000.0
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
         + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
         + (151 * e1 ** 3 / 96) * math.sin(6 * mu))
    n1 = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
    t1 = math.tan(p) ** 2
    c1 = ep2 * math.cos(p) ** 2
    r1 = a * (1 - e2) / (1 - e2 * math.sin(p) ** 2) ** 1.5
    d = x / (n1 * k0)
    lat = p - (n1 * math.tan(p) / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * ep2) * d ** 4 / 24
                                          + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * ep2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * ep2 + 24 * t1 ** 2) * d ** 5 / 120) / math.cos(p)
    return math.degrees(lat), (zone * 6 - 183) + math.degrees(lon)


def in_tenerife(lat, lon):
    return lat is not None and lon is not None and BBOX[0] <= lat <= BBOX[1] and BBOX[2] <= lon <= BBOX[3]


def zone_for(lat, lon, alt):
    if alt is not None and alt >= 1800:
        return "High mountain"
    dy = lat - TEIDE[0]
    dx = (lon - TEIDE[1]) * math.cos(math.radians(lat))
    ang = (math.degrees(math.atan2(dx, dy)) + 360) % 360  # bearing from Teide
    side = "North" if ang >= 300 or ang < 60 else "East" if ang < 120 else "South" if ang < 240 else "West"
    if lat > 28.47 and lon > -16.30:
        side = "Anaga"
    elif lon > -16.45 and lat < 28.475 and side == "North":
        side = "East"   # Santa Cruz, El Rosario: east-facing, below Anaga
    if lon < -16.80 and lat > 28.28:
        side = "Teno"
    band = "coast" if (alt or 0) < 300 else "hills" if (alt or 0) < 1000 else "uplands"
    return f"{side} {band}" if side not in ("Anaga", "Teno") else side


def nice(s):
    s = " ".join(str(s or "").replace("_", " ").split())
    if not s:
        return ""
    small = {"de", "del", "la", "las", "los", "el", "y"}
    words = s.lower().split()
    return " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(words))


def sun_elevation(lat, lon, t):
    """Solar elevation in degrees (NOAA approximation), t in UTC."""
    doy = t.timetuple().tm_yday
    hour = t.hour + t.minute / 60
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    ha = math.radians((hour * 60 + eqt + 4 * lon) / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return math.degrees(math.asin(max(-1, min(1, cz))))


def sky_of(lat, lon, t, rad, hum, rain1h):
    """Weather symbol from measurements: rain > fog > sun/partly/cloud, or night."""
    if rain1h is not None and rain1h >= 0.2:
        return "rain", None
    elev = sun_elevation(lat, lon, t) if t else -90
    ratio = None
    if rad is not None and elev > 3:
        s = math.sin(math.radians(elev))
        clear = 1098 * s * math.exp(-0.057 / s)  # Haurwitz clear-sky irradiance
        ratio = rad / clear if clear > 20 else None
    if hum is not None and hum >= 97 and (ratio is None or ratio < 0.35):
        return "fog", ratio
    if elev <= -0.83:   # sun below the horizon (allowing for refraction): night
        return "night", None
    if elev <= 3:
        # Sun on the horizon: the clear-sky comparison is unreliable this low, so judge
        # loosely. Any real light means an open sky; none, with damp air, means cloud.
        if rad is None:
            return None, None
        return ("partly" if rad >= 5 or (hum is not None and hum < 80) else "cloud"), None
    if ratio is None:
        return None, None
    if ratio >= 0.7:
        return "sun", ratio
    if ratio >= 0.35:
        return "partly", ratio
    return "cloud", ratio


def fix_article(s):
    """'Victoria de Acentejo (la)' -> 'La Victoria de Acentejo'."""
    import re
    m = re.match(r"^(.*?)\s*\((la|el|los|las)\)$", s or "", re.I)
    return f"{m.group(2).capitalize()} {m.group(1)}" if m else (s or "")


# ---------------------------------------------------------------- AgroCabildo
def cabildo():
    stations = as_list(get_json(f"{BASE}/stations"))
    log(f"Cabildo: {len(stations)} stations listed")
    now = datetime.now(timezone.utc)
    d0 = (now - timedelta(hours=13)).strftime("%Y-%m-%d")
    d1 = (now + timedelta(days=1)).strftime("%Y-%m-%d")  # end date is exclusive

    def find_sensors(obj):
        """Every dict anywhere in the reply that carries a sensor id."""
        found = []
        if isinstance(obj, dict):
            if "id_weatherstationsensor" in obj:
                found.append(obj)
            for v in obj.values():
                found += find_sensors(v)
        elif isinstance(obj, list):
            for v in obj:
                found += find_sensors(v)
        return found

    def kind_of(s):
        text = " ".join(str(s.get(k) or "") for k in ("sensor_alias", "alias", "sensor_name", "name", "unit")).upper()
        alias = str(s.get("sensor_alias") or s.get("alias") or "").upper().strip()
        if alias in WANTED:
            return alias
        rules = [("TEMP", ("TEMP",)), ("HUM", ("HUM",)), ("WDR", ("DIREC", "WDR", "DIR ")),
                 ("WSP", ("VELOC", "WSP", "VIENTO", "WIND")), ("RAIN", ("RAIN", "LLUV", "PRECIP", "PLUV")),
                 ("RAD", ("RAD", "SOLAR"))]
        for k, keys in rules:
            if any(x in text for x in keys):
                if k == "TEMP" and ("SUELO" in text or "SOIL" in text):
                    return None
                return k
        return None

    def sensors_of(st):
        sid = st.get("id_weatherstation")
        info = get_json(f"{BASE}/stations/{sid}/sensors")
        out = {}
        for s in find_sensors(info):
            k = kind_of(s)
            if k and k not in out:
                out[k] = (s.get("id_weatherstationsensor"), str(s.get("unit") or ""))
        return out

    def values_in(obj):
        """Reading dicts anywhere in the reply ({readings:{sensors:[{values:[...]}]}} today)."""
        if isinstance(obj, dict):
            if "observation_date" in obj:
                return [obj]
            return [r for v in obj.values() for r in values_in(v)]
        if isinstance(obj, list):
            return [r for v in obj for r in values_in(v)]
        return []

    def readings(sid, sen):
        reply = get_json(f"{BASE}/readings/station/{sid}/sensor/{sen}/from/{d0}/to/{d1}/1")
        out = []
        for r in values_in(reply):
            t = parse_time(r.get("observation_date"))
            v = num(r.get("validated_value"))
            if v is None:
                v = num(r.get("observation_value"))
            if t and v is not None and t <= now + timedelta(minutes=15):
                out.append((t, v))
        out.sort()
        return out

    cache = {}
    prev = get_json(SENSOR_CACHE_URL) if SENSOR_CACHE_URL else None
    if isinstance(prev, dict) and prev.get("built", "") > (now - timedelta(days=7)).strftime("%Y-%m-%d"):
        cache = {int(k): {a: tuple(v) for a, v in m.items()} for k, m in prev.get("stations", {}).items()}
        log(f"Cabildo: sensor list for {len(cache)} stations taken from cache")

    def sensors_cached(st):
        sid = st.get("id_weatherstation")
        return cache.get(sid) or sensors_of(st)

    with ThreadPoolExecutor(WORKERS) as ex:
        sensor_maps = list(ex.map(sensors_cached, stations))
    global SENSOR_MAP_OUT
    SENSOR_MAP_OUT = {"built": prev.get("built") if cache and isinstance(prev, dict) else now.strftime("%Y-%m-%d"),
                      "stations": {str(st.get("id_weatherstation")): m for st, m in zip(stations, sensor_maps) if m}}

    jobs = []
    for st, sm in zip(stations, sensor_maps):
        for alias, (sen, unit) in sm.items():
            if sen is not None:
                jobs.append((st.get("id_weatherstation"), alias, sen, unit))
    log(f"Cabildo: fetching {len(jobs)} sensor series")
    with ThreadPoolExecutor(WORKERS) as ex:
        series = list(ex.map(lambda j: readings(j[0], j[2]), jobs))

    by_station = {}
    for (sid, alias, _sen, unit), s in zip(jobs, series):
        by_station.setdefault(sid, {})[alias] = (s, unit)

    midnight = datetime.now(LOCAL).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    out = []
    for st in stations:
        sid = st.get("id_weatherstation")
        lat, lon = num(st.get("latitude")), num(st.get("longitude"))
        if not in_tenerife(lat, lon):
            x, y = num(st.get("x_cords")), num(st.get("y_cords"))
            if x and y and x > 1000 and y > 1000:
                lat, lon = utm_to_latlon(x, y)
        if not in_tenerife(lat, lon):
            log("skip (no usable position):", st.get("name"))
            continue
        alt = num(st.get("altitude"))
        data = by_station.get(sid, {})

        def latest(alias):
            s = data.get(alias, ([], ""))[0]
            return s[-1] if s else (None, None)

        tt, t = latest("TEMP")
        if t is None:
            log("skip (no temperature):", st.get("name"))
            continue
        temp_today = [v for (ts, v) in data["TEMP"][0] if ts >= midnight]
        spark_src = [(ts, v) for (ts, v) in data["TEMP"][0] if ts >= tt - timedelta(hours=12)]
        # roughly one point per 30 minutes, always ending on the latest reading
        spark, last = [], None
        for ts, v in reversed(spark_src):
            if last is None or (last - ts) >= timedelta(minutes=29):
                spark.append([ts.strftime("%Y-%m-%dT%H:%MZ"), round(v, 1)])
                last = ts
        spark.reverse()

        _, h = latest("HUM")
        _, w = latest("WSP")
        wunit = data.get("WSP", ([], ""))[1].lower()
        if w is not None and ("m/s" in wunit or "m s" in wunit or wunit in ("ms", "m·s-1")):
            w *= 3.6
        _, wd = latest("WDR")
        rad_t, rad = latest("RAD")
        # A real shower doesn't fall in bright sunshine: drop rain recorded while this
        # station's own light sensor reads 300 W/m² or more (sprinklers, servicing, glitches).
        rad_at = {ts: v for ts, v in data.get("RAD", ([], ""))[0]}
        rain_raw = [(ts, v) for (ts, v) in data.get("RAIN", ([], ""))[0] if ts >= midnight]
        rain_ok = [(ts, v) for ts, v in rain_raw if not (v >= 0.5 and (rad_at.get(ts) or 0) >= 300)]
        if len(rain_ok) < len(rain_raw):
            log(f"rain: ignored {len(rain_raw) - len(rain_ok)} reading(s) in full sun at {st.get('name')}")
        data["RAIN"] = ([x for x in data.get("RAIN", ([], ""))[0] if x[0] < midnight] + rain_ok, data.get("RAIN", ([], ""))[1])
        rain_series = [v for (ts, v) in rain_ok]
        rain = None
        if rain_series:
            rain = sum(v for v in rain_series if v > 0)
            # If the sensor reports a running total instead of 10-minute amounts,
            # the series never drops and summing it overshoots: use the increase.
            rising = all(b >= a for a, b in zip(rain_series, rain_series[1:]))
            if rising and rain_series[-1] > rain_series[0] and rain > 3 * rain_series[-1]:
                rain = rain_series[-1] - rain_series[0]
            rain = round(rain, 1) if rain < 500 else None

        rain1h_s = [v for (ts, v) in data.get("RAIN", ([], ""))[0] if ts > tt - timedelta(minutes=60)]
        rain1h = sum(v for v in rain1h_s if v > 0) if rain1h_s else None
        if rain1h is not None and rain1h > 50:  # running-total sensor: use the increase
            rain1h = rain1h_s[-1] - rain1h_s[0]
        rad_now = rad if rad is not None and rad_t and rad_t > tt - timedelta(hours=1) else None
        sky, clear_ratio = sky_of(lat, lon, tt, rad_now, h, rain1h)
        code = str(st.get("name") or st.get("weatherstation_name") or sid)
        muni = st.get("municipality_name") or st.get("municipality")
        muni_s = fix_article(nice(muni if isinstance(muni, str) else ""))
        # codes like "Siete_Fuentes" or "Teno_Alto" are real place names; "TACORTH" isn't
        readable = any(ch.islower() for ch in code) and not code.lower().startswith("imetos")
        name = (fix_article(nice(st.get("locality"))) or (nice(code) if readable else "") or muni_s or nice(code))
        out.append({
            "id": f"cab-{sid}", "src": "AgroCabildo", "code": code, "name": name,
            "muni": muni_s,
            "lat": round(lat, 5), "lon": round(lon, 5), "alt": round(alt) if alt is not None else None,
            "zone": zone_for(lat, lon, alt),
            "time": tt.strftime("%Y-%m-%dT%H:%MZ"),
            "t": round(t, 1), "h": round(h) if h is not None else None,
            "w": round(w, 1) if w is not None else None, "wd": round(wd) if wd is not None else None,
            "rad": round(rad) if rad is not None and rad_t and rad_t > tt - timedelta(hours=1) else None,
            "rain": rain, "rain1h": round(rain1h, 1) if rain1h is not None else None,
            "sky": sky, "clear": round(clear_ratio * 100) if clear_ratio is not None else None,
            "tmin": round(min(temp_today), 1) if temp_today else None,
            "tmax": round(max(temp_today), 1) if temp_today else None,
            "spark": spark,
        })
    return out


# ---------------------------------------------------------------- airports (METAR)
AIRPORTS = {"GCXO": "Tenerife Norte airport (Los Rodeos)", "GCTS": "Tenerife Sur airport"}
AIRPORT_MUNI = {"GCXO": "San Cristóbal de La Laguna", "GCTS": "Granadilla de Abona"}
COVER = {"SKC": "clear", "CLR": "clear", "NSC": "no significant cloud", "CAVOK": "clear", "FEW": "a few clouds",
         "SCT": "scattered cloud", "BKN": "broken cloud", "OVC": "overcast", "OVX": "sky hidden"}


def metar():
    """Airport weather reports from aviationweather.gov (free, no key)."""
    rows = as_list(get_json("https://aviationweather.gov/api/data/metar?ids=" + ",".join(AIRPORTS) + "&format=json&hours=3"))
    latest = {}
    for r in rows:
        k = r.get("icaoId")
        if k in AIRPORTS and (k not in latest or (r.get("reportTime") or "") > (latest[k].get("reportTime") or "")):
            latest[k] = r
    out = []
    for icao, r in latest.items():
        t, dp = num(r.get("temp")), num(r.get("dewp"))
        lat, lon, alt = num(r.get("lat")), num(r.get("lon")), num(r.get("elev"))
        tt = parse_time(r.get("reportTime"))
        if t is None or not tt or not in_tenerife(lat, lon):
            continue
        h = None
        if dp is not None:  # Magnus formula
            h = round(100 * math.exp(17.625 * dp / (243.04 + dp)) / math.exp(17.625 * t / (243.04 + t)))
        kt, gk = num(r.get("wspd")), num(r.get("wgst"))
        wdir = r.get("wdir")
        clouds = r.get("clouds") or []
        layers = ", ".join(f'{COVER.get(c.get("cover"), c.get("cover"))} at {int(c["base"]):,} ft'
                           for c in clouds if c.get("base") is not None)
        cover = r.get("cover") or (clouds[-1].get("cover") if clouds else "")
        if "CAVOK" in (r.get("rawOb") or ""):
            cover, layers = "CAVOK", "clear (CAVOK)"
        wx = (r.get("wxString") or "").upper()
        elev = sun_elevation(lat, lon, tt)
        if any(x in wx for x in ("RA", "DZ", "SH", "TS", "GR")):
            sky = "rain"
        elif "FG" in wx or ("BR" in wx and cover in ("BKN", "OVC", "OVX")):
            sky = "fog"
        elif elev <= 3:
            sky = "night"
        elif cover in ("BKN", "OVC", "OVX"):
            sky = "cloud"
        elif cover == "SCT":
            sky = "partly"
        else:
            sky = "sun"
        out.append({
            "id": f"metar-{icao}", "src": "Airport", "code": icao, "name": AIRPORTS[icao], "muni": AIRPORT_MUNI.get(icao, ""),
            "lat": round(lat, 5), "lon": round(lon, 5), "alt": round(alt) if alt is not None else None,
            "zone": zone_for(lat, lon, alt), "time": tt.strftime("%Y-%m-%dT%H:%MZ"),
            "t": t, "h": h, "w": round(kt * 1.852, 1) if kt is not None else None,
            "wd": wdir if isinstance(wdir, (int, float)) else None,
            "gust": round(gk * 1.852) if gk else None,
            "rad": None, "rain": None, "rain1h": None, "sky": sky, "clear": None,
            "cloud": layers or COVER.get(cover, ""), "wx": wx or None, "raw": r.get("rawOb"),
            "layers": [[c.get("cover"), round(int(c["base"]) * 0.3048)] for c in clouds if c.get("base") is not None],
            "cover": "CAVOK" if cover == "CAVOK" else (cover or None),
            "tmin": None, "tmax": None,
            "spark": [[parse_time(x.get("reportTime")).strftime("%Y-%m-%dT%H:%MZ"), num(x.get("temp"))]
                      for x in sorted(rows, key=lambda x: x.get("reportTime") or "")
                      if x.get("icaoId") == icao and parse_time(x.get("reportTime")) and num(x.get("temp")) is not None],
        })
    log(f"Airports: {len(out)} METAR reports")
    return out


# ---------------------------------------------------------------- AEMET
def aemet():
    raw_key = "".join(os.environ.get("AEMET_API_KEY", "").split())  # drop line breaks from copy-paste
    if not raw_key:
        return []
    import re
    tokens = re.findall(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", raw_key)  # AEMET keys are JWTs
    key = tokens[0] if tokens else raw_key
    log(f"AEMET: secret is {len(raw_key)} chars; found {len(tokens)} key-shaped token(s); using {len(key)} chars"
        + (f"; distinct tokens: {len(set(tokens))}" if tokens else "; starts with " + repr(raw_key[:3])))
    meta = (get_json("https://opendata.aemet.es/opendata/api/observacion/convencional/todas", {"api_key": key})
            or get_json("https://opendata.aemet.es/opendata/api/observacion/convencional/todas?api_key=" + urllib.parse.quote(key)))
    if not meta or not meta.get("datos"):
        log("AEMET: no data link:", (meta or {}).get("estado"), (meta or {}).get("descripcion"))
        return []
    rows = as_list(get_json(meta["datos"]))
    midnight = datetime.now(LOCAL).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    groups = {}
    for r in rows:
        lat, lon = num(r.get("lat")), num(r.get("lon"))
        if in_tenerife(lat, lon) and r.get("ta") is not None:
            groups.setdefault(r.get("idema"), []).append(r)
    out = []
    for idema, rs in groups.items():
        rs.sort(key=lambda r: r.get("fint") or "")
        r = rs[-1]
        tt = parse_time(r.get("fint"))
        lat, lon, alt = num(r.get("lat")), num(r.get("lon")), num(r.get("alt"))
        today = [x for x in rs if (parse_time(x.get("fint")) or tt) >= midnight]
        temps = [num(x.get("ta")) for x in today if num(x.get("ta")) is not None]
        w = num(r.get("vv"))
        rain = [num(x.get("prec")) for x in today if num(x.get("prec")) is not None]
        out.append({
            "id": f"aemet-{idema}", "src": "AEMET", "code": idema, "name": nice(r.get("ubi")),
            "muni": "", "lat": round(lat, 5), "lon": round(lon, 5), "alt": round(alt) if alt is not None else None,
            "zone": zone_for(lat, lon, alt), "time": tt.strftime("%Y-%m-%dT%H:%MZ") if tt else None,
            "t": round(num(r.get("ta")), 1), "h": round(num(r.get("hr"))) if num(r.get("hr")) is not None else None,
            "w": round(w * 3.6, 1) if w is not None else None,
            "wd": round(num(r.get("dv"))) if num(r.get("dv")) is not None else None,
            "rad": None, "rain": round(sum(rain), 1) if rain else None,
            "rain1h": num(r.get("prec")),
            "sky": sky_of(lat, lon, tt, None, num(r.get("hr")), num(r.get("prec")))[0], "clear": None,
            "tmin": min(temps) if temps else None, "tmax": max(temps) if temps else None,
            "spark": [[parse_time(x.get("fint")).strftime("%Y-%m-%dT%H:%MZ"), num(x.get("ta"))]
                      for x in rs[-12:] if parse_time(x.get("fint")) and num(x.get("ta")) is not None],
        })
    log(f"AEMET: {len(out)} Tenerife stations")
    return out


# If the Cabildo server has a bad moment, keep its stations from the last good update
# instead of publishing a map with only the airports. Their reading times stay as they
# were, so the page shows them as late (hollow dots) if the outage lasts over 2 hours.
PREV_DATA_URL = os.environ.get("PREV_DATA_URL", "")
MIN_CABILDO = 30   # a normal update has about 65-67


def previous_stations():
    if not PREV_DATA_URL:
        return []
    d = get_json(f"{PREV_DATA_URL}?t={int(time.time())}")
    return d.get("stations", []) if isinstance(d, dict) else []


def carry_over(fresh, prev, src, max_age_h):
    have = {s["id"] for s in fresh}
    now = datetime.now(timezone.utc)
    out = []
    for s in prev:
        t = parse_time(s.get("time"))
        if s.get("src") == src and s.get("id") not in have and t and now - t < timedelta(hours=max_age_h):
            out.append(s)
    return out


def flag_lonely_rain(stations):
    """Mark a rain total as unconfirmed when it's far above every station within 15 km."""
    def km(a, b):
        return math.hypot(a["lat"] - b["lat"], (a["lon"] - b["lon"]) * math.cos(math.radians(a["lat"]))) * 111.2
    for s in stations:
        r = s.get("rain")
        if r is None or r < 3:
            continue
        near = [o.get("rain") for o in stations if o is not s and o.get("rain") is not None and km(s, o) <= 15]
        if len(near) >= 2 and r > 5 * max(max(near), 0.2):
            s["rain_flag"] = "unconfirmed"
            log(f"rain: {s['name']} {r} mm unconfirmed (nearby max {max(near)} mm)")


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: fetch_stations.py <output.json>")
    try:
        cab = cabildo()
    except Exception as e:
        log("Cabildo failed:", e)
        cab = []
    try:
        air = metar()
    except Exception as e:
        log("metar failed:", e)
        air = []
    try:
        aem = aemet()
    except Exception as e:  # optional
        log("aemet failed:", e)
        aem = []

    prev = None
    if len(cab) < MIN_CABILDO:
        prev = previous_stations()
        kept = carry_over(cab, prev, "AgroCabildo", 24)
        log(f"Cabildo returned only {len(cab)} stations; keeping {len(kept)} from the previous update")
        cab += kept
        if len(cab) < MIN_CABILDO:
            sys.exit("Cabildo data missing and no usable previous copy; keeping the previous deploy.")
    if not air:
        prev = prev if prev is not None else previous_stations()
        kept = carry_over(air, prev, "Airport", 6)
        if kept:
            log(f"No airport reports; keeping {len(kept)} from the previous update")
        air += kept

    stations = cab + air + aem
    flag_lonely_rain(stations)
    names = {}
    for s in stations:
        names[s["name"]] = names.get(s["name"], 0) + 1
    for s in stations:
        if names[s["name"]] > 1:
            code = s["code"]
            import re
            core = re.sub(r"(_MA|_N|TH|0\d|_\d+)$", "", code).replace("_", " ").strip()
            if core.lower().startswith("imetos "):
                core = core[7:]
            wordy = ("_" in code or any(ch.islower() for ch in code)) and not core.upper().endswith("TH")
            if wordy and len(core) >= 4 and core.replace(" ", "").isalpha():
                s["name"] = nice(core) + (f', {s["muni"] or s["name"]}' if (s["muni"] or s["name"]).lower() != nice(core).lower() else "")
            else:
                s["name"] = f'{s["name"]} ({code})'
    doc = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(stations),
        "stations": sorted(stations, key=lambda s: s["name"]),
    }
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    if SENSOR_MAP_OUT and SENSOR_MAP_OUT["stations"]:
        with open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "sensors.json"), "w", encoding="utf-8") as f:
            json.dump(SENSOR_MAP_OUT, f, separators=(",", ":"))
    log(f"Wrote {len(stations)} stations to {sys.argv[1]}")


if __name__ == "__main__":
    main()
