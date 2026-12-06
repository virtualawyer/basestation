"""Mesher extension: the node's own NomadNet pages, browsable over LoRa with no IP network.

Installed by pi/pages/install.sh into Mesher's home (/var/lib/mesher/extensions/pages.py) and
enabled in [extensions] enabled. Registers a NomadNet node destination (nomadnetwork.node) on
Mesher's own identity, so the page address stays the same as long as the node keeps its identity
(the backup carries it). Any NomadNet client (NomadNet, MeshChat, Sideband's page browser where
available) finds it by the announce and opens /page/index.mu.

Pages are built on request from what is on the node, so they are never stale:
    index    node name, GPS position, menu
    weather  the latest digest and the full forecast report (weather job)
    checkin  the roll call board (safety extension)
    alerts   quakes and disasters (Mesher's USGS + GDACS feeds), tropical storms (weather job)
    node     radio interfaces, peers heard, uptime, versions
    help     the mesh commands this node answers

Settings ([pages] in config.toml, all optional): name, announce_hours (default 6),
weather_dir, uplink_state, node_json.
"""
from __future__ import annotations

import json
import os
import threading
import time

import RNS

from mesher.extensions.base import Extension as Base

WEATHER_DIR = "/srv/local/weather/latest"
UPLINK_STATE = "/srv/local/uplink/state.json"
NODE_JSON = "/opt/meshpi/state/maps/viewer/node.json"
PAGES = ("index", "weather", "checkin", "alerts", "node", "help")
MAX_PAGE = 6000             # bytes; a page crosses LoRa in a few seconds at 3.5 kbps


def esc(text) -> str:
    """Make arbitrary text safe for micron: no formatting backticks, no line-start markup."""
    out = []
    for line in str(text or "").replace("`", "'").replace("\\", "/").splitlines():
        if line[:1] in (">", "<", "-", "#") and line.strip():
            line = " " + line
        out.append(line)
    return "\n".join(out)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


def read_text(path, limit=4000):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""


def ago(seconds):
    s = max(0, int(seconds))
    return f"{s} s" if s < 90 else (f"{s // 60} min" if s < 5400 else (f"{s // 3600} h" if s < 2 * 86400 else f"{s // 86400} days"))


