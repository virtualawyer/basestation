#!/usr/bin/env python3
"""BaseStation weather download. Three slots a day, only when the uplink answers.

Fetches a forecast (Open-Meteo), an optional national bulletin, the NHC tropical outlook in
season, a GOES-East still and RainViewer satellite + radar tiles for the map
bbox; writes one run folder under the weather root, points `latest` at it,
posts a 200-byte digest to Mesher's weather group, prunes old runs.
Standard library only. Every product fails on its own; the run keeps the rest.

Position: the GPS fix from the console's node.json; without a current fix, the last
good fix (remembered in state.json, so it survives restarts); with none ever, the
configured point. The digest names the nearest place from towns.json (built from the
node's offline map by tools/build_towns.py). When the node has moved more than
move_km since the forecast was made, the next tick refreshes the forecast and the
digest in place (no tiles), at most once per move_min_interval.

    basestation_weather.py            # run if the current slot has no success yet, or the node moved
    basestation_weather.py --now      # run regardless of slot (so does a file named "force" in the root)
    basestation_weather.py --check    # say what it would do, touch nothing
"""
import argparse
import datetime as dt
import html
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

VERSION = "0.5.2"
UA = "BaseStation-weather/" + VERSION + " (off-grid node; three fetches a day)"
DEFAULTS = {
    "root": os.environ.get("WEATHER_ROOT", "/srv/local/weather"),
    "node_json": os.environ.get("NODE_JSON", "/opt/meshpi/state/maps/viewer/node.json"),
    "tiles_json": os.environ.get("TILES_JSON", "/srv/local/maps/tiles.json"),
    "towns_json": os.environ.get("TOWNS_JSON", os.path.join(os.path.dirname(os.path.abspath(__file__)), "towns.json")),
    # Fallback point, used only until the GPS has ever had a fix: set WEATHER_LAT / WEATHER_LON to your area.
    "lat": float(os.environ.get("WEATHER_LAT") or 0.0), "lon": float(os.environ.get("WEATHER_LON") or 0.0),
    "fix_fresh_s": 900,                          # node.json older than this = the console stopped writing; its fix is not current
    "move_km": 20.0,                             # refresh the forecast when the node is this far from where it was made
    "move_min_interval": 3600,                   # seconds between move refreshes (each one may post to the mesh)
    # Satellite/radar tile area when the offline map has none (tiles.json): WEATHER_BBOX=W,S,E,N,
    # else 5 degrees around the fallback point.
    "bbox": [float(v) for v in os.environ["WEATHER_BBOX"].split(",")] if os.environ.get("WEATHER_BBOX") else
            [float(os.environ.get("WEATHER_LON") or 0.0) - 5, float(os.environ.get("WEATHER_LAT") or 0.0) - 5,
             float(os.environ.get("WEATHER_LON") or 0.0) + 5, float(os.environ.get("WEATHER_LAT") or 0.0) + 5],
    "zooms": [5, 6, 7],                          # RainViewer's public tiles stop at 7 (zoom 8 is a placeholder image)
    "tz": os.environ.get("WEATHER_TZ", "UTC"),    # the download slots below are in this time zone
    "slots": ["05:30", "11:30", "17:30"],
    "keep_runs": 6,
    "mesher_url": os.environ.get("MESHER_URL") or os.environ.get("COURIER_URL") or "http://127.0.0.1:8777",
    "mesher_key": os.environ.get("MESHER_API_KEY") or os.environ.get("COURIER_API_KEY", ""),   # Mesher was Courier until 2026-10-19
    "group": "weather",
    "digest_max": 200,
    "goes_url": "https://cdn.star.nesdis.noaa.gov/GOES19/ABI/SECTOR/cam/GEOCOLOR/1000x1000.jpg",
    # Optional national weather bulletin page (HTML; kept from "Válido" on). Empty = skipped.
    "imn_url": os.environ.get("WEATHER_BULLETIN_URL", ""),
    "nhc_urls": {"atlantic": "https://www.nhc.noaa.gov/text/MIATWOAT.shtml", "pacific": "https://www.nhc.noaa.gov/text/MIATWOEP.shtml"},
    "rainviewer_url": "https://api.rainviewer.com/public/weather-maps.json",
    # NASA GIBS WMTS, Web Mercator: z/row/col, "default" time = the latest frame. GoogleMapsCompatible_Level<n>
    # holds zooms 0 to n-1; asking for more returns a "Zoom Level Not Supported" PNG, hence maxzoom per layer.
    "gibs_url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/{layer}/default/default/GoogleMapsCompatible_Level{level}/{z}/{y}/{x}.png",
    # Every selectable map layer, in menu order. GIBS layers name their matrix level; RainViewer stops at zoom 7.
    # period_min: the layer's cadence. Frames are tried newest-first from now, up to lookback slots back (GOES publishes
    # about an hour late, IMERG 30-min about four hours late), until max_frames exist. The map plays them as a loop.
    "max_frames": 6,
    "lookback_slots": 14,
    "layers": [
        {"key": "geocolor", "name": "GeoColor (true color, IR at night)", "source": "gibs", "layer": "GOES-East_ABI_GeoColor", "level": 7, "period_min": 10},
        {"key": "ir", "name": "Clean infrared, band 13 (cloud tops)", "source": "gibs", "layer": "GOES-East_ABI_Band13_Clean_Infrared", "level": 6, "period_min": 10},
        {"key": "rain30", "name": "Rain rate, IMERG 30 min", "source": "gibs", "layer": "IMERG_Precipitation_Rate_30min", "level": 6, "period_min": 30, "lookback_slots": 20},
        {"key": "rainday", "name": "Rain rate, IMERG daily", "source": "gibs", "layer": "IMERG_Precipitation_Rate", "level": 6, "period_min": 0},
        {"key": "airmass", "name": "Air mass RGB", "source": "gibs", "layer": "GOES-East_ABI_Air_Mass", "level": 6, "period_min": 10},
        {"key": "visible", "name": "Red visible, band 2 (day only)", "source": "gibs", "layer": "GOES-East_ABI_Band2_Red_Visible_1km", "level": 7, "period_min": 10},
        {"key": "dust", "name": "Dust RGB", "source": "gibs", "layer": "GOES-East_ABI_Dust", "level": 7, "period_min": 10},
        {"key": "fire", "name": "Fire temperature RGB", "source": "gibs", "layer": "GOES-East_ABI_FireTemp", "level": 7, "period_min": 10},
        {"key": "radar", "name": "Radar, RainViewer (no station near here)", "source": "rainviewer", "product": "radar", "maxzoom": 7},
        {"key": "infrared", "name": "Infrared, RainViewer", "source": "rainviewer", "product": "satellite", "maxzoom": 7},
    ],
    "openmeteo_url": "https://api.open-meteo.com/v1/forecast",
    "season": [6, 11],                           # NHC outlook months, inclusive
    "tile_pause": 0.05,
}
RUN_LOG = []


