"""Mesher extension: check-in roll call, SOS escalation and geofences.

Installed by pi/safety/install.sh into Mesher's home (/var/lib/mesher/extensions/safety.py) and
enabled in [extensions] enabled. Settings live in /var/lib/mesher/safety.json (the console edits
it; reloaded when it changes); state in /var/lib/mesher/safety.db.

Mesh commands (anyone; checking in also joins the roster group):
    !ok [note]          I am fine
    !need <what>        I need something, not urgent (water, a ride, medicine)
    !sos [what]         emergency: escalated at once by mesh, SMS and phone push
    !roster             who is OK, who needs help, who has not answered
    !rollcall [minutes] (roster admins / notify list) ask every roster member to check in;
                        members still silent at the deadline are reported missing
    !rollcall stop      end the open roll call early

SOS also comes from any inbound message that carries an alerts.keywords word (sos, mayday,
emergency), so a plain "SOS stuck at the river" escalates the same way.

Geofences (zones in safety.json): circles around a point, or polygons drawn on the map
("shape": "polygon", "points": [[lat, lon], ...]). A zone watches beacons ("beacon:0001"), LXMF
peers (their hash), "beacons", "peers" or "*", and raises a notice on exit, enter or both.
Hysteresis: a circle is entered below the radius and left only beyond radius x 1.1 + 25 m; a
polygon is entered inside its outline and left only 25 m (or 5% of its size) outside it, so GPS
jitter at the edge does not flap; one notice per zone and subject per cooldown.

Notices go to: the notify list (LXMF addresses; default the roster group's admins) over the mesh,
and an alert the phone has not confirmed within pickup_after_minutes (default 5), or that failed, is
filed in this node's own LXMF propagation store, so the phone gets it on its next sync with the node
(set the node as its propagation node in Sideband / Ratspeak); the SMS contacts through Mesher's voipms extension when it is enabled (kinds in sms_kinds); and a
feed.item event, which the ntfy / apprise extensions mirror to phones when the uplink is up.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
import uuid

from mesher.extensions.base import Extension as Base

DEFAULTS = {
    "roster_group": "rollcall",
    "rollcall_minutes": 60,
    "notify_peers": [],                       # LXMF addresses; empty = roster group admins
    "sms_contacts": [],                       # voipms contact names or +1 numbers
    "sms_kinds": ["sos", "missing", "geofence", "need"],
    "cooldown_minutes": 10,
    "pickup_after_minutes": 5,                # undelivered alerts go to the node's propagation store after this
    "beacon_names": {"0001": "Node001", "0002": "Node002", "0003": "Node003"},
    "zones": [],                              # {"id","name","lat","lon","radius_m","watch":[...],"alert":"exit|enter|both"}
                                              # polygons add "shape": "polygon", "points": [[lat, lon], ...]
}
STATES = ("ok", "need", "sos")
SMS_MAX = 300                                 # two SMS segments


def distance_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371000.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def hhmm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def ago(seconds):
    s = max(0, int(seconds))
    return f"{s // 60} min" if s < 5400 else (f"{s // 3600} h" if s < 2 * 86400 else f"{s // 86400} days")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _local_xy(lat0, lon0, lat, lon):
    """Metres east and north of (lat0, lon0); fine at geofence scale."""
    return (math.radians(lon - lon0) * 6371000.0 * math.cos(math.radians(lat0)),
            math.radians(lat - lat0) * 6371000.0)


def in_polygon(lat, lon, points) -> bool:
    """Ray casting on [lat, lon] vertices."""
    inside, n = False, len(points)
    for i in range(n):
        (la1, lo1), (la2, lo2) = points[i], points[(i + 1) % n]
        if (la1 > lat) != (la2 > lat):
            cross = lo1 + (lat - la1) * (lo2 - lo1) / (la2 - la1)
            if lon < cross:
                inside = not inside
    return inside


def distance_to_outline_m(lat, lon, points) -> float:
    """Shortest distance from the point to the polygon's edges, in metres."""
    best = float("inf")
    xy = [_local_xy(lat, lon, la, lo) for la, lo in points]
    for i in range(len(xy)):
        (x1, y1), (x2, y2) = xy[i], xy[(i + 1) % len(xy)]
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return best


