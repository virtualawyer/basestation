"""meshbridge_config.apply on a mesh-api-shaped config. Stdlib:  python3 -m unittest discover -s pi/meshbridge/tests"""
import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("mbc", os.path.join(os.path.dirname(HERE), "meshbridge_config.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
STOCK = {"serial_port": "/dev/ttyUSB0", "use_wifi": False, "meshtastic_enabled": True, "ai_provider": "lmstudio, openai",
         "reply_in_channels": True, "reply_in_directs": True, "enable_twilio": False,
         "meshcore": {"enabled": False, "connection_type": "serial", "serial_port": "/dev/ttyUSB1", "bridge_enabled": True},
         "firmware": {"auto_check": True, "allow_flashing": False}, "mcp": {"enabled": False, "require_auth": True},
         "channel_names": {"0": "LongFast"}}


class Config(unittest.TestCase):
    def test_quiet_defaults(self):
        c = M.apply(STOCK)
        self.assertEqual((c["ai_provider"], c["reply_in_channels"], c["reply_in_directs"]), ("", False, False))
        self.assertFalse(c["firmware"]["auto_check"])
        self.assertFalse(c["mcp"]["enabled"])
        self.assertEqual(c["channel_names"], {"0": "LongFast"})          # untouched keys survive
        self.assertTrue(c["meshcore"]["bridge_enabled"])
        self.assertEqual(STOCK["ai_provider"], "lmstudio, openai")      # input not modified

    def test_meshcore_only_uses_the_one_radio(self):
        c = M.apply(M.apply(STOCK), meshtastic=False, meshcore=True)
        self.assertFalse(c["meshtastic_enabled"])
        self.assertEqual((c["meshcore"]["enabled"], c["meshcore"]["serial_port"]), (True, "/dev/ttyUSB0"))
        c = M.apply(c, meshtastic=True, meshcore=False)
        self.assertEqual((c["meshtastic_enabled"], c["meshcore"]["enabled"], c["meshcore"]["serial_port"]), (True, False, "/dev/ttyUSB1"))

    def test_cli_rewrites_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(STOCK, fh)
        try:
            M.main([fh.name, "--meshtastic", "off", "--meshcore", "on"])
            c = json.load(open(fh.name))
            self.assertEqual((c["meshtastic_enabled"], c["meshcore"]["enabled"]), (False, True))
        finally:
            os.remove(fh.name)


if __name__ == "__main__":
    unittest.main()
