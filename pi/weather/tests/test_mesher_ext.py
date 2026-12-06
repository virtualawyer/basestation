"""The !weather Mesher extension against a real Mesher dispatcher and store. Needs Mesher
importable; run with Mesher's interpreter:
    python3 -m unittest discover -s pi/weather/tests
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
MESHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", "mesher")
if os.path.isdir(MESHER):
    sys.path.insert(0, MESHER)
try:
    from mesher.commands import CommandDispatcher
    from mesher.config import Config, DEFAULTS, _merge
    from mesher.extensions.base import ExtensionContext
    from mesher.store import Store
except ImportError:  # pragma: no cover
    CommandDispatcher = None

SENDER = "ab" * 16


class Messenger:
    def __init__(self):
        self.sent = []

    def send(self, to, content, title=""):
        self.sent.append((to, content, title))


class Core:
    display_name, lxmf_address, reticulum, started_at, home = "BaseStation", "cd" * 16, None, 0.0, ""


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class WeatherCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "weather")
        os.makedirs(self.root)
        cfg = Config(_merge(DEFAULTS, {"weather": {"root": self.root}}), os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "c.db"))
        self.m = Messenger()
        self.d = CommandDispatcher(cfg, self.store, self.m, Core())
        spec = importlib.util.spec_from_file_location("weather_ext", os.path.join(os.path.dirname(HERE), "mesher_ext", "weather.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.ext = mod.Extension()
        self.ext.setup(ExtensionContext(cfg=cfg, store=self.store, bus=None, messenger=self.m, core=Core(), home=self.tmp, services={}))
        self.ext.commands(self.d)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def say(self, text):
        self.assertTrue(self.d.handle({"direction": "in", "peer": SENDER, "content": text, "hops": 1}))
        return self.m.sent[-1][1]

    def run_dir(self, digest, age_s):
        stamp = time.strftime("%Y%m%d-%H%M", time.localtime(time.time() - age_s))
        run = os.path.join(self.root, stamp)
        os.makedirs(run)
        with open(os.path.join(run, "digest.txt"), "w") as fh:
            fh.write(digest + "\n")
        from datetime import datetime, timezone
        with open(os.path.join(run, "weather.json"), "w") as fh:
            json.dump({"time": datetime.fromtimestamp(time.time() - age_s, timezone.utc).isoformat(), "digest": digest}, fh)
        os.symlink(stamp, os.path.join(self.root, "latest"))

    def test_no_download_yet(self):
        self.assertEqual(self.say("!weather"), "No weather downloaded yet.")

    def test_digest_with_age_and_hint(self):
        self.run_dir("Weather 19/10 11:31: today rain 84%", 45 * 60)
        self.assertEqual(self.say("!weather"), "Weather 19/10 11:31: today rain 84% (45 min ago) !weather on for 3 a day.")
        self.assertEqual(self.m.sent[-1][2], "Mesher")

    def test_stale_digest_says_so(self):
        self.run_dir("Weather 17/10 05:31: today rain 10%", 30 * 3600)
        self.assertIn("(stale, 30 h old: no uplink)", self.say("!weather"))

    def test_on_off_manage_the_group(self):
        self.assertIsNone(self.store.get_group("weather"))
        self.assertTrue(self.say("!weather on").startswith("Subscribed"))
        g = self.store.get_group("weather")
        self.assertEqual((g["name"], g["open"], g["post_policy"], g["members"]), ("Weather", 1, "admins", 1))
        self.assertTrue(self.say("!weather on").startswith("You already get"))
        self.run_dir("Weather 19/10 11:31: today rain 84%", 60)
        self.assertEqual(self.say("!weather"), "Weather 19/10 11:31: today rain 84% (1 min ago)")   # no hint once subscribed
        self.assertTrue(self.say("!weather off").startswith("Unsubscribed"))
        self.assertIsNone(self.store.get_member("weather", SENDER))
        self.assertTrue(self.say("!WEATHER OFF").startswith("You were not subscribed"))
        self.assertTrue(self.say("!weather maybe").startswith("Usage: !weather"))

    def test_listed_in_help(self):
        self.assertIn("!weather", self.say("!help"))


if __name__ == "__main__":
    unittest.main()