def log(msg):
    line = time.strftime("%H:%M:%S ") + msg
    RUN_LOG.append(line)
    print(line, flush=True)


# ----------------------------------------------------------------- fetching --

def http_get(url, timeout=20, binary=False):
    """GET with a short timeout. Returns bytes or text; raises on any failure."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return data if binary else data.decode("utf-8", "replace")


def uplink_up(cfg, fetch):
    """The gate: one small request to the forecast API. Anything but an answer means no uplink."""
    try:
        fetch(cfg["openmeteo_url"] + "?latitude=10&longitude=-85&current=temperature_2m", timeout=8)
        return True
    except Exception as e:  # noqa: BLE001
        log(f"uplink down: {type(e).__name__}: {str(e)[:80]}")
        return False


# ------------------------------------------------------------------ helpers --

def strip_html(s):
    s = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>|</tr>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{2,}", "\n\n", s)
    return s.strip()


def tile_xy(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.log(math.tan(lat_r) + 1 / math.cos(lat_r)) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def tiles_for(bbox, zooms):
    """Every z/x/y tile covering the bbox (west, south, east, north) at the given zooms."""
    w, s, e, n = bbox
    out = []
    for z in zooms:
        x0, y0 = tile_xy(w, n, z)
        x1, y1 = tile_xy(e, s, z)
        for x in range(min(x0, x1), max(x0, x1) + 1):
            for y in range(min(y0, y1), max(y0, y1) + 1):
                out.append((z, x, y))
    return out


def compass(deg):
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int((deg + 22.5) // 45) % 8] if deg is not None else ""


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def position(cfg, state, now_ts=None):
    """Where to forecast for: {"lat", "lon", "kind", "fix_at"}. kind is "gps" (current fix),
    "last_fix" (the newest remembered fix) or "fallback" (the configured point). A current
    fix, or a newer stale one from node.json, is stored in state["last_fix"]; the caller saves."""
    now_ts = now_ts if now_ts is not None else time.time()
    doc = {}
    try:
        with open(cfg["node_json"]) as fh:
            doc = json.load(fh) or {}
    except (OSError, ValueError):
        pass
    best = state.get("last_fix") if isinstance(state.get("last_fix"), dict) else None
    if _num(doc.get("lat")) and _num(doc.get("lon")):
        fresh = _num(doc.get("updated")) and now_ts - doc["updated"] <= cfg["fix_fresh_s"]
        current = bool(doc.get("fix")) and not doc.get("stale") and fresh
        at = float(doc["fixed_at"]) if _num(doc.get("fixed_at")) else (float(doc["updated"]) if current else None)
        if current:
            at = at if at is not None else now_ts
        if at is not None and (best is None or at >= best.get("at", 0)):
            best = {"lat": float(doc["lat"]), "lon": float(doc["lon"]), "at": at}
            state["last_fix"] = best
        if current:
            return {"lat": best["lat"], "lon": best["lon"], "kind": "gps", "fix_at": best["at"]}
    if best and _num(best.get("lat")) and _num(best.get("lon")):
        return {"lat": float(best["lat"]), "lon": float(best["lon"]), "kind": "last_fix", "fix_at": best.get("at")}
    return {"lat": cfg["lat"], "lon": cfg["lon"], "kind": "fallback", "fix_at": None}


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1, lon1, lat2, lon2):
    """Initial bearing in degrees from point 1 to point 2."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