class Extension(Base):
    name = "pages"
    description = "NomadNet pages over LoRa: weather, roll call, alerts, node status"

    def setup(self, ctx):
        self.ctx = ctx
        cfg = ctx.cfg
        self.title = str(cfg.get("pages.name") or getattr(ctx.core, "display_name", "") or "BaseStation")
        self.weather_dir = str(cfg.get("pages.weather_dir") or WEATHER_DIR)
        self.uplink_state = str(cfg.get("pages.uplink_state") or UPLINK_STATE)
        self.node_json = str(cfg.get("pages.node_json") or NODE_JSON)
        self.announce_s = float(cfg.get("pages.announce_hours") or 6) * 3600
        self.served = 0
        self.destination = None
        self._stop = threading.Event()
        identity = getattr(ctx.core, "identity", None)
        if identity is not None and getattr(ctx.core, "reticulum", None) is not None:
            self.destination = RNS.Destination(identity, RNS.Destination.IN, RNS.Destination.SINGLE, "nomadnetwork", "node")
            for page in PAGES:
                self.destination.register_request_handler(f"/page/{page}.mu", response_generator=self._serve,
                                                          allow=RNS.Destination.ALLOW_ALL)
            threading.Thread(target=self._announcer, name="pages-announce", daemon=True).start()
            ctx.log(f"pages: NomadNet node <{self.destination.hash.hex()}> serving {len(PAGES)} pages")

    def teardown(self):
        self._stop.set()

    @property
    def address(self) -> str:
        return self.destination.hash.hex() if self.destination else ""

    def _announcer(self):
        time.sleep(20)                    # let Mesher's own LXMF announce go first
        while not self._stop.is_set():
            try:
                self.destination.announce(app_data=self.title.encode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"pages: announce failed: {exc}")
            if self._stop.wait(self.announce_s):
                return

    def _serve(self, path, data, request_id, link_id, remote_identity, requested_at):
        page = os.path.basename(path)[:-3] if path.endswith(".mu") else ""
        self.served += 1
        try:
            return self.render(page).encode("utf-8")[:MAX_PAGE]
        except Exception as exc:  # noqa: BLE001 -- a broken source must not kill the page
            self.ctx.log(f"pages: {path} failed: {exc}")
            return f">Error\n\nThis page could not be built ({esc(exc)}).\n\n`[Home`:/page/index.mu]".encode()

    # -- rendering -------------------------------------------------------------------------------

    def menu(self) -> str:
        links = " | ".join(f"`[{p.capitalize() if p != 'checkin' else 'Roll call'}`:/page/{p}.mu]" for p in PAGES)
        return f"\n-\n{links}\n"

    def render(self, page: str) -> str:
        body = getattr(self, f"page_{page}", None)
        if body is None:
            return f">Not found\n\nNo page called {esc(page)}.{self.menu()}"
        return body() + self.menu()

    def page_index(self) -> str:
        now = time.time()
        node = read_json(self.node_json)
        wx = read_json(os.path.join(self.weather_dir, "weather.json"))
        place = (wx.get("position") or {}).get("place") or ""
        if node.get("lat") is not None:
            fix = "GPS fix now" if node.get("fix") and not node.get("stale") else \
                (f"last fix {ago(now - node['fixed_at'])} ago" if node.get("fixed_at") else "no fix")
            where = f"{node['lat']:.5f}, {node['lon']:.5f} {place} ({fix})"
        else:
            where = "position unknown"
        lxmf = getattr(self.ctx.core, "lxmf_address", "")
        return (f">{esc(self.title)}\n\nOff-grid BaseStation node. Message it over LXMF: `!{lxmf}`!\n"
                f"Position: {esc(where)}\nTime here: {time.strftime('%Y-%m-%d %H:%M %Z')}\n\n"
                f">>Today\n{esc(wx.get('digest') or 'No weather report yet.')}\n\n"
                f">>Pages\n`[Weather`:/page/weather.mu]  forecast and storms\n"
                f"`[Roll call`:/page/checkin.mu]  who checked in\n"
                f"`[Alerts`:/page/alerts.mu]  quakes, disasters, storms\n"
                f"`[Node`:/page/node.mu]  radio and status\n`[Help`:/page/help.mu]  commands\n")

    def page_weather(self) -> str:
        wx = read_json(os.path.join(self.weather_dir, "weather.json"))
        report = read_text(os.path.join(self.weather_dir, "report.txt"), 3500)
        when = f"Updated {time.strftime('%d/%m %H:%M', time.localtime(wx['time']))}" if wx.get("time") else "No run yet"
        return (f">Weather\n\n{esc(when)}. {esc((wx.get('position') or {}).get('label') or '')}\n\n"
                f"{esc(wx.get('digest') or '')}\n\n>>Report\n{esc(report or 'No report on the node yet.')}\n")

    def _safety(self):
        for loaded in self.ctx.services.get("extensions") or []:
            if getattr(loaded, "name", "") == "safety" and getattr(loaded, "instance", None) is not None:
                return loaded.instance
        return None

    def page_checkin(self) -> str:
        s = self._safety()
        if s is None:
            return ">Roll call\n\nThe roll call is not running on this node."
        st = s.status()
        now = time.time()
        lines = [">Roll call", ""]
        rc = st.get("rollcall")
        if rc:
            lines.append(f"Roll call open until {time.strftime('%H:%M', time.localtime(rc['deadline']))}.")
        colors = {"sos": "`Ff00", "need": "`Ffa0", "waiting": "`F888", "unknown": "`F888", "ok": "`F0a0"}
        for r in st["roster"]:
            when = f", {ago(now - r['at'])} ago" if r.get("at") else ""
            note = f": {esc(r['note'][:60])}" if r.get("note") and r["state"] in ("need", "sos") else ""
            lines.append(f"{colors.get(r['state'], '')}{r['state'].upper():8}`f {esc(r['name'])}{note}{when}")
        if not st["roster"]:
            lines.append("Nobody on the roster yet.")
        lines += ["", "Check in by messaging the node: !ok, !need <what>, !sos <what>."]
        return "\n".join(lines)

    def page_alerts(self) -> str:
        """Quakes and disasters from Mesher's feeds (fetched whenever the uplink is up), storms from the weather job."""
        now, items = time.time(), []
        for feed, label in (("usgs_earthquakes", "Quake"), ("gdacs", "Disaster")):
            try:
                for r in self.ctx.store.list_feed_items(feed, 15):
                    items.append((float(r.get("first_seen") or 0), label, r.get("summary") or ""))
            except Exception:  # noqa: BLE001 -- the feed may never have run
                pass
        items.sort(reverse=True)
        up = read_json(self.uplink_state).get("uplink") or {}
        last = f"{ago(now - up['last_up'])} ago" if up.get("last_up") else "not yet"
        lines = [">Alerts", "", f"Internet last seen: {last}. Quakes (USGS) and disasters (GDACS) near the node,",
                 "fetched whenever the uplink is up.", ""]
        for at, label, summary in items[:20]:
            lines.append(f"`!{label}`!  {time.strftime('%d/%m %H:%M', time.localtime(at))}  {esc(summary)[:280]}")
        if not items:
            lines.append("No quakes or disasters recorded.")
        nhc = read_text(os.path.join(self.weather_dir, "nhc.txt"), 1200).strip()
        if nhc:
            lines += ["", ">>Tropical storms (NHC)", esc(nhc)]
        return "\n".join(lines)

    def page_node(self) -> str:
        core, now = self.ctx.core, time.time()
        lines = [">Node", "", f"LXMF address: {getattr(core, 'lxmf_address', '')}", f"Pages address: {self.address}"]
        started = getattr(core, "started_at", 0) or 0
        if started:
            lines.append(f"Up for {ago(now - started)}.")
        try:
            stats = RNS.Transport.owner.get_interface_stats() if RNS.Transport.owner else {}
            for i in (stats or {}).get("interfaces", []):
                up = "up" if i.get("status") else "down"
                lines.append(f"  {esc(i.get('short_name') or i.get('name'))}: {up}")
        except Exception:  # noqa: BLE001 -- interface stats are a nicety
            pass
        try:
            peers = self.ctx.store.list_peers() if hasattr(self.ctx.store, "list_peers") else []
            day = [p for p in peers if now - float(p.get("last_seen") or 0) < 86400]
            lines.append(f"Peers heard in 24 h: {len(day)}")
        except Exception:  # noqa: BLE001
            pass
        lines.append(f"Pages served since start: {self.served}")
        return "\n".join(lines)

    def page_help(self) -> str:
        lines = [">Help", "", "Send these as LXMF messages to the node:", ""]
        d = self.ctx.services.get("commands")
        for c in (d.list() if d is not None else []):
            if c.get("enabled"):
                lines.append(f"`!{esc(c['usage'])}`!  {esc(c['description'])}")
        return "\n".join(lines)

    def routes(self, router):
        @router.get("/ext/pages/status", tags=["pages"])
        def pages_status():
            """The NomadNet node address, the page list and how many were served."""
            return {"address": self.address, "name": self.title, "pages": [f"/page/{p}.mu" for p in PAGES],
                    "served": self.served}

        @router.get("/ext/pages/render/{page}", tags=["pages"])
        def pages_render(page: str):
            """A page's micron source, as a client would receive it (for previews and tests)."""
            return {"page": page, "micron": self.render(page)[:MAX_PAGE]}
