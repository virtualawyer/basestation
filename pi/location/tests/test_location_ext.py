"""The !location Mesher extension against a real Mesher dispatcher and store. Needs Mesher
importable; run with Mesher's interpreter:
    python3 -m unittest discover -s pi/location/tests
MESHER_SRC points at another Mesher checkout (default: the mesher checkout next to this repo).
Skipped under a Python without Mesher.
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
    import LXMF
    from mesher import telemetry
    from mesher.commands import CommandDispatcher
    from mesher.config import Config, DEFAULTS, _merge
    from mesher.extensions.base import ExtensionContext
    from mesher.store import Store
except ImportError:  # pragma: no cover
    CommandDispatcher = None

SENDER = "ab" * 16
BEACHSIDE = (10.2993, -120.8396)
RIVERTOWN = (10.632, -120.44)


class Messenger:
    def __init__(self):
        self.sent = []

    def send(self, to, content, title=""):
        self.sent.append((to, content, title))


class Core:
    display_name, lxmf_address, reticulum, started_at, home = "BaseStation Pi", "cd" * 16, None, 0.0, ""


class Msg:
    def __init__(self, fields=None):
        self.fields = fields or {}


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class LocationCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.node_json = os.path.join(self.tmp, "node.json")
        self.state = os.path.join(self.tmp, "state.json")
        cfg = Config(_merge(DEFAULTS, {"location": {"node_json": self.node_json, "weather_state": self.state,
                                                    "weather_module": os.path.join(PI, "weather", "basestation_weather.py")}}),
                     os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "m.db"))
        self.m = Messenger()
        self.d = CommandDispatcher(cfg, self.store, self.m, Core())
        spec = importlib.util.spec_from_file_location("location_ext", os.path.join(os.path.dirname(HERE), "mesher_ext", "location.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.mod = mod
        self.ext = mod.Extension()
        self.ext.setup(ExtensionContext(cfg=cfg, store=self.store, bus=None, messenger=self.m, core=Core(), home=self.tmp, services={}))
        self.ext.commands(self.d)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def node(self, **doc):
        with open(self.node_json, "w") as fh:
            json.dump(doc, fh)

    def say(self, text, fields=None):
        self.assertTrue(self.d.handle({"direction": "in", "peer": SENDER, "content": text, "hops": 1}, Msg(fields)))
        return self.m.sent[-1][1]

    def test_no_fix_ever(self):
        self.node(updated=time.time(), fix=False, mode=1)
        self.assertEqual(self.say("!location"), "BaseStation Pi has no GPS fix yet, so its position is unknown.")

    def test_current_fix_no_asker_position(self):
        t = time.time()
        self.node(updated=t, fix=True, lat=BEACHSIDE[0], lon=BEACHSIDE[1], fixed_at=t - 30)
        r = self.say("!location")
        self.assertTrue(r.startswith("BaseStation Pi: 10.29930, -120.83960 near Beachside (GPS fix now)."), r)
        self.assertIn("Share your location (Sideband) or send !location <lat>,<lon>", r)
        self.assertEqual(self.m.sent[-1][2], "Mesher")

    def test_distance_from_telemetry_in_the_message(self):
        t = time.time()
        self.node(updated=t, fix=True, lat=BEACHSIDE[0], lon=BEACHSIDE[1], fixed_at=t)
        r = self.say("!location", {LXMF.FIELD_TELEMETRY: telemetry.encode(*RIVERTOWN)})
        self.assertIn("It is 57.3 km SW of you, bearing 230 deg (your shared location).", r)

    def test_distance_from_typed_coordinates(self):
        t = time.time()
        self.node(updated=t, fix=True, lat=BEACHSIDE[0], lon=BEACHSIDE[1], fixed_at=t)
        self.assertIn("57.3 km SW of you", self.say("!location 10.632,-120.44"))
        self.assertIn("57.3 km SW of you", self.say("!location 10.632 -120.44"))
        self.assertIn("You are right here (the position you sent)", self.say("!location 10.2993, -120.8396"))
        self.assertTrue(self.say("!location here").startswith("Usage: !location"))

    def test_distance_from_stored_position_and_its_age(self):
        t = time.time()
        self.node(updated=t, fix=True, lat=BEACHSIDE[0], lon=BEACHSIDE[1], fixed_at=t)
        self.store.insert_position(telemetry.position_row(SENDER, telemetry.decode(telemetry.encode(*RIVERTOWN)), "telemetry", received=t - 600))
        self.assertIn("57.3 km SW of you, bearing 230 deg (your location shared 10 min ago)", self.say("!location"))
        self.store.insert_position(telemetry.position_row(SENDER, telemetry.decode(telemetry.encode(*RIVERTOWN)), "telemetry", received=t - 2 * 86400))
        self.store._exec("DELETE FROM positions WHERE received > ?", (t - 3600,))
        self.assertIn("Share your location", self.say("!location"))      # older than 24 h: not used

    def test_stale_fix_and_weather_state_fallback(self):
        t = time.time()
        self.node(updated=t, fix=False, stale=True, lat=RIVERTOWN[0], lon=RIVERTOWN[1], fixed_at=t - 7200)
        self.assertIn("near Rivertown (last GPS fix 2 h ago)", self.say("!location"))
        with open(self.state, "w") as fh:
            json.dump({"last_fix": {"lat": BEACHSIDE[0], "lon": BEACHSIDE[1], "at": t - 600}}, fh)
        self.assertIn("near Beachside (last GPS fix 10 min ago)", self.say("!location"))   # newer fix wins
        os.remove(self.node_json)
        self.assertIn("near Beachside", self.say("!location"))                              # console file gone

    def test_console_stopped_writing(self):
        t = time.time()
        self.node(updated=t - 3600, fix=True, lat=BEACHSIDE[0], lon=BEACHSIDE[1], fixed_at=t - 3600)
        self.assertIn("(last GPS fix 60 min ago)", self.say("!location"))

    def test_helpers(self):
        self.assertEqual(self.mod.dist_text(0.42), "420 m")
        self.assertEqual(self.mod.dist_text(57.31), "57.3 km")
        self.assertEqual(self.mod.dist_text(345.6), "346 km")
        self.assertEqual(self.mod.ago(45), "45 s")
        self.assertEqual(self.mod.ago(600), "10 min")
        self.assertIn("!location", self.say("!help"))


if __name__ == "__main__":
    unittest.main()