_TOWNS = {}


def load_towns(cfg):
    path = cfg["towns_json"]
    if path not in _TOWNS:
        try:
            with open(path, encoding="utf-8") as fh:
                _TOWNS[path] = [t for t in json.load(fh)["towns"] if len(t) >= 4]
        except (OSError, ValueError, KeyError, TypeError):
            _TOWNS[path] = []
    return _TOWNS[path]


def place_name(cfg, lat, lon):
    """"near Rivertown", "near Beachside" or "12 km NE of Rivertown"; None without towns.json.
    A city or town within 5 km wins; else a village or neighbourhood within 3 km; else the
    distance and direction from the nearest city or town."""
    towns = load_towns(cfg)
    if not towns:
        return None
    big = small = None
    for t in towns:
        d = distance_km(lat, lon, t[1], t[2])
        if t[3] in ("city", "town"):
            if big is None or d < big[0]:
                big = (d, t)
        elif small is None or d < small[0]:
            small = (d, t)
    if big and big[0] <= 5:
        return "near " + big[1][0]
    if small and small[0] <= 3:
        return "near " + small[1][0]
    if big:
        return f"{big[0]:.0f} km {compass(bearing(big[1][1], big[1][2], lat, lon))} of {big[1][0]}"
    return "near " + small[1][0] if small else None


def position_label(pos, place, now_ts=None):
    """For the report and the console: "GPS position near X", "last GPS fix 3 h ago, near X", "fixed position near X"."""
    now_ts = now_ts if now_ts is not None else time.time()
    where = f" {place}" if place else ""
    if pos["kind"] == "gps":
        return "GPS position" + where
    if pos["kind"] == "last_fix":
        age = now_ts - (pos.get("fix_at") or now_ts)
        ago = f"{age / 3600:.0f} h" if age >= 5400 else f"{max(1, age // 60):.0f} min"
        return f"last GPS fix {ago} ago," + where
    return "fixed position" + where


def bbox(cfg):
    try:
        with open(cfg["tiles_json"]) as fh:
            b = json.load(fh).get("bbox")
        if isinstance(b, list) and len(b) == 4:
            return [float(v) for v in b]
    except (OSError, ValueError):
        pass
    return list(cfg["bbox"])


def in_season(now, cfg):
    a, b = cfg["season"]
    return a <= now.month <= b


def truncate_utf8(s, limit):
    b = s.encode("utf-8")
    if len(b) <= limit:
        return s
    cut = b[:limit - 3]                       # room for the 3-byte ellipsis
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    return cut.decode("utf-8", "ignore").rstrip() + "…"


# ----------------------------------------------------------------- products --

def product_forecast(cfg, fetch, lat, lon):
    q = (f"?latitude={lat:.4f}&longitude={lon:.4f}&timezone={cfg['tz']}&forecast_days=3"
         "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,"
         "wind_speed_10m_max,wind_direction_10m_dominant,uv_index_max,sunrise,sunset"
         "&current=temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_direction_10m")
    d = json.loads(fetch(cfg["openmeteo_url"] + q, timeout=20))
    daily = d["daily"]
    days = []
    for i, day in enumerate(daily["time"]):
        days.append({"date": day, "tmax": daily["temperature_2m_max"][i], "tmin": daily["temperature_2m_min"][i],
                     "rain_pct": daily["precipitation_probability_max"][i], "rain_mm": daily["precipitation_sum"][i],
                     "wind_kmh": daily["wind_speed_10m_max"][i], "wind_dir": daily["wind_direction_10m_dominant"][i],
                     "uv": daily.get("uv_index_max", [None] * 3)[i], "sunrise": daily["sunrise"][i][-5:], "sunset": daily["sunset"][i][-5:]})
    return {"source": "Open-Meteo", "lat": d.get("latitude"), "lon": d.get("longitude"), "elevation": d.get("elevation"),
            "current": d.get("current", {}), "days": days}


