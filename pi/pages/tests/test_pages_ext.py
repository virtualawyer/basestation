"""The pages Mesher extension: page rendering from node files, micron safety, roll call board.
Run with Mesher's interpreter:
    python3 -m unittest discover -s pi/pages/tests
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(os.path.dirname(HERE))
MESHER = os.environ.get("MESHER_SRC") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", "mesher")
if os.path.isdir(MESHER):
    sys.path.insert(0, MESHER)
try:
    from mesher.commands import CommandDispatcher
    from mesher.config import Config, DEFAULTS, _merge
    from mesher.extensions.base import ExtensionContext
    from mesher.store import Store
except ImportError:  # pragma: no cover
    CommandDispatcher = None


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


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        wx = os.path.join(self.tmp, "weather")
        os.makedirs(wx)
        with open(os.path.join(wx, "weather.json"), "w") as fh:
            json.dump({"time": time.time() - 600, "digest": "Weather near Pine Grove: rain 6%, 25-32C",
                       "position": {"place": "near Pine Grove", "label": "last GPS fix 2 h ago"}}, fh)
        with open(os.path.join(wx, "report.txt"), "w") as fh:
            fh.write("> injected heading\nTuesday: `F00f blue` storms\n- not a divider\n")
        with open(os.path.join(self.tmp, "node.json"), "w") as fh:
            json.dump({"lat": 10.36276, "lon": -120.77878, "fix": False, "stale": True, "fixed_at": time.time() - 7200}, fh)
        with open(os.path.join(self.tmp, "uplink.json"), "w") as fh:
            json.dump({"uplink": {"up": True, "last_up": time.time() - 120}}, fh)
        cfg = Config(_merge(DEFAULTS, {"pages": {"weather_dir": wx, "uplink_state": os.path.join(self.tmp, "uplink.json"),
                                                 "node_json": os.path.join(self.tmp, "node.json")},
                                       "safety": {"no_worker": True}}),
                     os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "m.db"))
        self.d = CommandDispatcher(cfg, self.store, Messenger(), Core())
        services = {"commands": self.d, "extensions": []}
        ctx = ExtensionContext(cfg=cfg, store=self.store, bus=None, messenger=Messenger(), core=Core(), home=self.tmp,
                               services=services)
        self.safety = load("safety_ext", os.path.join(PI, "safety", "mesher_ext", "safety.py")).Extension()
        self.safety.setup(ctx)
        self.safety.commands(self.d)
        services["extensions"].append(Loaded("safety", self.safety))
        self.mod = load("pages_ext", os.path.join(PI, "pages", "mesher_ext", "pages.py"))
        self.ext = self.mod.Extension()
        self.ext.setup(ctx)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_no_destination_without_reticulum(self):
        self.assertIsNone(self.ext.destination)
        self.assertEqual(self.ext.address, "")

    def test_index_and_menu(self):
        p = self.ext.render("index")
        self.assertTrue(p.startswith(">BaseStation Pi\n"))
        self.assertIn("10.36276, -120.77878 near Pine Grove (last fix 2 h ago)", p)
        self.assertIn("Weather near Pine Grove: rain 6%", p)
        for page in self.mod.PAGES:
            self.assertIn(f":/page/{page}.mu]", p)

    def test_weather_escapes_micron(self):
        p = self.ext.render("weather")
        self.assertIn("\n > injected heading", p)                 # not a heading any more
        self.assertIn("'F00f blue' storms", p)                     # no colour code
        self.assertIn("\n - not a divider", p)
        self.assertNotIn("`F00f", p)

    def test_checkin_board_from_safety(self):
        self.d.handle({"direction": "in", "peer": "a1" * 16, "content": "!sos broken `leg`", "hops": 1}, None)
        self.d.handle({"direction": "in", "peer": "b2" * 16, "content": "!ok", "hops": 1}, None)
        p = self.ext.render("checkin")
        lines = p.splitlines()
        sos = [l for l in lines if "a1a1a1a1" in l][0]
        self.assertTrue(sos.startswith("`Ff00SOS"), sos)
        self.assertIn("broken 'leg'", sos)
        self.assertTrue([l for l in lines if "b2b2b2b2" in l][0].startswith("`F0a0OK"))

    def test_alerts_node_help_and_missing(self):
        self.assertIn("No quakes or disasters recorded", self.ext.render("alerts"))
        self.store.insert_feed_item("usgs_earthquakes", "us1", "M5.1 - 20 km SW of Rivertown, depth 30 km", 10.5, -120.6)
        p = self.ext.render("alerts")
        self.assertIn("`!Quake`!", p)
        self.assertIn("M5.1 - 20 km SW of Rivertown", p)
        self.assertIn("Internet last seen: 2 min ago", p)
        self.assertIn("LXMF address: 0f1e2d3c4b5a69788796a5b4c3d2e1f0", self.ext.render("node"))
        self.assertIn("!sos [what]", self.ext.render("help"))
        self.assertTrue(self.ext.render("nope").startswith(">Not found"))
        os.remove(os.path.join(self.tmp, "uplink.json"))
        self.assertIn("Internet last seen: not yet", self.ext.render("alerts"))

    def test_serve_bytes_and_size_cap(self):
        out = self.ext._serve("/page/index.mu", None, b"r", b"l", None, time.time())
        self.assertIsInstance(out, bytes)
        self.assertLessEqual(len(out), self.mod.MAX_PAGE)
        self.assertEqual(self.ext.served, 1)


if __name__ == "__main__":
    unittest.main()
