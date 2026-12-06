"""The tak Mesher extension: CoT building/parsing, what is published, the TCP stream both ways.
Run with Mesher's interpreter:
    python3 -m unittest discover -s pi/tak/tests
"""
import importlib.util
import json
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(os.path.dirname(HERE))
MESHER = os.environ.get("MESHER_SRC") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", "mesher")
if os.path.isdir(MESHER):
    sys.path.insert(0, MESHER)
try:
    from mesher import telemetry
    from mesher.commands import CommandDispatcher
    from mesher.config import Config, DEFAULTS, _merge
    from mesher.extensions.base import ExtensionContext
    from mesher.store import Store
except ImportError:  # pragma: no cover
    CommandDispatcher = None

PEER = "a1" * 16


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Messenger:
    def send(self, to, content, title="", **kw):
        pass


class Core:
    display_name, lxmf_address, reticulum, started_at, home = "BaseStation Pi", "0f1e2d3c4b5a69788796a5b4c3d2e1f0", None, 0.0, ""


class Loaded:
    def __init__(self, name, instance):
        self.name, self.instance = name, instance


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class Tak(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.node_json = os.path.join(self.tmp, "node.json")
        with open(self.node_json, "w") as fh:
            json.dump({"lat": 10.36, "lon": -120.77, "fix": True, "stale": False, "updated": time.time(), "alt": 120}, fh)
        self.port = free_port()
        cfg = Config(_merge(DEFAULTS, {"tak": {"multicast": False, "tcp_port": self.port, "no_worker": True,
                                               "node_json": self.node_json},
                                       "safety": {"no_worker": True}}), os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "m.db"))
        d = CommandDispatcher(cfg, self.store, Messenger(), Core())
        services = {"commands": d, "extensions": []}
        ctx = ExtensionContext(cfg=cfg, store=self.store, bus=None, messenger=Messenger(), core=Core(), home=self.tmp,
                               services=services)
        self.safety = load("safety_ext", os.path.join(PI, "safety", "mesher_ext", "safety.py")).Extension()
        self.safety.setup(ctx)
        self.safety.commands(d)
        services["extensions"].append(Loaded("safety", self.safety))
        self.d = d
        self.mod = load("tak_ext", os.path.join(PI, "tak", "mesher_ext", "tak.py"))
        self.ext = self.mod.Extension()
        self.ext.setup(ctx)

    def tearDown(self):
        self.ext.teardown()
        shutil.rmtree(self.tmp)

    def test_cot_roundtrip_and_escaping(self):
        raw = self.mod.cot("u1", "a-f-G-U-C", 10.1234567, -120.7654321, 'Ana <"&">', time.time(), 600, "a < b & c")
        ev = ET.fromstring(raw)
        self.assertEqual(ev.get("type"), "a-f-G-U-C")
        self.assertEqual(ev.find("detail/contact").get("callsign"), 'Ana <"&">')
        self.assertEqual(ev.find("detail/remarks").text, "a < b & c")
        p = self.mod.parse_cot(raw)
        self.assertEqual((p["lat"], p["lon"], p["callsign"]), (10.1234567, -120.7654321, 'Ana <"&">'))
        self.assertIsNone(self.mod.parse_cot(b"<nope/>"))
        self.assertIsNone(self.mod.parse_cot(b"garbage"))

    def test_split_stream(self):
        a = self.mod.cot("a", "a-f-G", 1, 2, "A", 0, 60)
        b = self.mod.cot("b", "a-f-G", 3, 4, "B", 0, 60)
        events, rest = self.mod.split_events(a + b[:40])
        self.assertEqual(events, [a])
        events, rest = self.mod.split_events(rest + b[40:])
        self.assertEqual(events, [b])
        self.assertEqual(rest, b"")

    def test_published_events(self):
        now = time.time()
        self.store.insert_beacon({"node_id": "0001", "seq": 1, "received": now, "fix": 3, "utc": now, "lat": 10.4,
                                  "lon": -120.1, "battery_percent": 77, "interval_s": 60, "speed_kmh": 36, "course": 90})
        self.store.insert_beacon({"node_id": "0002", "seq": 1, "received": now, "fix": 0, "utc": 0, "lat": None, "lon": None})
        self.store.insert_position(telemetry.position_row(PEER, telemetry.decode(telemetry.encode(10.5, -120.2)), "telemetry"))
        self.store.insert_position(telemetry.position_row("b2" * 16, telemetry.decode(telemetry.encode(10.6, -120.3)),
                                                          "telemetry", received=now - 3 * 86400))
        self.d.handle({"direction": "in", "peer": PEER, "content": "!sos stuck", "hops": 1}, None)
        evs = {e.get("uid"): e for e in (ET.fromstring(x) for x in self.ext.events(now))}
        self.assertEqual(set(evs), {"basestation-0f1e2d3c", "basestation-beacon-0001", f"lxmf-{PEER}", f"{PEER}-9-1-1"})
        node = evs["basestation-0f1e2d3c"]
        self.assertEqual(node.find("detail/contact").get("callsign"), "BaseStation Pi")
        self.assertEqual(node.find("point").get("hae"), "120.0")
        b = evs["basestation-beacon-0001"]
        self.assertEqual(b.find("detail/contact").get("callsign"), "Node001")
        self.assertEqual(b.find("detail/track").get("speed"), "10.00")
        self.assertIn("battery 77%", b.find("detail/remarks").text)
        sos = evs[f"{PEER}-9-1-1"]
        self.assertEqual(sos.get("type"), "b-a-o-tbl")
        self.assertIn("stuck", sos.find("detail/remarks").text)

    def test_tcp_stream_both_ways(self):
        a = socket.create_connection(("127.0.0.1", self.port), timeout=3)
        b = socket.create_connection(("127.0.0.1", self.port), timeout=3)
        for _ in range(50):
            if len(self.ext.clients) == 2:
                break
            time.sleep(0.05)
        self.assertEqual(self.ext.tick(), 2)                            # node event to both clients
        self.assertIn(b"basestation-0f1e2d3c", a.recv(65536))
        self.assertIn(b"basestation-0f1e2d3c", b.recv(65536))
        self.safety.save({**self.safety.conf, "zones": [{"name": "Camp", "lat": 10.0, "lon": -120.0, "radius_m": 1000,
                                                          "watch": ["tak:Ana"], "alert": "exit"}]})
        a.sendall(self.mod.cot("ANDROID-x", "a-f-G-U-C", 10.0, -120.0, "Ana", time.time(), 60))
        relayed = b.recv(65536)
        self.assertIn(b'callsign="Ana"', relayed)
        a.sendall(self.mod.cot("ANDROID-x", "a-f-G-U-C", 10.05, -120.0, "Ana", time.time(), 60))
        b.recv(65536)
        for _ in range(50):
            if self.safety.status()["notices"]:
                break
            time.sleep(0.05)
        self.assertIn("tak:Ana left Camp", self.safety.status()["notices"][0]["title"])
        self.assertEqual(list(self.ext.contacts), ["ANDROID-x"])
        a.sendall(self.mod.cot("basestation-beacon-0001", "a-f-G-U-C", 1, 1, "echo", time.time(), 60))
        time.sleep(0.2)
        self.assertNotIn("basestation-beacon-0001", self.ext.contacts)    # our own events never come back in
        a.close()
        b.close()


if __name__ == "__main__":
    unittest.main()