def product_imn(cfg, fetch):
    text = strip_html(fetch(cfg["imn_url"], timeout=25))
    # The regional report: keep from "Válido para" (the issue line) to the footer, bounded.
    i = text.find("Válido")
    if i < 0:
        i = text.lower().find("pron")
    body = text[i:] if i >= 0 else text
    for stop in ("Mapa del sitio", "Contáctenos", "Benemérito Instituto"):
        j = body.find(stop)
        if j > 200:
            body = body[:j]
    return body[:6000].strip()


def product_nhc(cfg, fetch):
    out = {}
    for name, url in cfg["nhc_urls"].items():
        page = fetch(url, timeout=25)
        m = re.search(r"(?is)<pre[^>]*>(.*?)</pre>", page)
        text = strip_html(m.group(1) if m else page)
        quiet = bool(re.search(r"(?i)formation is not expected", text)) and not re.search(r"(?i)\b([2-9]0|100) percent", text)
        out[name] = {"text": text[:6000], "quiet": quiet}
    return out


def product_goes(cfg, fetch, run_dir):
    data = fetch(cfg["goes_url"], timeout=60, binary=True)
    if not data or data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    with open(os.path.join(run_dir, "goes.jpg"), "wb") as fh:
        fh.write(data)
    return {"bytes": len(data), "source": "NOAA GOES-East GeoColor, Central America sector"}


IMAGE_MAGIC = (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"\xff\xd8\xff\xdb")


def frame_times(now_utc, period_min, slots):
    """Candidate frame times, newest first, on the layer's cadence, from the last boundary at or before now (UTC)."""
    if not period_min:
        return [None]
    base = now_utc.replace(second=0, microsecond=0)
    base -= dt.timedelta(minutes=base.minute % period_min)
    return [base - dt.timedelta(minutes=period_min * i) for i in range(slots)]


def layer_jobs(cfg, fetch, wanted, now_utc):
    """Resolve every configured layer to (key, name, tiles, source, frames) with frames = [(time epoch, url template)]."""
    jobs, errors, rv = [], {}, None
    for lay in cfg["layers"]:
        if lay["source"] == "gibs":
            maxzoom = int(lay["level"]) - 1
            base = cfg["gibs_url"].replace("{layer}", lay["layer"]).replace("{level}", str(lay["level"]))
            frames = []
            for t in frame_times(now_utc, int(lay.get("period_min", 0)), int(lay.get("lookback_slots", cfg["lookback_slots"]))):
                if t is None:
                    frames.append((int(now_utc.timestamp()), base))
                else:
                    frames.append((int(t.timestamp()), base.replace("/default/default/", "/default/" + t.strftime("%Y-%m-%dT%H:%M:%SZ") + "/")))
            jobs.append((lay["key"], lay["name"], [x for x in wanted if x[0] <= maxzoom], "NASA GIBS " + lay["layer"], frames))
        elif lay["source"] == "rainviewer":
            if rv is None:
                try:
                    rv = json.loads(fetch(cfg["rainviewer_url"], timeout=20))
                except Exception as e:  # noqa: BLE001
                    rv = {}
                    errors["rainviewer"] = f"{type(e).__name__}: {str(e)[:80]}"
                    log("RainViewer index failed: " + errors["rainviewer"])
            past = (rv.get("radar", {}).get("past") if lay["product"] == "radar" else rv.get("satellite", {}).get("infrared")) or []
            if not past:
                errors[lay["key"]] = "no frames in the RainViewer index"
                continue
            suffix = "/256/{z}/{x}/{y}/2/1_1.png" if lay["product"] == "radar" else "/256/{z}/{x}/{y}/0/0_0.png"
            frames = [(f["time"], rv["host"] + f["path"] + suffix) for f in reversed(past[-int(cfg["max_frames"]):])]   # newest first
            jobs.append((lay["key"], lay["name"], [x for x in wanted if x[0] <= int(lay.get("maxzoom", 7))], "RainViewer " + lay["product"], frames))
    return jobs, errors