def clean_zone(z: dict) -> dict:
    """A zone from the console, the map or the file, validated. Raises ValueError."""
    points = None
    if z.get("shape") == "polygon" or z.get("points"):
        try:
            points = [[float(p[0]), float(p[1])] for p in z["points"]]
        except (KeyError, TypeError, ValueError, IndexError):
            raise ValueError("a polygon zone needs points as [lat, lon] pairs")
        if points and points[0] == points[-1]:
            points = points[:-1]                              # a closed ring repeats its first point
        if not 3 <= len(points) <= 200:
            raise ValueError("a polygon zone needs 3 to 200 points")
        if not all(-90 <= la <= 90 and -180 <= lo <= 180 for la, lo in points):
            raise ValueError("polygon points out of range")
        # centre and radius stay filled in, so lists and older readers still show something sensible
        lat = sum(p[0] for p in points) / len(points)
        lon = sum(p[1] for p in points) / len(points)
        r = max(max(distance_m(lat, lon, la, lo) for la, lo in points), 10.0)
        if r > 500000:
            raise ValueError("polygon is larger than 500 km")
    else:
        try:
            lat, lon, r = float(z["lat"]), float(z["lon"]), float(z["radius_m"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("a zone needs lat, lon and radius_m numbers")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not 10 <= r <= 500000:
            raise ValueError("lat/lon out of range or radius_m not between 10 and 500000")
    alert = str(z.get("alert") or "exit")
    if alert not in ("exit", "enter", "both"):
        raise ValueError("alert must be exit, enter or both")
    watch = z.get("watch") or ["*"]
    if isinstance(watch, str):
        watch = [w.strip() for w in watch.split(",") if w.strip()]
    name = str(z.get("name") or "").strip()[:40] or "zone"
    zid = str(z.get("id") or "").strip() or uuid.uuid4().hex[:8]
    out = {"id": zid, "name": name, "lat": lat, "lon": lon, "radius_m": r, "watch": [str(w) for w in watch],
           "alert": alert, "enabled": bool(z.get("enabled", True))}
    if points:
        out.update(shape="polygon", points=points)
    return out


def zone_side(z: dict, lat: float, lon: float):
    """(inside?, distance from the centre) for a position, or (None, d) inside the edge band."""
    d = distance_m(lat, lon, z["lat"], z["lon"])
    if z.get("shape") == "polygon":
        if in_polygon(lat, lon, z["points"]):
            return True, d
        return (False, d) if distance_to_outline_m(lat, lon, z["points"]) > max(25.0, 0.05 * z["radius_m"]) else (None, d)
    if d <= z["radius_m"]:
        return True, d
    return (False, d) if d > z["radius_m"] * 1.1 + 25 else (None, d)


class Extension(Base):
    name = "safety"
    description = "Check-in roll call (!ok, !need, !sos, !rollcall), SOS escalation and geofences"

    # -- setup -----------------------------------------------------------------------------------

    def setup(self, ctx):
        self.ctx = ctx
        self.path = str(ctx.cfg.get("safety.file") or os.path.join(ctx.home, "safety.json"))
        self.db_path = str(ctx.cfg.get("safety.db") or os.path.join(ctx.home, "safety.db"))
        self.lock = threading.RLock()
        self._mtime = None
        self.conf = dict(DEFAULTS)
        self.reload()
        self.db = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS status (peer TEXT PRIMARY KEY, state TEXT, note TEXT, lat REAL, lon REAL,
                                               at REAL, rollcall INTEGER);
            CREATE TABLE IF NOT EXISTS rollcalls (id INTEGER PRIMARY KEY AUTOINCREMENT, started_by TEXT, started REAL,
                                                  deadline REAL, closed REAL, members TEXT, reported INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS zone_state (zone TEXT, subject TEXT, inside INTEGER, changed REAL, notified REAL,
                                                   PRIMARY KEY (zone, subject));
            CREATE TABLE IF NOT EXISTS notices (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, kind TEXT, title TEXT,
                                                text TEXT, mesh INTEGER, sms INTEGER, subject TEXT);
            CREATE TABLE IF NOT EXISTS pending (mid TEXT PRIMARY KEY, notice INTEGER, peer TEXT, title TEXT, text TEXT,
                                                at REAL);
        """)
        if "pickup" not in [r[1] for r in self.db.execute("PRAGMA table_info(notices)")]:
            self.db.execute("ALTER TABLE notices ADD COLUMN pickup INTEGER DEFAULT 0")
            self.db.commit()
        self.prefix = "!"
        self._sos_seen: dict[str, float] = {}
        self.ensure_group()
        self._stop = threading.Event()
        if not ctx.cfg.get("safety.no_worker"):
            threading.Thread(target=self._run, name="safety", daemon=True).start()

    def teardown(self):
        self._stop.set()

    def reload(self, force=False):
        """Re-read safety.json when it changed (the console writes it)."""
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = None
        if mtime == self._mtime and not force:
            return self.conf
        conf = dict(DEFAULTS)
        if mtime is not None:
            try:
                with open(self.path, encoding="utf-8") as fh:
                    doc = json.load(fh) or {}
                conf.update({k: v for k, v in doc.items() if k in DEFAULTS})
                zones = []
                for z in conf.get("zones") or []:
                    try:
                        zones.append(clean_zone(z))
                    except ValueError as exc:
                        self.ctx.log(f"safety: zone skipped: {exc}")
                conf["zones"] = zones
            except (OSError, ValueError) as exc:
                self.ctx.log(f"safety: {self.path} unreadable ({exc}); using the last good settings")
                return self.conf
        self.conf, self._mtime = conf, mtime
        return conf

    def save(self, conf: dict) -> dict:
        doc = {k: conf.get(k, DEFAULTS[k]) for k in DEFAULTS}
        doc["zones"] = [clean_zone(z) for z in doc.get("zones") or []]
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(tmp, self.path)
        return self.reload(force=True)

    def ensure_group(self):
        store, gid = self.ctx.store, self.conf["roster_group"]
        if store.get_group(gid) is None:
            store.create_group(gid, "Roll call", "Check-ins: !ok, !need <what>, !sos. Roll calls reach every member.",
                               open=True, post_policy="admins")

    # -- helpers ---------------------------------------------------------------------------------

    def name(self, peer: str) -> str:
        if peer.startswith("beacon:"):
            nid = peer.split(":", 1)[1]
            return self.conf.get("beacon_names", {}).get(nid) or f"Node{nid}"
        row = self.ctx.store.get_peer(peer) or {}
        return row.get("alias") or row.get("display_name") or peer[:8]

    def members(self) -> list[dict]:
        return self.ctx.store.list_members(self.conf["roster_group"]) or []

    def admins(self) -> list[str]:
        listed = [str(p).lower() for p in self.conf.get("notify_peers") or [] if p]
        return listed or [m["hash"] for m in self.members() if m.get("role") == "admin"]

    def may_run_rollcall(self, peer: str) -> bool:
        return peer in self.admins() or self.ctx.store.is_trusted(peer)

    def position_of(self, peer: str, message=None):
        fields = getattr(message, "fields", None) or {}
        try:
            import LXMF
            from mesher import telemetry
            if LXMF.FIELD_TELEMETRY in fields:
                loc = (telemetry.decode(fields[LXMF.FIELD_TELEMETRY]) or {}).get("location")
                if loc:
                    return loc["lat"], loc["lon"], time.time()
        except Exception:  # noqa: BLE001
            pass
        row = self.ctx.store.latest_position(peer)
        if row and _num(row.get("lat")):
            return row["lat"], row["lon"], float(row.get("received") or 0)
        return None

    def open_rollcall(self):
        return self.db.execute("SELECT * FROM rollcalls WHERE closed IS NULL ORDER BY id DESC LIMIT 1").fetchone()

    # -- notices ---------------------------------------------------------------------------------

    def _voipms(self):
        for loaded in self.ctx.services.get("extensions") or []:
            if getattr(loaded, "name", "") == "voipms" and getattr(loaded, "instance", None) is not None:
                return loaded.instance
        return None

    def sms(self, text: str) -> int:
        """Queue text to every SMS contact through the voipms extension. Returns how many were queued."""
        ext = self._voipms()
        if ext is None or not self.conf.get("sms_contacts"):
            return 0
        from mesher import voipms
        body = voipms.normalize(text)
        if len(body) > SMS_MAX:
            body = body[:SMS_MAX - 3] + "..."
        queued = 0
        for target in self.conf["sms_contacts"]:
            try:
                contact, phone = ext.resolve(str(target))
                if self.ctx.store.sms_blocked(phone):
                    continue
                row = self.ctx.store.sms_enqueue(self.ctx.core.lxmf_address, contact, phone, body,
                                                 segments=len(voipms.segments(body)))
                self.ctx.bus.publish("sms.updated", row)
                queued += 1
            except Exception as exc:  # noqa: BLE001 -- one bad contact must not stop the others
                self.ctx.log(f"safety: SMS to {target} not queued: {exc}")
        if queued and hasattr(ext, "_wake"):
            ext._wake.set()
        return queued

    def notify(self, kind: str, title: str, text: str, subject: str = "", lat=None, lon=None, push=True) -> dict:
        mesh, sent = 0, []
        for peer in self.admins():
            if peer == subject:
                continue
            try:
                row = self.ctx.messenger.send(peer, f"{title}: {text}", title=title)
                mesh += 1
                if isinstance(row, dict) and row.get("id"):
                    sent.append((row["id"], peer))
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"safety: notice to {peer[:8]} failed: {exc}")
        sms = self.sms(f"{title}: {text}") if kind in (self.conf.get("sms_kinds") or []) else 0
        if push and self.ctx.bus is not None:      # ntfy / apprise mirror feed items to phones
            self.ctx.bus.publish("feed.item", {"feed": "safety", "title": title, "item_id": uuid.uuid4().hex,
                                               "summary": text, "lat": lat, "lon": lon, "posted": time.time()})
        with self.lock:
            cur = self.db.execute("INSERT INTO notices (at, kind, title, text, mesh, sms, subject) VALUES (?,?,?,?,?,?,?)",
                                  (time.time(), kind, title, text, mesh, sms, subject))
            for mid, peer in sent:
                self.db.execute("INSERT OR REPLACE INTO pending (mid, notice, peer, title, text, at) VALUES (?,?,?,?,?,?)",
                                (mid, cur.lastrowid, peer, title, f"{title}: {text}", time.time()))
            self.db.execute("DELETE FROM notices WHERE id NOT IN (SELECT id FROM notices ORDER BY id DESC LIMIT 500)")
            self.db.commit()
        self.ctx.log(f"safety: {kind} notice '{title}' -> mesh {mesh}, sms {sms}")
        return {"kind": kind, "mesh": mesh, "sms": sms}

    # -- propagation fallback --------------------------------------------------------------------

    def store_for_pickup(self, peer: str, text: str, title: str) -> str:
        """File the alert in this node's own LXMF propagation store. Returns "stored" or the reason not.

        LXMF 1.2.1 has no public call for this (ingest_lxm_uri crashes on the store branch: it adds
        stamp_data=None), so the propagated form is built here and handed to lxmf_propagation with a
        placeholder stamp; the node strips the last STAMP_SIZE bytes when a client syncs."""
        import LXMF
        import RNS
        import RNS.vendor.umsgpack as msgpack
        from LXMF import LXStamper
        core = self.ctx.core
        router = getattr(core, "router", None)
        if router is None or not getattr(router, "propagation_node", False):
            return "this node is not hosting a propagation node"
        dest_hash = bytes.fromhex(peer)
        identity = RNS.Identity.recall(dest_hash)
        if identity is None:
            return "the phone's key is unknown (never announced)"
        dest = RNS.Destination(identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        lxm = LXMF.LXMessage(dest, core.delivery_destination, text, title, desired_method=LXMF.LXMessage.PROPAGATED)
        lxm.pack()
        lxmf_data = msgpack.unpackb(lxm.propagation_packed)[1][0]
        # stamp_value must be >= 1: LXMF names the file <id>_<received>_<value> only for values above 0, and its
        # clean_message_store purges any file without that third part (an alert filed with 0 vanished in minutes).
        ok = router.lxmf_propagation(lxmf_data, stamp_data=b"\x00" * LXStamper.STAMP_SIZE, stamp_value=1)
        return "stored" if ok is not False else "the propagation store refused it"

    def check_pending(self, now=None, only: str | None = None) -> list[str]:
        """Alerts not confirmed in time (or failed) go to the propagation store. Returns the mids handled."""
        now = now or time.time()
        wait = float(self.conf.get("pickup_after_minutes") or 5) * 60
        rows = self.db.execute("SELECT * FROM pending" + (" WHERE mid = ?" if only else ""), (only,) if only else ()).fetchall()
        done = []
        for p in rows:
            msg = self.ctx.store.get_message(p["mid"]) or {}
            state = msg.get("state")
            if state in ("delivered", "cancelled"):
                pass
            elif state in ("failed", "rejected") or now - p["at"] >= wait:
                try:
                    result = self.store_for_pickup(p["peer"], p["text"], p["title"])
                except Exception as exc:  # noqa: BLE001
                    result = f"error: {exc}"
                self.ctx.log(f"safety: alert to {p['peer'][:8]} ({state or 'unknown'}): propagation store: {result}")
                if result == "stored":
                    with self.lock:
                        self.db.execute("UPDATE notices SET pickup = COALESCE(pickup, 0) + 1 WHERE id = ?", (p["notice"],))
            else:
                continue
            with self.lock:
                self.db.execute("DELETE FROM pending WHERE mid = ?", (p["mid"],))
                self.db.commit()
            done.append(p["mid"])
        return done

    # -- check-ins -------------------------------------------------------------------------------

    def check_in(self, peer: str, state: str, note: str = "", message=None, now=None, push=True) -> dict:
        now = now or time.time()
        self.reload()
        pos = self.position_of(peer, message)
        rc = self.open_rollcall()
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO status (peer, state, note, lat, lon, at, rollcall) VALUES (?,?,?,?,?,?,?)",
                            (peer, state, note[:200], pos[0] if pos else None, pos[1] if pos else None, now,
                             rc["id"] if rc else None))
            self.db.commit()
        gid = self.conf["roster_group"]
        if not any(m["hash"] == peer for m in self.members()):
            self.ctx.store.add_member(gid, peer, "member")
        where = f" @{pos[0]:.5f},{pos[1]:.5f}" if pos else " (no position)"
        who = self.name(peer)
        if state == "sos":
            self._sos_seen[peer] = now
            self.notify("sos", f"SOS from {who}", (note or "no details") + where + f" {hhmm(now)}", peer,
                        *(pos[:2] if pos else (None, None)), push=push)
        elif state == "need":
            self.notify("need", f"{who} needs help", (note or "no details") + where + f" {hhmm(now)}", peer,
                        *(pos[:2] if pos else (None, None)))
        return {"state": state, "position": pos, "rollcall": dict(rc) if rc else None}

    def cmd_state(self, state):
        def handler(c):
            note = (c.args or "").strip()
            if state == "need" and not note:
                return f"Say what you need: {self.prefix}need water for 4"
            r = self.check_in(c.sender, state, note, c.message)
            pos = "" if r["position"] else f" Share your location in Sideband so helpers can find you."
            rc = ""
            if r["rollcall"]:
                answered = self.answered(r["rollcall"])
                rc = f" Roll call: {len(answered)} of {len(json.loads(r['rollcall']['members']))} in."
            if state == "ok":
                return f"Checked in OK at {hhmm(time.time())}. Thank you.{rc}"
            if state == "need":
                return f"Got it: '{note}'. The node's helpers were told.{pos}{rc}"
            return f"SOS received at {hhmm(time.time())} and passed on by mesh and SMS. Stay where you are if you can.{pos}"
        return handler

    # -- roll call -------------------------------------------------------------------------------

    def answered(self, rc) -> dict:
        rows = self.db.execute("SELECT * FROM status WHERE at >= ?", (rc["started"],)).fetchall()
        return {r["peer"]: dict(r) for r in rows}

    def start_rollcall(self, by: str, minutes: int | None = None, now=None) -> dict:
        now = now or time.time()
        self.reload()
        minutes = max(5, min(24 * 60, int(minutes or self.conf.get("rollcall_minutes") or 60)))
        members = [m["hash"] for m in self.members()]
        with self.lock:
            self.db.execute("UPDATE rollcalls SET closed = ? WHERE closed IS NULL", (now,))
            cur = self.db.execute("INSERT INTO rollcalls (started_by, started, deadline, members) VALUES (?,?,?,?)",
                                  (by, now, now + minutes * 60, json.dumps(members)))
            self.db.commit()
        p = self.prefix
        text = (f"Roll call from {self.ctx.core.display_name}: reply {p}ok, {p}need <what> or {p}sos "
                f"before {hhmm(now + minutes * 60)} ({minutes} min).")
        sent = 0
        for peer in members:
            try:
                self.ctx.messenger.send(peer, text, title="Roll call")
                sent += 1
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"safety: roll call to {peer[:8]} failed: {exc}")
        return {"id": cur.lastrowid, "members": len(members), "sent": sent, "deadline": now + minutes * 60}

    def close_due(self, now=None) -> list[str]:
        """Report the members of an expired roll call who never answered. Returns their hashes."""
        now = now or time.time()
        rc = self.open_rollcall()
        if not rc or rc["deadline"] > now:
            return []
        answered = self.answered(rc)
        missing = [m for m in json.loads(rc["members"]) if m not in answered]
        with self.lock:
            self.db.execute("UPDATE rollcalls SET closed = ?, reported = 1 WHERE id = ?", (now, rc["id"]))
            self.db.commit()
        need = [p for p, r in answered.items() if r["state"] in ("need", "sos")]
        if missing:
            self.notify("missing", f"Roll call: {len(missing)} not heard from",
                        ", ".join(self.name(m) for m in missing) +
                        f". {len(answered)} answered" + (f", {len(need)} need help" if need else "") + ".")
        else:
            self.notify("rollcall", "Roll call complete",
                        f"All {len(answered)} answered" + (f", {len(need)} need help" if need else "") + ".")
        return missing

    def cmd_rollcall(self, c):
        arg = (c.args or "").strip().lower()
        if not self.may_run_rollcall(c.sender):
            return "Only the roll call admins can start a roll call. Check in with !ok, !need or !sos."
        if arg in ("stop", "end", "close"):
            rc = self.open_rollcall()
            if not rc:
                return "No roll call is open."
            self.db.execute("UPDATE rollcalls SET deadline = ? WHERE id = ?", (time.time(), rc["id"]))
            self.db.commit()
            missing = self.close_due()
            return f"Roll call closed: {len(missing)} not heard from."
        if arg and not arg.isdigit():
            return f"Usage: {self.prefix}rollcall [minutes] or {self.prefix}rollcall stop"
        r = self.start_rollcall(c.sender, int(arg) if arg else None)
        return f"Roll call sent to {r['sent']} members; report at {hhmm(r['deadline'])}."

    def roster(self, now=None) -> list[dict]:
        now = now or time.time()
        rows = {r["peer"]: dict(r) for r in self.db.execute("SELECT * FROM status").fetchall()}
        rc = self.open_rollcall()
        out = []
        for m in self.members():
            s = rows.get(m["hash"])
            state = s["state"] if s else "unknown"
            if rc and (not s or s["at"] < rc["started"]):
                state = "waiting"
            out.append({"peer": m["hash"], "name": self.name(m["hash"]), "role": m.get("role"), "state": state,
                        "note": s["note"] if s else "", "at": s["at"] if s else None,
                        "lat": s["lat"] if s else None, "lon": s["lon"] if s else None})
        order = {"sos": 0, "need": 1, "waiting": 2, "unknown": 3, "ok": 4}
        return sorted(out, key=lambda r: (order.get(r["state"], 5), r["name"].lower()))

    def cmd_roster(self, c):
        rows = self.roster()
        if not rows:
            return f"Nobody on the roster yet. Check in with {self.prefix}ok to join."
        now = time.time()
        parts = []
        for r in rows:
            when = f" {ago(now - r['at'])} ago" if r["at"] else ""
            note = f" ({r['note'][:30]})" if r["note"] and r["state"] in ("need", "sos") else ""
            parts.append(f"{r['name']}: {r['state'].upper()}{note}{when}")
        rc = self.open_rollcall()
        head = f"Roll call open until {hhmm(rc['deadline'])}. " if rc else ""
        return (head + "; ".join(parts))[:900]

    # -- geofences -------------------------------------------------------------------------------

    def watches(self, zone: dict, subject: str) -> bool:
        w = zone.get("watch") or ["*"]
        return "*" in w or subject in w or (subject.startswith("beacon:") and "beacons" in w) or \
            (not subject.startswith("beacon:") and "peers" in w)

    def track(self, subject: str, lat: float, lon: float, now=None) -> list[dict]:
        """Feed one position; returns the notices raised."""
        now = now or time.time()
        self.reload()
        raised = []
        cooldown = float(self.conf.get("cooldown_minutes") or 10) * 60
        for z in self.conf.get("zones") or []:
            if not z.get("enabled", True) or not self.watches(z, subject):
                continue
            inside, d = zone_side(z, lat, lon)
            if inside is None:
                continue                                     # in the hysteresis band: keep the last state
            row = self.db.execute("SELECT * FROM zone_state WHERE zone = ? AND subject = ?", (z["id"], subject)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO zone_state (zone, subject, inside, changed, notified) VALUES (?,?,?,?,NULL)",
                                (z["id"], subject, int(inside), now))
                self.db.commit()
                continue                                     # first sighting sets the state silently
            if bool(row["inside"]) == inside:
                continue
            notified = row["notified"]
            self.db.execute("UPDATE zone_state SET inside = ?, changed = ? WHERE zone = ? AND subject = ?",
                            (int(inside), now, z["id"], subject))
            self.db.commit()
            event = "enter" if inside else "exit"
            if z["alert"] not in (event, "both") or (notified and now - notified < cooldown):
                continue
            self.db.execute("UPDATE zone_state SET notified = ? WHERE zone = ? AND subject = ?", (now, z["id"], subject))
            self.db.commit()
            verb = "entered" if inside else "left"
            dist = f"{d:.0f} m" if d < 1000 else f"{d / 1000:.1f} km"   # from the centre (polygons: their centroid)
            raised.append(self.notify("geofence", f"{self.name(subject)} {verb} {z['name']}",
                                      f"at {lat:.5f},{lon:.5f}, {dist} from the centre, {hhmm(now)}", subject, lat, lon))
        return raised

    # -- Mesher hooks ----------------------------------------------------------------------------

    def on_event(self, event):
        kind, d = event.get("type"), event.get("data") or {}
        try:
            if kind == "beacon.received" and d.get("fix") and _num(d.get("lat")) and _num(d.get("lon")):
                self.track(f"beacon:{d['node_id']}", float(d["lat"]), float(d["lon"]))
            elif kind == "position.received" and _num(d.get("lat")) and _num(d.get("lon")):
                self.track(str(d["peer"]), float(d["lat"]), float(d["lon"]))
            elif kind == "message.received":
                self.keyword_sos(d)
            elif kind == "message.state" and d.get("state") in ("failed", "rejected") and d.get("id"):
                self.check_pending(only=d["id"])
        except Exception as exc:  # noqa: BLE001 -- never break the event bus
            self.ctx.log(f"safety: {kind} handling failed: {exc}")

    def keyword_sos(self, d: dict):
        """A free-text message with an alert word (sos, mayday, emergency) escalates like !sos."""
        from mesher import alerts
        content = d.get("content") or ""
        if content.strip().startswith(self.prefix) or d.get("group_id"):
            return
        word = alerts.keyword_in(content, self.ctx.cfg.get("alerts.keywords"), self.ctx.cfg)
        if not word:
            return
        peer, now = d["peer"], time.time()
        if now - self._sos_seen.get(peer, 0) < float(self.conf.get("cooldown_minutes") or 10) * 60:
            return
        self.check_in(peer, "sos", content[:200], now=now, push=False)   # ntfy/apprise already alert on keywords

    def _run(self):
        while not self._stop.wait(30):
            try:
                self.close_due()
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"safety: roll call check failed: {exc}")
            try:
                self.check_pending()
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"safety: pickup check failed: {exc}")

    def commands(self, dispatcher):
        self.prefix = dispatcher.prefix
        dispatcher.register("ok", self.cmd_state("ok"), "!ok [note]", "Check in: I am fine")
        dispatcher.register("need", self.cmd_state("need"), "!need <what>", "Check in: I need something (not urgent)")
        dispatcher.register("sos", self.cmd_state("sos"), "!sos [what]", "Emergency: alert the node's helpers by mesh and SMS")
        dispatcher.register("roster", self.cmd_roster, "!roster", "Who checked in, who needs help, who is silent")
        dispatcher.register("rollcall", self.cmd_rollcall, "!rollcall [minutes|stop]", "Ask every roster member to check in")

    def status(self) -> dict:
        self.reload()
        rc = self.open_rollcall()
        zones = []
        for z in self.conf.get("zones") or []:
            st = self.db.execute("SELECT subject, inside, changed FROM zone_state WHERE zone = ?", (z["id"],)).fetchall()
            zones.append({**z, "subjects": [{"subject": r["subject"], "name": self.name(r["subject"]),
                                             "inside": bool(r["inside"]), "changed": r["changed"]} for r in st]})
        notices = [dict(r) for r in self.db.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 30").fetchall()]
        return {"roster": self.roster(), "rollcall": dict(rc) if rc else None, "zones": zones, "notices": notices,
                "settings": {k: v for k, v in self.conf.items() if k != "zones"},
                "sms_ready": self._voipms() is not None, "notify_to": [{"peer": p, "name": self.name(p)} for p in self.admins()]}

    def routes(self, router):
        from fastapi import Body, HTTPException

        @router.get("/ext/safety/status", tags=["safety"])
        def safety_status():
            """Roster with check-in states, the open roll call, zones with who is inside, recent notices."""
            return self.status()

        @router.post("/ext/safety/rollcall", tags=["safety"])
        def safety_rollcall(body: dict = Body(default={})):
            """Start a roll call ({"minutes": 60}) or end the open one ({"stop": true})."""
            if body.get("stop"):
                rc = self.open_rollcall()
                if rc:
                    self.db.execute("UPDATE rollcalls SET deadline = ? WHERE id = ?", (time.time(), rc["id"]))
                    self.db.commit()
                return {"missing": self.close_due()}
            return self.start_rollcall(self.ctx.core.lxmf_address, body.get("minutes"))

        @router.put("/ext/safety/settings", tags=["safety"])
        def safety_settings(body: dict = Body(...)):
            """Replace settings and zones (same shape as safety.json)."""
            merged = {**self.reload(), **{k: v for k, v in body.items() if k in DEFAULTS}}
            try:
                return {k: v for k, v in self.save(merged).items()}
            except ValueError as exc:
                raise HTTPException(400, str(exc))

        @router.post("/ext/safety/notice", tags=["safety"])
        def safety_notice(body: dict = Body(...)):
            """A notice from another job on the node (uplink updates...): {"kind", "title", "text"}.
            Goes to the notify list over the mesh; by SMS only when kind is in sms_kinds."""
            title, text = str(body.get("title") or "").strip()[:80], str(body.get("text") or "").strip()[:600]
            if not title:
                raise HTTPException(400, "title is required")
            return self.notify(str(body.get("kind") or "notice")[:20], title, text)

        @router.post("/ext/safety/test", tags=["safety"])
        def safety_test(body: dict = Body(default={})):
            """Send a test notice through every channel (kind defaults to "test"; SMS only for sms_kinds)."""
            kind = str(body.get("kind") or "test")
            return self.notify(kind, "Test notice", f"from {self.ctx.core.display_name} at {hhmm(time.time())}")
