"""Mesher extension: `!location` over the mesh.

Installed by pi/location/install.sh into Mesher's home (/var/lib/mesher/extensions/location.py)
and enabled in [extensions] enabled. Answers with this node's GPS position and, when it knows
where the asker is, the distance and direction from the asker to the node.

    !location               this node's position (+ distance when the asker shared a location)
    !location 10.30,-85.84  the same, measured from the position given

This node's position comes from the console's node.json (live GPS, written every 10 s, keeps the
last fix marked stale) and the weather job's state.json (last fix kept across restarts). The
asker's position comes from, in order: the location Sideband attaches to the message itself, the
coordinates typed after the command, the asker's last shared location stored by Mesher.
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import time

from mesher.extensions.base import Extension as Base

NODE_JSON = "/opt/meshpi/state/maps/viewer/node.json"
WEATHER_STATE = "/srv/local/weather/state.json"
WEATHER_MODULE = "/opt/basestation/weather/basestation_weather.py"   # nearest-town names (towns.json)
FRESH_S = 900            # node.json older than this: the console stopped writing it
PEER_MAX_AGE_H = 24      # ignore an asker's stored location older than this
COORDS = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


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


def compass(deg):
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg + 22.5) // 45) % 8]


def ago(seconds):
    s = max(0, int(seconds))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{s // 60} min"
    if s < 2 * 86400:
        return f"{s // 3600} h"
    return f"{s // 86400} days"


def dist_text(km):
    return f"{km * 1000:.0f} m" if km < 1 else (f"{km:.1f} km" if km < 100 else f"{km:.0f} km")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


class Extension(Base):
    name = "location"
    description = "!location: this node's GPS position and the distance from the asker"

    def setup(self, ctx):
        self.ctx = ctx
        cfg = ctx.cfg
        self.node_json = str(cfg.get("location.node_json") or NODE_JSON)
        self.weather_state = str(cfg.get("location.weather_state") or WEATHER_STATE)
        self.weather_module = str(cfg.get("location.weather_module") or WEATHER_MODULE)
        self.peer_max_age = float(cfg.get("location.peer_max_age_hours") or PEER_MAX_AGE_H) * 3600
        self._towns = None

    # -- where this node is ------------------------------------------------------------------

    def own_position(self, now=None):
        """{"lat", "lon", "current": bool, "at": unix time of the fix} or None when never fixed."""
        now = now or time.time()
        doc = _read_json(self.node_json)
        best = None
        if _num(doc.get("lat")) and _num(doc.get("lon")):
            fresh = _num(doc.get("updated")) and now - doc["updated"] <= FRESH_S
            current = bool(doc.get("fix")) and not doc.get("stale") and fresh
            at = doc.get("fixed_at") if _num(doc.get("fixed_at")) else (doc.get("updated") if current else None)
            if current:
                return {"lat": float(doc["lat"]), "lon": float(doc["lon"]), "current": True, "at": float(at or now)}
            if _num(at):
                best = {"lat": float(doc["lat"]), "lon": float(doc["lon"]), "current": False, "at": float(at)}
        last = _read_json(self.weather_state).get("last_fix") or {}
        if _num(last.get("lat")) and _num(last.get("lon")) and _num(last.get("at")):
            if best is None or last["at"] > best["at"]:
                best = {"lat": float(last["lat"]), "lon": float(last["lon"]), "current": False, "at": float(last["at"])}
        return best

    def place(self, lat, lon):
        """'near Hillcrest' / '12 km NE of Rivertown' from the weather job's towns list, or ''."""
        if self._towns is None:
            self._towns = False
            try:
                spec = importlib.util.spec_from_file_location("basestation_weather_names", self.weather_module)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                self._towns = mod
            except Exception:  # noqa: BLE001 -- names are a nicety; the position still goes out
                self._towns = False
        if not self._towns:
            return ""
        try:
            return self._towns.place_name(dict(self._towns.DEFAULTS), lat, lon) or ""
        except Exception:  # noqa: BLE001
            return ""

    # -- where the asker is --------------------------------------------------------------------

    def asker_position(self, c, now=None):
        """(lat, lon, how) or None. how is a short phrase for the reply."""
        now = now or time.time()
        fields = getattr(c.message, "fields", None) or {}
        try:
            import LXMF
            from mesher import telemetry
            if LXMF.FIELD_TELEMETRY in fields:
                loc = (telemetry.decode(fields[LXMF.FIELD_TELEMETRY]) or {}).get("location")
                if loc:
                    return loc["lat"], loc["lon"], "your shared location"
        except Exception:  # noqa: BLE001
            pass
        m = COORDS.match(c.args or "")
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon, "the position you sent"
        row = self.ctx.store.latest_position(c.sender)
        if row and now - float(row.get("received") or 0) <= self.peer_max_age:
            return row["lat"], row["lon"], f"your location shared {ago(now - row['received'])} ago"
        return None

    # -- the command ---------------------------------------------------------------------------

    def answer(self, c, now=None):
        now = now or time.time()
        p = self.prefix
        if (c.args or "").strip() and not COORDS.match(c.args):
            return f"Usage: {p}location, or {p}location <lat>,<lon> to measure from there"
        me = self.own_position(now)
        name = getattr(self.ctx.core, "display_name", None) or "This node"
        if me is None:
            return f"{name} has no GPS fix yet, so its position is unknown."
        where = self.place(me["lat"], me["lon"])
        fix = "GPS fix now" if me["current"] and now - me["at"] < 90 else \
              (f"GPS fix {ago(now - me['at'])} ago" if me["current"] else f"last GPS fix {ago(now - me['at'])} ago")
        head = f"{name}: {me['lat']:.5f}, {me['lon']:.5f}" + (f" {where}" if where else "") + f" ({fix})."
        you = self.asker_position(c, now)
        if you is None:
            return head + f" Share your location (Sideband) or send {p}location <lat>,<lon> for the distance."
        lat, lon, how = you
        km = distance_km(lat, lon, me["lat"], me["lon"])
        if km < 0.05:
            return head + f" You are right here ({how})."
        b = bearing(lat, lon, me["lat"], me["lon"])
        return head + f" It is {dist_text(km)} {compass(b)} of you, bearing {b:.0f} deg ({how})."

    def commands(self, dispatcher):
        self.prefix = dispatcher.prefix
        dispatcher.register("location", self.answer, "!location [lat,lon]",
                            "This node's GPS position and its distance from you")