def product_tiles(cfg, fetch, run_dir, box, now_utc=None):
    """Map layers: every entry of cfg['layers'] that answers, each frame under tiles/<key>/<YYYYMMDDTHHMM>/z/x/y.png."""
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    wanted = tiles_for(box, cfg["zooms"])
    jobs, errors = layer_jobs(cfg, fetch, wanted, now_utc)
    if not jobs:
        raise ValueError("no tile source answered" + (f" ({errors})" if errors else ""))
    result = {"bbox": box, "zooms": cfg["zooms"], "layers": {}, "errors": errors,
              "names": {l["key"]: l["name"] for l in cfg["layers"]}}   # so a failed layer still shows its name
    for key, name, tiles, source, frames in jobs:
        done = []
        for ts, template in frames:                       # newest first; stop once enough frames exist
            if len(done) >= int(cfg["max_frames"]):
                break
            fdir = dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y%m%dT%H%M")
            got = missing = 0
            for z, x, y in tiles:
                dest = os.path.join(run_dir, "tiles", key, fdir, str(z), str(x))
                try:
                    data = fetch(template.format(z=z, x=x, y=y), timeout=20, binary=True)
                    if not data or data[:4] not in IMAGE_MAGIC:
                        raise ValueError("not an image")
                    os.makedirs(dest, exist_ok=True)
                    with open(os.path.join(dest, f"{y}.png"), "wb") as fh:
                        fh.write(data)
                    got += 1
                except Exception:  # noqa: BLE001
                    missing += 1
                if cfg["tile_pause"]:
                    time.sleep(cfg["tile_pause"])
            if got:
                done.append({"time": ts, "dir": fdir, "tiles": got, "missing": missing})
            else:
                shutil.rmtree(os.path.join(run_dir, "tiles", key, fdir), ignore_errors=True)
        done.sort(key=lambda f: f["time"])                # oldest first for the loop
        if done:
            result["layers"][key] = {"name": name, "source": source, "maxzoom": max(t[0] for t in tiles), "frames": done,
                                     "time": done[-1]["time"], "tiles": sum(f["tiles"] for f in done),
                                     "missing": sum(f["missing"] for f in done)}
        else:
            result["errors"][key] = f"no frame of {len(frames)} tried had tiles"
        log(f"tiles {key} ({source}): {len(done)} frames of {len(frames)} tried, {sum(f['tiles'] for f in done)} tiles")
    if not result["layers"]:
        raise ValueError("no tiles downloaded")
    return result


# ------------------------------------------------------------------- texts --

def digest_body(digest):
    """The digest without its clock, so two runs with the same forecast for the same place compare equal."""
    return re.sub(r"\d\d/\d\d \d\d:\d\d: ", "", digest, count=1)


def digest_text(now, fc, nhc, cfg, place=None):
    d0, d1 = fc["days"][0], fc["days"][1] if len(fc["days"]) > 1 else None
    head = f"Weather {place} " if place else "Weather "
    parts = [f"{head}{now.strftime('%d/%m %H:%M')}: today rain {d0['rain_pct']:.0f}% ({d0['rain_mm']:.0f} mm), "
             f"{d0['tmin']:.0f}-{d0['tmax']:.0f}C, wind {d0['wind_kmh']:.0f} km/h {compass(d0['wind_dir'])}"]
    if d1:
        parts.append(f"; tomorrow rain {d1['rain_pct']:.0f}%, {d1['tmin']:.0f}-{d1['tmax']:.0f}C")
    if nhc is None:
        parts.append(". Outside hurricane season.")
    elif all(v["quiet"] for v in nhc.values()):
        parts.append(". No tropical alerts.")
    else:
        watch = [k for k, v in nhc.items() if not v["quiet"]]
        parts.append(f". NHC watching: {', '.join(watch)}. See forecast.")
    return truncate_utf8("".join(parts), cfg["digest_max"])


def report_text(now, fc, imn, nhc, goes, tiles, where):
    lines = [f"BaseStation · weather report · {now.strftime('%Y-%m-%d %H:%M')} ({where})", ""]
    if fc:
        c = fc.get("current") or {}
        if c:
            lines.append(f"Now: {c.get('temperature_2m')} °C, humidity {c.get('relative_humidity_2m')}%, wind {c.get('wind_speed_10m')} km/h {compass(c.get('wind_direction_10m'))}, rain {c.get('precipitation')} mm")
        lines.append("")
        lines.append("Day         Rain     mm    Temp      Wind          UV   Sun")
        for d in fc["days"]:
            lines.append(f"{d['date']}  {d['rain_pct']:>4.0f}%  {d['rain_mm']:>4.0f}  {d['tmin']:>3.0f}-{d['tmax']:<3.0f}C  "
                         f"{d['wind_kmh']:>3.0f} km/h {compass(d['wind_dir']):<2}   {d['uv'] if d['uv'] is not None else '-':>3}  {d['sunrise']}-{d['sunset']}")
        lines.append(f"Source: Open-Meteo for {fc.get('lat')}, {fc.get('lon')}")
    else:
        lines.append("Forecast: not available this run.")
    lines += ["", "Tropical outlook (NHC): " + ("outside hurricane season" if nhc is None else
              ("no cyclones expected" if all(v['quiet'] for v in nhc.values()) else "WATCH, see nhc.txt")),
              "GOES satellite: " + ("goes.jpg" if goes else "not available"),
              "Map layers: " + (", ".join(f"{v.get('name', k)} ({len(v.get('frames', [1]))} frames)" for k, v in tiles["layers"].items()) if tiles else "not available"),
              "National bulletin: " + ("imn.txt" if imn else "not available")]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- mesher --

def post_digest(cfg, digest, poster):
    """Post to the weather group; create the group the first time. Returns True when posted."""
    if not cfg["mesher_key"]:
        log("no Mesher key: digest not posted")
        return False
    base = cfg["mesher_url"] + "/api/v1/groups"
    st, _ = poster(base + "/" + cfg["group"] + "/post", {"content": digest, "title": "Weather"})
    if st == 404:
        poster(base, {"id": cfg["group"], "name": "Weather", "description": "Weather digest three times a day from the BaseStation node", "open": True, "post_policy": "admins"})
        st, _ = poster(base + "/" + cfg["group"] + "/post", {"content": digest, "title": "Weather"})
    log(f"digest post: HTTP {st}")
    return st in (200, 201, 202)


def http_post(cfg):
    def poster(url, body):
        data = json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["mesher_key"], "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            return 0, str(e)
    return poster


# ------------------------------------------------------------------ slots --

def slot_for(now, cfg):
    """The most recent slot at or before now, as 'YYYY-MM-DD HH:MM' (yesterday's last slot before the first)."""
    slots = sorted(cfg["slots"])
    today = [now.replace(hour=int(s[:2]), minute=int(s[3:]), second=0, microsecond=0) for s in slots]
    past = [t for t in today if t <= now]
    if past:
        return past[-1].strftime("%Y-%m-%d %H:%M")
    y = (now - dt.timedelta(days=1)).replace(hour=int(slots[-1][:2]), minute=int(slots[-1][3:]), second=0, microsecond=0)
    return y.strftime("%Y-%m-%d %H:%M")


def next_slot(now, cfg):
    slots = sorted(cfg["slots"])
    for s in slots:
        t = now.replace(hour=int(s[:2]), minute=int(s[3:]), second=0, microsecond=0)
        if t > now:
            return t
    s = slots[0]
    return (now + dt.timedelta(days=1)).replace(hour=int(s[:2]), minute=int(s[3:]), second=0, microsecond=0)


def read_state(cfg):
    try:
        with open(os.path.join(cfg["root"], "state.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def write_state(cfg, state):
    tmp = os.path.join(cfg["root"], "state.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, os.path.join(cfg["root"], "state.json"))


# -------------------------------------------------------------------- run --

def prune(cfg):
    root = cfg["root"]
    runs = sorted(n for n in os.listdir(root) if re.fullmatch(r"\d{8}-\d{4}", n))
    for old in runs[:-cfg["keep_runs"]] if len(runs) > cfg["keep_runs"] else []:
        shutil.rmtree(os.path.join(root, old), ignore_errors=True)
        log(f"pruned {old}")


def run_once(cfg, fetch=http_get, poster=None, now=None, slot=None):
    """One download. Returns the run summary dict (also written as weather.json), or None when the uplink is down."""
    tz = ZoneInfo(cfg["tz"])
    now = now or dt.datetime.now(tz)
    os.makedirs(cfg["root"], exist_ok=True)
    if not uplink_up(cfg, fetch):
        return None
    stamp = now.strftime("%Y%m%d-%H%M")
    run_dir = os.path.join(cfg["root"], stamp)
    os.makedirs(run_dir, exist_ok=True)
    state = read_state(cfg)
    pos = position(cfg, state, now.timestamp())
    lat, lon = pos["lat"], pos["lon"]
    place = place_name(cfg, lat, lon)
    box = bbox(cfg)
    summary = {"stamp": stamp, "time": now.isoformat(), "slot": slot or slot_for(now, cfg),
               "position": dict(pos, place=place, label=position_label(pos, place, now.timestamp())),
               "products": {}, "errors": {}}
    fc = imn = nhc = goes = tiles = None

    def step(name, fn):
        try:
            r = fn()
            summary["products"][name] = True
            return r
        except Exception as e:  # noqa: BLE001
            summary["products"][name] = False
            summary["errors"][name] = f"{type(e).__name__}: {str(e)[:120]}"
            log(f"{name} failed: {summary['errors'][name]}")
            return None

    fc = step("forecast", lambda: product_forecast(cfg, fetch, lat, lon))
    if cfg["imn_url"]:
        imn = step("imn", lambda: product_imn(cfg, fetch))
    else:
        summary["products"]["imn"] = None
    if in_season(now, cfg):
        nhc = step("nhc", lambda: product_nhc(cfg, fetch))
    else:
        summary["products"]["nhc"] = None
    goes = step("goes", lambda: product_goes(cfg, fetch, run_dir))
    tiles = step("tiles", lambda: product_tiles(cfg, fetch, run_dir, box, now.astimezone(dt.timezone.utc)))

    if fc:
        with open(os.path.join(run_dir, "report.json"), "w") as fh:
            json.dump(fc, fh, indent=1)
    if imn:
        with open(os.path.join(run_dir, "imn.txt"), "w") as fh:
            fh.write(imn + "\n")
    if nhc:
        with open(os.path.join(run_dir, "nhc.txt"), "w") as fh:
            for k, v in nhc.items():
                fh.write(f"== {k.upper()} ({'no cyclones expected' if v['quiet'] else 'WATCH'})\n{v['text']}\n\n")
    with open(os.path.join(run_dir, "report.txt"), "w") as fh:
        fh.write(report_text(now, fc, imn, nhc, goes, tiles, summary["position"]["label"]))
    digest = digest_text(now, fc, nhc, cfg, place) if fc else ""
    if digest:
        with open(os.path.join(run_dir, "digest.txt"), "w") as fh:
            fh.write(digest + "\n")
    summary["digest"] = digest
    summary["tiles"] = tiles
    summary["goes"] = goes
    summary["nhc_quiet"] = {k: v["quiet"] for k, v in nhc.items()} if nhc else None
    with open(os.path.join(run_dir, "weather.json"), "w") as fh:
        json.dump(summary, fh, indent=1)

    # latest -> this run, atomically; a run with no products at all is not promoted.
    if any(v for v in summary["products"].values()):
        tmp = os.path.join(cfg["root"], "latest.tmp")
        if os.path.lexists(tmp):
            os.remove(tmp)
        os.symlink(stamp, tmp)
        os.replace(tmp, os.path.join(cfg["root"], "latest"))

    posted = send_digest(cfg, state, digest, poster)
    state.update({"last_run": stamp, "last_slot": summary["slot"], "last_success": stamp if any(v for v in summary["products"].values()) else state.get("last_success"),
                  "last_digest": digest or state.get("last_digest"), "posted": posted, "products": summary["products"], "errors": summary["errors"]})
    if fc:
        state["forecast_position"] = {"lat": lat, "lon": lon, "kind": pos["kind"], "at": now.timestamp()}
    write_state(cfg, state)
    prune(cfg)
    log(f"run {stamp}: " + ", ".join(f"{k}={'ok' if v else ('skip' if v is None else 'FAIL')}" for k, v in summary["products"].items()))
    return summary


def send_digest(cfg, state, digest, poster):
    """Post the digest unless it says the same thing for the same place as the last one."""
    if digest and digest_body(digest) != digest_body(state.get("last_digest") or ""):
        return post_digest(cfg, digest, poster or http_post(cfg))
    if digest:
        log("forecast unchanged since the last digest, not re-sent")
    return False


def nhc_of(run_dir, summary):
    """The tropical outlook flags of an earlier run, for re-writing its digest: {basin: quiet} -> the shape digest_text wants."""
    q = summary.get("nhc_quiet")
    if isinstance(q, dict):
        return {k: {"quiet": bool(v)} for k, v in q.items()} or None
    out = {}
    try:
        with open(os.path.join(run_dir, "nhc.txt")) as fh:
            for line in fh:
                m = re.match(r"== (\S+) \((.*)\)", line)
                if m:
                    out[m.group(1).lower()] = {"quiet": not m.group(2).startswith(("WATCH", "VIGILANCIA"))}
    except OSError:
        return None
    return out or None


def moved(cfg, state, pos):
    """km between pos and where the latest forecast was made, or None when there is nothing to compare."""
    fp = state.get("forecast_position")
    if not isinstance(fp, dict):
        try:
            with open(os.path.join(cfg["root"], "latest", "weather.json")) as fh:
                fp = json.load(fh).get("position")
        except (OSError, ValueError):
            fp = None
    if not isinstance(fp, dict) or not (_num(fp.get("lat")) and _num(fp.get("lon"))):
        return None
    return distance_km(fp["lat"], fp["lon"], pos["lat"], pos["lon"])


def refresh_forecast(cfg, fetch=http_get, poster=None, now=None):
    """The node moved: a new forecast for where it is now, written into the latest run (tiles,
    satellite, bulletins stay), the digest re-posted if it changed. Returns the summary, None
    when the uplink is down; falls back to a full run when there is no latest run."""
    tz = ZoneInfo(cfg["tz"])
    now = now or dt.datetime.now(tz)
    run_dir = os.path.realpath(os.path.join(cfg["root"], "latest"))
    try:
        with open(os.path.join(run_dir, "weather.json")) as fh:
            summary = json.load(fh)
    except (OSError, ValueError):
        return run_once(cfg, fetch=fetch, poster=poster, now=now)
    if not uplink_up(cfg, fetch):
        return None
    state = read_state(cfg)
    pos = position(cfg, state, now.timestamp())
    place = place_name(cfg, pos["lat"], pos["lon"])
    try:
        fc = product_forecast(cfg, fetch, pos["lat"], pos["lon"])
    except Exception as e:  # noqa: BLE001
        log(f"move refresh: forecast failed: {type(e).__name__}: {str(e)[:120]}")
        state["last_move_refresh"] = now.timestamp()
        write_state(cfg, state)
        return summary
    nhc = nhc_of(run_dir, summary)
    summary.update({"time": now.isoformat(), "refreshed": "moved",
                    "position": dict(pos, place=place, label=position_label(pos, place, now.timestamp()))})
    summary["products"]["forecast"] = True
    summary["errors"].pop("forecast", None)
    with open(os.path.join(run_dir, "report.json"), "w") as fh:
        json.dump(fc, fh, indent=1)
    with open(os.path.join(run_dir, "report.txt"), "w") as fh:
        fh.write(report_text(now, fc, os.path.exists(os.path.join(run_dir, "imn.txt")), nhc, summary.get("goes"),
                             summary.get("tiles"), summary["position"]["label"]))
    digest = digest_text(now, fc, nhc, cfg, place)
    with open(os.path.join(run_dir, "digest.txt"), "w") as fh:
        fh.write(digest + "\n")
    summary["digest"] = digest
    with open(os.path.join(run_dir, "weather.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    posted = send_digest(cfg, state, digest, poster)
    state.update({"last_digest": digest, "posted": posted, "last_move_refresh": now.timestamp(),
                  "forecast_position": {"lat": pos["lat"], "lon": pos["lon"], "kind": pos["kind"], "at": now.timestamp()}})
    write_state(cfg, state)
    log(f"move refresh: forecast for {pos['lat']:.4f}, {pos['lon']:.4f} ({summary['position']['label']}), digest {'posted' if posted else 'not posted'}")
    return summary


def decide(cfg, state, now, force=False):
    """What this tick should do: {"action": "run" | "move" | "none", ...}. Also stores a new fix in state."""
    slot = slot_for(now, cfg)
    pos = position(cfg, state, now.timestamp())
    out = {"now": now.isoformat(), "slot": slot, "next_slot": next_slot(now, cfg).isoformat(),
           "last_slot": state.get("last_slot"), "last_success": state.get("last_success"),
           "position": dict(pos, place=place_name(cfg, pos["lat"], pos["lon"]))}
    km = moved(cfg, state, pos) if pos["kind"] != "fallback" else None
    out["moved_km"] = None if km is None else round(km, 1)
    if force or state.get("last_slot") != slot or not state.get("last_success"):
        out["action"] = "run"
    elif km is not None and km > cfg["move_km"]:
        wait = cfg["move_min_interval"] - (now.timestamp() - (state.get("last_move_refresh") or 0))
        out["action"] = "move" if wait <= 0 else "none"
        if wait > 0:
            out["move_wait_s"] = int(wait)
    else:
        out["action"] = "none"
    out["due"] = out["action"] != "none"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--now", action="store_true", help="run regardless of the slot")
    ap.add_argument("--check", action="store_true", help="print the decision and exit")
    ap.add_argument("--root", default=DEFAULTS["root"])
    a = ap.parse_args(argv)
    cfg = dict(DEFAULTS, root=a.root)
    tz = ZoneInfo(cfg["tz"])
    now = dt.datetime.now(tz)
    state = read_state(cfg)
    before = json.dumps(state.get("last_fix"), sort_keys=True)
    force_file = os.path.join(cfg["root"], "force")     # the console's "Download now" leaves this
    forced = a.now or os.path.exists(force_file)
    d = decide(cfg, state, now, force=forced)
    if a.check:
        print(json.dumps(d, indent=1))
        return 0
    if d["action"] == "none":
        # Quiet tick (every 10 min). Save a new GPS fix so it outlives the console and reboots.
        if json.dumps(state.get("last_fix"), sort_keys=True) != before and os.path.isdir(cfg["root"]):
            write_state(cfg, state)
        return 0
    if d["action"] == "move":
        log(f"node moved {d['moved_km']} km since the forecast; refreshing it")
        r = refresh_forecast(cfg, now=now)
    else:
        if os.path.isdir(cfg["root"]):
            write_state(cfg, state)  # keep the fix even if the uplink is down
        if os.path.exists(force_file):
            os.remove(force_file)
        r = run_once(cfg, now=now, slot=d["slot"])
    if r is None:
        log("no uplink; will retry at the next tick")
        return 0
    return 0 if any(v for v in r["products"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
