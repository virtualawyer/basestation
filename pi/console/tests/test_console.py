"""BaseStation Console checks: parsers, validation, auth and the API, with every
system command faked. Run:  python3 -m unittest discover -s pi/console/tests
"""
import http.client
import urllib.parse
import json
import os
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import console as c  # noqa: E402

NMCLI_WIFI = (
    "*:HomeWiFi_5G:100:WPA2:5745 MHz:02\\:00\\:00\\:00\\:01\\:64\n"
    ":HomeWiFi_2.4:100:WPA2:2437 MHz:02\\:00\\:00\\:00\\:01\\:60\n"
    ":ExampleWiFi-5:80:WPA2:5180 MHz:02\\:00\\:00\\:00\\:00\\:E0\n"
    ":ExampleWiFi-5:60:WPA2:5180 MHz:02\\:00\\:00\\:00\\:00\\:E1\n"
    ":eufy Smart Plug-5e14:82::2422 MHz:F0\\:85\\:C1\\:FE\\:5E\\:14\n"
    "::50:WPA2:2412 MHz:AA\\:BB\\:CC\\:DD\\:EE\\:FF\n"
)
CALLS = []


def fake_run(cmd, timeout=20, stdin=None):
    CALLS.append(list(cmd))
    key = " ".join(cmd)
    if cmd[0] == "nmcli" and "wifi" in cmd and "list" in cmd:
        return 0, NMCLI_WIFI, ""
    if cmd[:3] == ["nmcli", "-t", "-f"] and cmd[3] == "NAME,TYPE":
        return 0, "HomeWiFi_5G:802-11-wireless\nnetplan-eth0:802-3-ethernet\n", ""
    if cmd[:3] == ["nmcli", "-t", "-f"] and cmd[3] == "DEVICE,TYPE,STATE,CONNECTION":
        return 0, "eth0:ethernet:unavailable:\nwlan0:wifi:connected:HomeWiFi_5G\nlo:loopback:unmanaged:\n", ""
    if cmd[:3] == ["nmcli", "-t", "-f"] and cmd[3] == "WIFI":
        return 0, "enabled\n", ""
    if cmd[:2] == ["nmcli", "con"] and cmd[2] == "add":
        return 0, "Connection 'X' successfully added.\n", ""
    if cmd[:2] == ["nmcli", "con"] and cmd[2] == "up":
        if cmd[3] == "BadPass":
            return 4, "", "Error: Connection activation failed: Secrets were required, but not provided.\n"
        return 0, "Connection successfully activated\n", ""
    if cmd[:2] == ["nmcli", "con"] and cmd[2] == "delete":
        return 0, "", ""
    if cmd[:2] == ["nmcli", "dev"] and cmd[2] == "wifi" and cmd[3] == "rescan":
        return 0, "", ""
    if cmd[:3] == ["ip", "-4", "route"]:
        return 0, "default via 192.168.1.1 dev wlan0 proto dhcp src 192.168.1.50 metric 600\n", ""
    if cmd[0] == "ping":
        return (0 if cmd[-1] == "192.168.1.1" else 1), "", ""
    if cmd[0] == "ip":
        return 0, "2: wlan0    inet 192.168.1.50/24 brd 192.168.1.255 scope global dynamic\n" if "wlan0" in cmd else "", ""
    if cmd == ["bluetoothctl", "show"]:
        return 0, "Controller DC:A6:32:00:00:01 (public)\n\tName: basestation\n\tPowered: yes\n\tPairable: no\n", ""
    if cmd == ["bluetoothctl", "devices", "Paired"]:
        return 0, "Device AA:BB:CC:DD:EE:01 Logitech K380\n", ""
    if cmd == ["bluetoothctl", "devices"]:
        return 0, "Device AA:BB:CC:DD:EE:01 Logitech K380\nDevice 6F:94:A7:12:47:14 6F-94-A7-12-47-14\nDevice 11:22:33:44:55:66 Pixel 8\n", ""
    if cmd[:2] == ["bluetoothctl", "info"]:
        if cmd[2] == "AA:BB:CC:DD:EE:01":
            return 0, "Device AA:BB:CC:DD:EE:01 (public)\n\tName: Logitech K380\n\tIcon: input-keyboard\n\tPaired: yes\n\tTrusted: yes\n\tConnected: yes\n", ""
        return 0, "Device X\n\tIcon: phone\n\tPaired: no\n", ""
    if cmd[:2] == ["bluetoothctl", "power"] or cmd[:3] == ["bluetoothctl", "--timeout", "12"]:
        return 0, "", ""
    if cmd[0] == "gpspipe":
        return 0, ('{"class":"TPV","mode":3,"lat":10.2993,"lon":-120.8396,"altMSL":38.2,"speed":0.1,"time":"2026-10-18T01:02:03.000Z"}\n'
                   '{"class":"SKY","uSat":9,"nSat":14}\n'), ""
    if cmd[:2] == ["chronyc", "-c"]:
        return 0, "#,?,GPS,0,4,0,0,0,0,0\n^,*,138.59.135.28,3,6,377,40,0.000257,0.000254,0.03\n", ""
    if cmd[:2] == ["systemctl", "is-active"]:
        return 0, "active\n", ""
    if cmd[:2] == ["systemctl", "show"]:
        if "--value" in cmd:
            return 0, "active\nrunning\n" + cmd[2] + " description\n", ""
        return 0, f"Description={cmd[2]} description\nActiveState=active\nSubState=running\n", ""   # systemd's order, not -p order
    if cmd[0] == "systemctl":
        return 0, "", ""
    if cmd[:3] == ["docker", "ps", "-a"]:
        return 0, "kiwix\trunning\tUp 2 hours\nkavita\trunning\tUp 2 hours (healthy)\ncaddy\texited\tExited (1)\nother\trunning\tUp\n", ""
    if cmd[0] == "docker":
        return 0, "", ""
    if cmd[0] == "journalctl":
        return 0, "line1\nline2\n", ""
    if cmd == ["uptime", "-p"]:
        return 0, "up 3 hours, 2 minutes\n", ""
    if cmd[0] == "df":
        return 0, "  Size Avail Use%\n29000M 22000M  23%\n", ""
    if cmd == ["hostname"]:
        return 0, "basestation\n", ""
    if cmd == ["hostname", "-I"]:
        return 0, "192.168.1.50 172.17.0.1\n", ""
    if cmd[0] == "timedatectl":
        return 0, "Etc/GMT+6\nyes\n", ""
    if cmd[0] == "findmnt":
        return 1, "", ""
    if cmd[0] == "lsblk":
        return 0, json.dumps({"blockdevices": [
            {"name": "/dev/mmcblk0", "type": "disk", "tran": None, "children": []},
            {"name": "/dev/sda", "type": "disk", "tran": "usb", "size": "931.5G", "model": "Elements 25A3",
             "children": [{"name": "/dev/sda1", "fstype": "ext4", "size": "931.5G", "mountpoint": None, "label": "MEDIA"}]},
        ]}), ""
    if cmd[0].endswith("python") and cmd[1] == "-c" and "RSCP1" in cmd[2]:
        return 0, "RSCP1:QmFzZVN0YXRpb24gUGk:0f1e2d3c4b5a69788796a5b4c3d2e1f0:a1b2c3d4e5f60718293a4b5c6d7e8f90:" + "A" * 86 + "\n", ""
    if cmd[0].endswith("python") and cmd[1] == "-c" and "qrcode" in cmd[2]:
        return 0, "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><path d='M0 0h1v1H0z'/></svg>", ""
    if cmd[0] == "du":
        return 0, "1.2G\t" + cmd[2] + "\n", ""
    return 127, "", "unexpected command in test: " + key


class Base(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        self._run = c.run
        c.run = fake_run
        c.LAST_FIX.clear()
        self.tmp = tempfile.mkdtemp()
        c.CONFIG = dict(c.DEFAULTS)
        c.CONFIG["node_json"] = os.path.join(self.tmp, "viewer", "node.json")
        c.CONFIG["mesher_env"] = os.path.join(self.tmp, "nope.env")
        c.CONFIG["mesher_url"] = "http://127.0.0.1:1"      # nothing listens: mesher_get returns an error
        c.CONFIG["rnode_device"] = os.path.join(self.tmp, "rnode0")
        self._port_open = c.port_open
        c.port_open = lambda port, host="127.0.0.1": int(port) in (80, 4242)   # the test box listens on nothing we care about

    def tearDown(self):
        c.run = self._run
        c.port_open = self._port_open


class Parsers(Base):
    def test_wifi_scan_merges_duplicates_and_escaped_colons(self):
        d = c.wifi_scan(rescan=False)
        names = [n["ssid"] for n in d["networks"]]
        self.assertEqual(names[0], "HomeWiFi_5G")                # in use first
        self.assertEqual(names.count("ExampleWiFi-5"), 1)           # two BSSIDs, one row, strongest kept
        g = next(n for n in d["networks"] if n["ssid"] == "ExampleWiFi-5")
        self.assertEqual(g["signal"], 80)
        self.assertNotIn("", names)                               # hidden SSIDs skipped
        plug = next(n for n in d["networks"] if n["ssid"].startswith("eufy"))
        self.assertEqual(plug["security"], "open")
        self.assertTrue(next(n for n in d["networks"] if n["ssid"] == "HomeWiFi_5G")["saved"])

    def test_wifi_connect_validation_and_wrong_password(self):
        self.assertFalse(c.wifi_connect("", "x")["ok"])
        self.assertIn("8 to 63", c.wifi_connect("Net", "short")["error"])
        self.assertFalse(c.wifi_connect("bad\nname", "password1")["ok"])
        r = c.wifi_connect("BadPass", "wrongpassword")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "wrong password")
        self.assertIn(["nmcli", "con", "delete", "BadPass"], CALLS)   # failed profile cleaned up
        ok = c.wifi_connect("ExampleWiFi-5", "correct horse")
        self.assertTrue(ok["ok"])
        add = next(x for x in CALLS if x[:3] == ["nmcli", "con", "add"])
        self.assertIn("wpa-psk", add)
        self.assertNotIn("sh", add[0])                              # argv, never a shell

    def test_bluetooth_info_and_scan(self):
        info = c.bt_info()
        self.assertTrue(info["powered"])
        self.assertEqual(info["paired"][0]["icon"], "keyboard")
        self.assertTrue(info["paired"][0]["connected"])
        found = c.bt_scan()["devices"]
        macs = [d["mac"] for d in found]
        self.assertIn("11:22:33:44:55:66", macs)
        self.assertNotIn("6F:94:A7:12:47:14", macs)                 # anonymous LE address dropped
        self.assertFalse(c.bt_simple("connect", "not-a-mac")["ok"])
        self.assertFalse(c.bt_simple("explode", "AA:BB:CC:DD:EE:01")["ok"])

    def test_gps_and_node_json(self):
        g = c.gps_info()
        self.assertEqual(g["mode"], 3)
        self.assertEqual(g["sats_used"], 9)
        self.assertEqual(g["time_sources"][1]["state"], "*")
        doc = c.position_once()
        self.assertTrue(doc["fix"])
        self.assertAlmostEqual(doc["lat"], 10.2993)
        with open(c.CONFIG["node_json"]) as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["name"], "basestation")
        # fix drops: last position kept, marked stale
        real = c.run
        c.run = lambda cmd, timeout=20, stdin=None: (0, '{"class":"TPV","mode":1}\n{"class":"SKY","nSat":2}\n', "") if cmd[0] == "gpspipe" else real(cmd, timeout, stdin)
        doc2 = c.position_once()
        self.assertFalse(doc2["fix"])
        self.assertTrue(doc2["stale"])
        self.assertAlmostEqual(doc2["lat"], 10.2993)

    def test_job_input_roundtrip(self):
        # a job that waits for a PIN, fed through the job store the way the API does
        seen = []
        def fn(emit, jid):
            emit("NEED_PIN")
            pin = c.job_wait_input(jid, "pin", timeout=5)
            emit(f"got {pin}")
            return {"pin": pin}
        fn.wants_job_id = True
        jid = c.job_start(fn)
        for _ in range(50):
            j = c.job_get(jid)
            if j["waiting"]:
                break
            import time as _t; _t.sleep(0.05)
        with c.JOBS_LOCK:
            c.JOBS[jid]["input"] = "123456"
        for _ in range(50):
            j = c.job_get(jid)
            if j["done"]:
                break
            import time as _t; _t.sleep(0.05)
        self.assertTrue(j["ok"])
        self.assertEqual(j["result"], {"pin": "123456"})
        self.assertIn("got 123456", j["lines"])

    def test_services_and_whitelist(self):
        s = c.services_info()
        self.assertEqual([x["name"] for x in s["containers"]], ["kiwix", "kavita", "caddy"])   # "other" filtered
        self.assertEqual((s["units"][0]["active"], s["units"][0]["sub"], s["units"][0]["description"]), ("active", "running", "rnsd description"))
        self.assertFalse(c.service_action("unit", "sshd", "stop")["ok"])            # not in the list
        self.assertFalse(c.service_action("unit", "rnsd", "kill")["ok"])
        self.assertTrue(c.service_action("container", "kiwix", "restart")["ok"])
        self.assertIn(["docker", "restart", "kiwix"], CALLS)
        self.assertFalse(c.unit_log("sshd")["ok"])
        self.assertEqual(c.unit_log("rnsd")["lines"], ["line1", "line2"])

    def test_storage_and_overview(self):
        st = c.storage_info()
        self.assertTrue(st["on_sd"])
        self.assertEqual(st["usb_disks"][0]["partitions"][0]["fstype"], "ext4")
        o = c.overview()
        self.assertEqual(o["tiles"]["wifi"]["state"], "on")
        self.assertEqual(o["tiles"]["wifi"]["detail"], "HomeWiFi_5G")
        self.assertEqual(o["tiles"]["ethernet"]["detail"], "unplugged")
        self.assertEqual(o["tiles"]["gps"]["detail"], "3D fix, 9 sats")
        self.assertEqual(o["tiles"]["storage"]["state"], "warn")
        self.assertEqual(o["tiles"]["radio"]["detail"], "no RNode on USB")
        self.assertEqual(o["host"]["disk"]["used_pct"], 23)
        self.assertEqual(o["tiles"]["network"], {"state": "warn", "detail": "P E up"})   # Mesher unreachable: no A or C

    def test_messages_info_and_send_validation(self):
        mi = c.messages_info()
        self.assertIn("error", mi)
        self.assertEqual(mi["messages"], [])
        o = c.overview()
        self.assertEqual(o["tiles"]["messages"], {"state": "off", "detail": "Mesher off"})
        self.assertEqual(c.message_send("nope", "hi")[0], 400)
        self.assertEqual(c.message_send("0f1e2d3c4b5a69788796a5b4c3d2e1f0", "")[0], 400)
        self.assertEqual(c.message_send("0f1e2d3c4b5a69788796a5b4c3d2e1f0", "x" * 1001)[0], 400)
        st, out = c.message_send("lxma://0F1E2D3C4B5A69788796A5B4C3D2E1F0", "hello")   # valid, Mesher down
        self.assertEqual(st, 502)
        self.assertIn("error", out)

    def test_download_now_forces_the_job(self):
        root = os.path.join(self.tmp, "weather")
        os.makedirs(root)
        c.CONFIG["weather_root"] = root
        lines = []
        c.run = lambda cmd, timeout=20, stdin=None: (1, "", "unit not found") if cmd[:2] == ["systemctl", "start"] else fake_run(cmd, timeout, stdin)
        self.assertEqual(c.weather_run_job(lines.append, "j1"), {"ok": False})
        self.assertTrue(os.path.isfile(os.path.join(root, "force")))     # the job reads this as --now

    def test_weather_info_and_tile(self):
        root = os.path.join(self.tmp, "weather")
        c.CONFIG["weather_root"] = root
        w = c.weather_info()
        self.assertFalse(w["has_data"])
        o = c.overview()
        self.assertEqual(o["tiles"]["weather"], {"state": "off", "detail": "no download yet"})
        import time as _t
        stamp = _t.strftime("%Y%m%d-%H%M", _t.localtime(_t.time() - 3 * 3600))
        run = os.path.join(root, stamp)
        os.makedirs(os.path.join(run, "tiles", "sat", "5", "8"))
        with open(os.path.join(run, "weather.json"), "w") as fh:
            json.dump({"stamp": stamp, "products": {"forecast": True, "goes": False}, "tiles": {"layers": {"sat": {"time": 1}}}}, fh)
        with open(os.path.join(run, "digest.txt"), "w") as fh:
            fh.write("Weather 18/10 17:30: today rain 80%\n")
        with open(os.path.join(run, "report.json"), "w") as fh:
            json.dump({"days": [{"date": "2026-10-18"}]}, fh)
        with open(os.path.join(run, "tiles", "sat", "5", "8", "14.png"), "wb") as fh:
            fh.write(b"\x89PNG")
        os.symlink(stamp, os.path.join(root, "latest"))
        w = c.weather_info()
        self.assertTrue(w["has_data"])
        self.assertEqual(w["digest"], "Weather 18/10 17:30: today rain 80%")
        self.assertEqual(w["forecast"]["days"][0]["date"], "2026-10-18")
        self.assertFalse(w["goes"])
        self.assertIn(w["age_minutes"], (179, 180, 181))
        self.assertFalse(w["stale"])
        self.assertEqual(c.overview()["tiles"]["weather"], {"state": "on", "detail": "3 h old"})

    def test_network_info(self):
        d = c.network_info()
        self.assertEqual(d["link"]["device"], "wlan0")
        self.assertEqual(d["link"]["gateway"], "192.168.1.1")
        self.assertTrue(d["link"]["gateway_ok"])
        self.assertEqual(d["link"]["ssid"], "HomeWiFi_5G")
        self.assertEqual(d["link"]["ip"], "192.168.1.50")
        self.assertEqual(d["tiers"]["P"]["state"], "on")
        self.assertEqual(d["tiers"]["A"]["state"], "off")
        self.assertEqual(d["tiers"]["C"], {"label": "Contingency", "via": "LoRa 915 MHz, 250 kHz, SF9", "state": "off", "detail": "no RNode on USB"})
        self.assertEqual(d["tiers"]["E"]["state"], "on")
        self.assertEqual(d["mesh_entry"], "tcp://192.168.1.50:4242")
        self.assertEqual(d["host"], "192.168.1.50")
        self.assertIsNone(d["propagation"])
        up = {e["key"]: e["up"] for e in d["endpoints"]}
        self.assertTrue(up["console"] and up["rns"])
        self.assertFalse(up["wiki"] or up["ssh"])
        self.assertEqual(next(e["url"] for e in d["endpoints"] if e["key"] == "cockpit"), "https://192.168.1.50:9090/")
        self.assertEqual(next(e["url"] for e in d["endpoints"] if e["key"] == "ssh"), "")
        self.assertFalse(any("{host}" in e["url"] for e in d["endpoints"]))
        self.assertIn(["ping", "-c", "1", "-W", "1", "192.168.1.1"], CALLS)
        # no gateway: the uplink is reported without a ping
        c.run = lambda cmd, timeout=20, stdin=None: (0, "", "") if cmd[:3] == ["ip", "-4", "route"] else fake_run(cmd, timeout, stdin)
        CALLS.clear()
        d = c.network_info()
        self.assertEqual(d["link"]["gateway"], "")
        self.assertIsNone(d["link"]["gateway_ok"])
        self.assertEqual(d["tiers"]["P"]["state"], "warn")
        self.assertFalse(any(x[0] == "ping" for x in CALLS))

    def test_radio_settings_validation(self):
        open(c.CONFIG["rnode_device"], "w").close()
        lines = []
        with self.assertRaises(ValueError):
            c.radio_settings_job(lines.append, {"interval": 5})
        with self.assertRaises(ValueError):
            c.radio_settings_job(lines.append, {"node_id": "0xZZ"})
        real = c.run
        c.run = lambda cmd, timeout=20, stdin=None: (0, "Beacon: on\n", "") if cmd[0].endswith("python") else real(cmd, timeout, stdin)
        res = c.radio_settings_job(lines.append, {"beacon": True, "interval": 120, "node_id": "0x0002"})
        c.run = real
        self.assertTrue(res["write_ok"])
        self.assertEqual(lines[0], "stopping rnsd (frees the radio)")
        self.assertEqual(lines[-1], "starting rnsd")
        self.assertIn(["systemctl", "start", "rnsd.service"], CALLS)


class Api(Base):
    @classmethod
    def setUpClass(cls):
        cls.cfgdir = tempfile.mkdtemp()
        cls.cfg = os.path.join(cls.cfgdir, "console.json")
        c.set_password(cls.cfg, "correct horse battery")
        cls.srv = c.Server(("127.0.0.1", 0), c.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        super().setUp()
        c.CONFIG.update(c.load_config(self.cfg))
        c.CONFIG["node_json"] = os.path.join(self.tmp, "node.json")
        c.CONFIG["mesher_url"] = "http://127.0.0.1:1"

    def req(self, method, path, body=None, cookie="", header=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if header and method == "POST":
            headers["X-Console"] = "1"
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = conn.getresponse()
        data = json.loads(r.read() or b"{}")
        return r.status, data, r.getheader("Set-Cookie") or ""

    def test_weather_public_route(self):
        root = os.path.join(self.tmp, "weather")
        c.CONFIG["weather_root"] = root
        stamp = "20261018-1730"
        run = os.path.join(root, stamp)
        os.makedirs(os.path.join(run, "tiles", "sat", "5", "8"))
        with open(os.path.join(run, "weather.json"), "w") as fh:
            json.dump({"stamp": stamp, "products": {"forecast": True}}, fh)
        with open(os.path.join(run, "tiles", "sat", "5", "8", "14.png"), "wb") as fh:
            fh.write(b"\x89PNG")
        os.symlink(stamp, os.path.join(root, "latest"))
        # public, read-only, sandboxed, with real types
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/weather/latest/weather.json")                      # no cookie
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/json"))
        self.assertEqual(json.loads(r.read())["stamp"], stamp)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/weather/latest/tiles/sat/5/8/14.png")
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "image/png"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/weather/../console.json")
        self.assertEqual(conn.getresponse().status, 404)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/weather/")
        self.assertIn(b"Weather downloads", conn.getresponse().read())

    def test_password_file_keeps_only_overrides(self):
        path = os.path.join(self.tmp, "stale.json")
        stale = dict(c.DEFAULTS, units=["rnsd", "courier"], courier_env="/etc/courier/courier.env", port=c.DEFAULTS["port"])
        with open(path, "w") as fh:
            json.dump(stale, fh)                                    # what 0.6.1 and earlier wrote: every default copied in
        c.set_password(path, "a long enough secret")
        d = json.load(open(path))
        self.assertEqual(sorted(d), ["courier_env", "password_sha256", "salt", "units"])   # defaults dropped, overrides kept
        self.assertEqual(d["password_sha256"], c.hash_password(d["salt"], "a long enough secret"))
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")

    def test_change_password(self):
        c.CONFIG_FILE = self.cfg
        st, d, setc = self.req("POST", "/api/login", {"password": "correct horse battery"})
        cookie = setc.split(";")[0]
        st, d, _ = self.req("POST", "/api/password", {"current": "wrong", "new": "a brand new secret"}, cookie=cookie)
        self.assertEqual((st, d["error"]), (403, "current password is wrong"))
        st, d, _ = self.req("POST", "/api/password", {"current": "correct horse battery", "new": "short"}, cookie=cookie)
        self.assertEqual(st, 400)
        st, d, _ = self.req("POST", "/api/password", {"current": "correct horse battery", "new": "correct horse battery"}, cookie=cookie)
        self.assertEqual(st, 400)
        st, d, _ = self.req("POST", "/api/password", {"current": "correct horse battery", "new": "a brand new secret"}, header=False, cookie=cookie)
        self.assertEqual(st, 403)                                   # no X-Console header: a cross-site form cannot do this
        st, d, _ = self.req("POST", "/api/password", {"current": "correct horse battery", "new": "a brand new secret"}, cookie=cookie)
        self.assertEqual((st, d["ok"], d["signed_out"]), (200, True, True))
        st, d, _ = self.req("GET", "/api/overview", cookie=cookie)
        self.assertEqual(st, 401)                                   # every session dropped
        st, d, _ = self.req("POST", "/api/login", {"password": "correct horse battery"})
        self.assertEqual(st, 401)
        st, d, _ = self.req("POST", "/api/login", {"password": "a brand new secret"})
        self.assertEqual(st, 200)
        self.assertEqual(json.load(open(self.cfg))["password_sha256"], c.hash_password(json.load(open(self.cfg))["salt"], "a brand new secret"))
        c.set_password(self.cfg, "correct horse battery")          # back to the suite's password
        c.CONFIG.update(c.load_config(self.cfg))

    def test_auth_flow(self):
        st, d, _ = self.req("GET", "/api/overview")
        self.assertEqual(st, 401)
        st, d, _ = self.req("POST", "/api/login", {"password": "correct horse battery"}, header=False)
        self.assertEqual(st, 403)                                   # no X-Console header
        st, d, _ = self.req("POST", "/api/login", {"password": "nope"})
        self.assertEqual(st, 401)
        st, d, setc = self.req("POST", "/api/login", {"password": "correct horse battery"})
        self.assertEqual(st, 200)
        self.assertIn("HttpOnly", setc)
        cookie = setc.split(";")[0]
        st, d, _ = self.req("GET", "/api/overview", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(d["host"]["hostname"], "basestation")
        st, d, _ = self.req("GET", "/api/messages?limit=5", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(d["messages"], [])
        st, d, _ = self.req("POST", "/api/messages/send", {"to": "junk", "content": "x"}, cookie=cookie)
        self.assertEqual(st, 400)
        st, d, _ = self.req("GET", "/api/weather", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertIn("has_data", d)
        st, d, _ = self.req("GET", "/api/network", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertEqual(sorted(d["tiers"]), ["A", "C", "E", "P"])
        self.assertEqual(d["mesh_entry"], "tcp://192.168.1.50:4242")
        st, d, _ = self.req("POST", "/api/service", {"kind": "unit", "name": "sshd", "action": "stop"}, cookie=cookie)
        self.assertFalse(d["ok"])
        st, d, _ = self.req("POST", "/api/bluetooth/pair", {"mac": "junk"}, cookie=cookie)
        self.assertEqual(st, 400)
        st, d, _ = self.req("POST", "/api/storage/adopt", {"device": "/dev/mmcblk0p2; rm -rf /"}, cookie=cookie)
        self.assertEqual(st, 400)
        st, d, _ = self.req("POST", "/api/logout", {}, cookie=cookie)
        st, d, _ = self.req("GET", "/api/gps", cookie=cookie)
        self.assertEqual(st, 401)

    def test_manuals_public_and_sandboxed(self):
        root = os.path.join(self.tmp, "manuals")
        os.makedirs(root)
        with open(os.path.join(root, "exfil-plan.txt"), "w") as fh:
            fh.write("go north")
        c.CONFIG["local_root"] = self.tmp
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/")                              # no cookie: still readable
        r = conn.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIn(b"exfil-plan.txt", r.read())
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/exfil-plan.txt")
        r = conn.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.read(), b"go north")
        os.makedirs(os.path.join(root, "clients"))
        with open(os.path.join(root, "clients", "flowchart-reach-node.svg"), "w") as fh:
            fh.write("<svg xmlns='http://www.w3.org/2000/svg'/>")
        with open(os.path.join(root, "clients", "index.html"), "w") as fh:
            fh.write("<!doctype html><title>kit</title>")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/clients/flowchart-reach-node.svg")   # the client kit's flowcharts render inline
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "image/svg+xml"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/clients/index.html")
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/clients/")                          # a folder with index.html opens it
        self.assertEqual(conn.getresponse().read(), b"<!doctype html><title>kit</title>")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/clients")                           # no slash: relative links need one
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Location")), (301, "/manuals/clients/"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/../console.json")               # escape attempt
        self.assertEqual(conn.getresponse().status, 404)

    def test_manuals_tiles(self):
        root = os.path.join(self.tmp, "manuals")
        os.makedirs(os.path.join(root, "clients")); os.makedirs(os.path.join(root, "medical"))
        for name, data in (("exfil-plan.txt", "go north"), ("Emergency_SOP.pdf", "%PDF"), ("field-guide.epub", "x"),
                           ("map.jpg", "x"), ("README.txt", "how to add"), ('<b>"evil".pdf', "x")):
            with open(os.path.join(root, name), "w") as fh:
                fh.write(data)
        with open(os.path.join(root, "clients", "index.html"), "w") as fh:
            fh.write("<!doctype html><title>Client kit · BaseStation client kit</title>")
        with open(os.path.join(root, "medical", "blood-types.txt"), "w") as fh:
            fh.write("O+")
        c.CONFIG["local_root"] = self.tmp
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/")
        page = conn.getresponse().read().decode()
        self.assertIn('href="clients/"', page)
        self.assertIn("<b>Client kit</b>", page)                         # the guide's own title
        self.assertIn("<b>Exfil plan</b>", page)                         # file name tidied
        self.assertIn("<b>Emergency SOP</b><span>PDF · 4 B</span>", page)
        self.assertIn("<span>Book · 1 B</span>", page)
        self.assertIn("<span>Image · 1 B</span>", page)
        self.assertIn("&lt;b&gt;&quot;evil&quot;", page)                  # names are escaped
        self.assertNotIn('<b>"evil"', page)
        self.assertNotIn("<b>README</b>", page)                          # the how-to is a footer link, not a tile
        self.assertIn('href="/manuals/README.txt"', page)
        self.assertLess(page.index("Client kit"), page.index("Medical"))  # guides, then folders, then files
        self.assertLess(page.index("Medical"), page.index("Emergency SOP"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/manuals/medical/")                         # a plain folder is tiles too
        sub = conn.getresponse().read().decode()
        self.assertIn("<b>Blood types</b>", sub)
        self.assertIn('<a href="/manuals/medical/">medical</a>', sub)    # breadcrumb

    def test_qr_route(self):
        st, d, setc = self.req("POST", "/api/login", {"password": "correct horse battery"})
        cookie = setc.split(";")[0]
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=lxma://0f1e2d3c4b5a69788796a5b4c3d2e1f0", headers={"Cookie": cookie})
        r = conn.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/svg+xml")
        self.assertIn(b"<svg", r.read())
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=0f1e2d3c4b5a69788796a5b4c3d2e1f0", headers={"Cookie": cookie})   # bare hash (Ratspeak)
        self.assertEqual(conn.getresponse().status, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=http://192.168.1.50/maps/", headers={"Cookie": cookie})  # own IP
        self.assertEqual(conn.getresponse().status, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=smb://basestation.local/Media", headers={"Cookie": cookie})      # own name
        self.assertEqual(conn.getresponse().status, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=tcp://192.168.1.50:4242", headers={"Cookie": cookie})     # mesh entry, own IP
        self.assertEqual(conn.getresponse().status, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=tcp://10.9.9.9:4242", headers={"Cookie": cookie})           # someone else's node
        self.assertEqual(conn.getresponse().status, 400)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=http://evil.example/x", headers={"Cookie": cookie})          # not this node
        self.assertEqual(conn.getresponse().status, 400)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=http://evil", headers={"Cookie": cookie})
        self.assertEqual(conn.getresponse().status, 400)
        card = c.ratspeak_card("BaseStation Pi")
        self.assertTrue(card.startswith("RSCP1:QmFzZVN0YXRpb24gUGk:0f1e2d3c"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=" + urllib.parse.quote(card, safe=""), headers={"Cookie": cookie})
        self.assertEqual(conn.getresponse().status, 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/qr.svg?text=lxma://0f1e2d3c4b5a69788796a5b4c3d2e1f0")   # no login
        self.assertEqual(conn.getresponse().status, 401)

    def test_static_is_sandboxed(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/../console.py")
        self.assertEqual(conn.getresponse().status, 404)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/")
        r = conn.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIn(b"Command Center", r.read())


if __name__ == "__main__":
    unittest.main()


SNAP = {
    "node": {"address": "0f1e2d3c4b5a69788796a5b4c3d2e1f0", "display_name": "BaseStation Pi"},
    "window": 86400, "bucket": 1800,
    "totals": {"nodes": 3, "lora_nodes": 2, "direct": 2, "relayed": 1, "announces": 9, "messages": 4, "beacons": 3},
    "nodes": [
        {"hash": "aa" * 16, "name": "BaseStation1", "kind": "peer", "hops": 1, "via": None, "lora": True, "last_heard": 1_000_000.0,
         "announces": 5, "msgs_in": 2, "msgs_out": 1, "beacons": 0, "rssi": -97.0, "snr": 6.5,
         "position": {"lat": 10.31, "lon": -120.65, "source": "telemetry", "received": 999_990.0}},
        {"hash": "beacon:4a7b", "name": "4A7B", "kind": "beacon", "hops": 1, "via": None, "lora": True, "last_heard": 999_000.0,
         "announces": 0, "msgs_in": 0, "msgs_out": 0, "beacons": 3, "rssi": -88.0, "snr": 9.0,
         "position": {"lat": 10.29, "lon": -120.66, "source": "basestation", "received": 999_000.0}},
        {"hash": "bb" * 16, "name": "Far", "kind": "peer", "hops": 3, "via": "cc" * 16, "lora": False, "last_heard": 900_000.0,
         "announces": 4, "msgs_in": 0, "msgs_out": 1, "beacons": 0, "rssi": None, "snr": None, "position": None},
        {"hash": "cc" * 16, "name": None, "kind": "relay", "hops": 2, "via": None, "lora": False, "position": None},
    ],
    "links": [], "series": [], "interfaces": [], "events": [],
}


class Traffic(Base):
    def setUp(self):
        super().setUp()
        self.asked = []
        self._cg = c.mesher_get

        def fake(path):
            self.asked.append(path)
            if path.startswith("/api/v1/traffic"):
                return json.loads(json.dumps(SNAP))
            return {"error": "not faked"}
        c.mesher_get = fake

    def tearDown(self):
        c.mesher_get = self._cg
        super().tearDown()

    def test_traffic_info_snaps_window_and_adds_own_position(self):
        c.position_once()
        d = c.traffic_info(window=20000)
        self.assertEqual(self.asked[-1], "/api/v1/traffic?window=21600&bucket=180")
        self.assertEqual(d["window"], 86400)          # what Mesher answered
        self.assertAlmostEqual(d["self_position"]["lat"], 10.2993)
        c.traffic_info(window=999999999)
        self.assertIn("window=604800", self.asked[-1])

    def test_traffic_tile_in_overview(self):
        t = c.overview()["tiles"]["traffic"]
        self.assertEqual(t["state"], "on")
        self.assertEqual(t["detail"], "2 on LoRa, 3 heard (1 h)")


class Peers(Base):
    def setUp(self):
        super().setUp()
        self._cg = c.mesher_get
        self.now = 1792600000.0
        n = self.now
        self.answers = {
            "/api/v1/positions": [
                {"peer": "aa" * 16, "name": "Mojon Brown", "received": n - 120, "lat": 10.30, "lon": -120.84, "alt_m": 12.0,
                 "speed_kmh": 0.0, "battery_percent": 81.0, "source": "telemetry"},
                {"peer": "bb" * 16, "name": None, "received": n - 30, "lat": None, "lon": None}],
            "/api/v1/beacons": [
                {"node_id": "0002", "received": n - 60, "lat": 10.3418, "lon": -120.7886, "fix": "3d", "sats": 9,
                 "battery_percent": 77, "rssi": -41, "alt_m": 30.0, "speed_kmh": 1.2},
                {"node_id": "00ff", "received": n - 600, "lat": 10.2, "lon": -120.6, "fix": "2d", "sats": 4},
                {"node_id": "0001", "received": n - 8 * 86400, "lat": 10.5, "lon": -120.0, "fix": "3d", "sats": 7}],
            "/api/v1/messages?direction=in&limit=1000": [
                {"peer": "aa" * 16, "created": n - 300, "hops": 1, "rssi": -90, "position": None},
                {"peer": "aa" * 16, "created": n - 900, "hops": 1},
                {"peer": "cc" * 16, "created": n - 45, "hops": 1, "rssi": -104, "snr": 3.5, "position": None},
                {"peer": "dd" * 16, "created": n - 600, "hops": 2,
                 "position": {"lat": 10.4, "lon": -120.7, "utc": n - 650, "source": "message"}},
                {"peer": "ee" * 16, "created": n - 9 * 86400}],
            "/api/v1/status": {"display_name": "BaseStation", "lxmf_address": "0f1e2d3c4b5a69788796a5b4c3d2e1f0", "version": "0.6.2",
                               "rns_version": "1.5.7", "uptime_seconds": 14640, "counts": {"peers": 12}, "propagation_host": {"enabled": True}},
            "/api/v1/interfaces": [{"name": "BaseStation RNode", "type": "RNodeInterface", "status": "up"},
                                   {"name": "LAN", "type": "AutoInterface", "status": "up"},
                                   {"name": "TCP Server", "type": "TCPServerInterface", "status": "down"}],
            "/api/v1/peers?limit=1000": [
                {"hash": "aa" * 16, "name": "Mojon Brown", "last_seen": n - 60},
                {"hash": "cc" * 16, "name": "Ratspeak Ana", "last_seen": n - 3000},
                {"hash": "dd" * 16, "display_name": "Trail phone", "last_seen": n - 7000}]}
        c.mesher_get = lambda path: json.loads(json.dumps(self.answers.get(path, {"error": "not faked"})))
        c.CONFIG["peers_json"] = os.path.join(self.tmp, "viewer", "peers.json")

    def tearDown(self):
        c.mesher_get = self._cg
        super().tearDown()

    def test_peers_doc_merges_phones_and_boards(self):
        d = c.peers_doc(now=self.now)
        self.assertTrue(d["ok"])
        self.assertEqual([(p["name"], p["kind"]) for p in d["peers"]],
                         [("Node002", "board"), ("Mojon Brown", "phone"), ("Node 00ff", "board"), ("Trail phone", "phone")])
        board = d["peers"][0]
        self.assertEqual((board["id"], board["fix"], board["sats"], board["battery"], board["source"]), ("beacon:0002", "3d", 9, 77, "beacon"))
        phone = d["peers"][1]
        self.assertEqual((phone["lat"], phone["lon"], phone["battery"], phone["at"]), (10.30, -120.84, 81.0, self.now - 120))
        # the 8-day-old Node001 beacon and the peer without coordinates are left out

    def test_last_message_and_last_seen(self):
        d = c.peers_doc(now=self.now)
        mojon = next(p for p in d["peers"] if p["name"] == "Mojon Brown")
        self.assertEqual((mojon["last_msg"], mojon["last_seen"]), (self.now - 300, self.now - 60))  # newest message; announce is newer
        trail = next(p for p in d["peers"] if p["name"] == "Trail phone")
        self.assertEqual((trail["lat"], trail["source"], trail["at"]), (10.4, "message", self.now - 650))  # placed by its message
        self.assertEqual([u["name"] for u in d["unplaced"]], ["Ratspeak Ana"])  # no position anywhere; 9-day-old sender dropped
        ana = d["unplaced"][0]
        self.assertEqual((ana["last_msg"], ana["last_seen"], ana["hops"], ana["rssi"]), (self.now - 45, self.now - 45, 1, -104))
        board = next(p for p in d["peers"] if p["kind"] == "board")
        self.assertIsNone(board.get("last_msg"))

    def test_node_card(self):
        n = c.peers_doc(now=self.now)["node"]
        self.assertEqual((n["ok"], n["name"], n["lxmf_address"][:8], n["mesher"], n["peers"]), (True, "BaseStation", "0f1e2d3c", "0.6.2", 12))
        self.assertEqual((n["interfaces_up"], n["interfaces"], n["radios"], n["propagation"]), (2, 3, ["BaseStation RNode"], True))
        c.mesher_get = lambda path: {"error": "down"}
        self.assertEqual(c.peers_doc(now=self.now)["node"], {"ok": False})

    def test_last_fix_seeded_from_weather_state(self):
        c.LAST_FIX.clear()
        root = os.path.join(self.tmp, "weather"); os.makedirs(root)
        c.CONFIG["weather_root"] = root
        with open(os.path.join(root, "state.json"), "w") as fh:
            json.dump({"last_fix": {"lat": 10.34175, "lon": -120.78856, "at": 1792547397.0}}, fh)
        real = c.run
        c.run = lambda cmd, timeout=20, stdin=None: (0, '{"class":"TPV","mode":1}\n', "") if cmd[0] == "gpspipe" else real(cmd, timeout, stdin)
        try:
            doc = c.position_once()
        finally:
            c.run = real
        self.assertEqual((doc["lat"], doc["lon"], doc["stale"], doc["fixed_at"], doc["fix"]), (10.34175, -120.78856, True, 1792547397, False))
        c.LAST_FIX.clear()

    def test_peers_file_and_mesher_down(self):
        doc = c.peers_once()
        with open(c.CONFIG["peers_json"]) as fh:
            self.assertEqual(json.load(fh)["peers"], doc["peers"])
        self.assertEqual(oct(os.stat(c.CONFIG["peers_json"]).st_mode & 0o777), "0o644")
        c.mesher_get = lambda path: {"error": "connection refused"}
        d = c.peers_doc(now=self.now)
        self.assertEqual((d["ok"], d["errors"], d["peers"], d["unplaced"]), (False, ["positions", "messages", "beacons"], [], []))


class TrafficRoute(Api):
    def test_traffic_route_needs_login(self):
        st, d, _ = self.req("GET", "/api/traffic")
        self.assertEqual(st, 401)
        st, d, setc = self.req("POST", "/api/login", {"password": "correct horse battery"})
        st, d, _ = self.req("GET", "/api/traffic?window=3600", cookie=setc.split(";")[0])
        self.assertEqual(st, 200)
        self.assertIn("error", d)                    # nothing listens on the test Mesher URL
        self.assertEqual(d["window"], 3600)


class Tracks(Base):
    def setUp(self):
        super().setUp()
        c.CONFIG["tracks_root"] = os.path.join(self.tmp, "media", "Tracks")

    def test_record_stop_and_kml(self):
        st, d = c.track_start("Beach run")
        self.assertEqual((st, d["name"]), (200, "Beach run"))
        self.assertEqual(c.track_start("again")[0], 409)                     # one recording at a time
        t = 1792600000
        self.assertTrue(c.track_point(t, 10.29930, -120.83960, 12.0, 0.0))
        self.assertFalse(c.track_point(t + 10, 10.29932, -120.83961))         # 2 m away, 10 s later: noise
        self.assertTrue(c.track_point(t + 20, 10.30030, -120.83960, 14.0))    # 111 m north
        self.assertTrue(c.track_point(t + 400, 10.30031, -120.83960))         # standing still, but 5 min passed
        s = c.track_status(coords=True)
        self.assertEqual((s["active"], s["points"], len(s["coords"])), (True, 3, 3))
        self.assertAlmostEqual(s["km"], 0.11, places=2)
        self.assertEqual(s["coords"][0], [-120.8396, 10.2993])                  # [lon, lat] for the map
        st, d = c.track_stop()
        info = d["saved"]
        self.assertEqual((st, info["points"], info["name"]), (200, 3, "Beach run"))
        self.assertRegex(info["file"], r"^[0-9]{8}-[0-9]{4}_beach-run\.kml$")
        with open(os.path.join(c.CONFIG["tracks_root"], info["file"])) as fh:
            kml = fh.read()
        self.assertIn("<name>Beach run</name>", kml)
        self.assertIn("<coordinates>-120.8396000,10.2993000,12.0 -120.8396000,10.3003000,14.0 -120.8396000,10.3003100,0.0</coordinates>", kml)
        self.assertIn("<begin>", kml)
        self.assertFalse(c.track_status()["active"])
        self.assertEqual([i["file"] for i in c.track_list()], [info["file"]])
        self.assertFalse(c.track_point(t + 900, 10.31, -120.83))               # nothing recording now
        self.assertEqual(c.track_stop()[0], 409)

    def test_name_rules_short_track_and_delete(self):
        self.assertEqual(c.track_start("<script>")[0], 400)
        self.assertEqual(c.track_start("x" * 61)[0], 400)
        st, d = c.track_start("")
        self.assertTrue(d["name"].startswith("Track "))                        # default name
        st, d = c.track_stop()
        self.assertIsNone(d["saved"])                                          # no points: discarded, not saved
        c.track_start("Loop")
        c.track_point(1, 10.0, -120.0); c.track_point(2, 10.01, -120.0)
        f = c.track_stop()[1]["saved"]["file"]
        self.assertEqual(c.track_delete("../console.json")[0], 400)
        self.assertEqual(c.track_delete(f)[0], 200)
        self.assertEqual(c.track_list(), [])
        self.assertEqual(c.track_delete(f)[0], 404)

    def test_recording_survives_restart_and_half_written_line(self):
        c.track_start("Long day")
        c.track_point(1, 10.0, -120.0); c.track_point(2, 10.01, -120.0)
        with open(c._track_active_path(), "a") as fh:
            fh.write('[3, 10.02')                                              # power cut mid-write
        s = c.track_status()
        self.assertEqual((s["active"], s["name"], s["points"]), (True, "Long day", 2))

    def test_position_once_feeds_the_track(self):
        c.track_start("From GPS")
        c.position_once()                                                      # fake gpspipe: a 3D fix
        self.assertEqual(c.track_status()["points"], 1)


class Route(Base):
    def test_ge0_matches_organic_maps(self):
        self.assertEqual(c.ge0_code(0, 0, 19), "8wAAAAAAAA")                   # Organic Maps' own test vector
        self.assertEqual(c.ge0_code(0, 0, 2)[0], "A")
        self.assertTrue(c.ge0_code(47.3859, 8.5766, 14).startswith("o4B4pYZ"))  # their Zoo Zürich link o4B4pYZsRs

    def test_links_and_info(self):
        links = c.route_links(10.2993, -120.8396, "Base Station")
        self.assertEqual(links["google"], "https://www.google.com/maps/dir/?api=1&destination=10.299300,-120.839600&travelmode=driving")
        self.assertEqual(links["apple"], "https://maps.apple.com/?daddr=10.299300,-120.839600&dirflg=d")
        self.assertTrue(links["organic"].startswith("https://omaps.app/") and links["organic"].endswith("/Base_Station"))
        self.assertEqual(links["osmand"], "https://osmand.net/go?lat=10.299300&lon=-120.839600&z=16")
        self.assertEqual(links["geo"], "geo:10.299300,-120.839600?q=10.299300,-120.839600(Base%20Station)")
        self.assertEqual(c.route_info(), {"ok": False, "error": "the node has no GPS position yet"})
        c.position_once()
        info = c.route_info()
        self.assertTrue(info["ok"] and not info["stale"])
        self.assertEqual(set(info["links"]), set(c.ROUTE_APPS))


class TrackRoute(Api):
    def setUp(self):
        super().setUp()
        c.CONFIG["tracks_root"] = os.path.join(self.tmp, "Tracks")

    def test_track_api_needs_login_and_header(self):
        self.assertEqual(self.req("GET", "/api/track")[0], 401)
        self.assertEqual(self.req("POST", "/api/track/start", {"name": "x"})[0], 401)
        st, d, setc = self.req("POST", "/api/login", {"password": "correct horse battery"})
        cookie = setc.split(";")[0]
        self.assertEqual(self.req("POST", "/api/track/start", {"name": "x"}, cookie=cookie, header=False)[0], 403)
        st, d, _ = self.req("POST", "/api/track/start", {"name": "Ridge"}, cookie=cookie)
        self.assertEqual((st, d["ok"]), (200, True))
        c.track_point(1792600000, 10.0, -120.0); c.track_point(1792600100, 10.01, -120.0)
        st, d, _ = self.req("GET", "/api/track?coords=1", cookie=cookie)
        self.assertEqual((d["active"], d["points"], len(d["coords"])), (True, 2, 2))
        st, d, _ = self.req("POST", "/api/track/stop", {}, cookie=cookie)
        f = d["saved"]["file"]
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/track/file?name=" + f, headers={"Cookie": cookie})
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/vnd.google-earth.kml+xml"))
        self.assertIn(f'filename="{f}"', r.getheader("Content-Disposition"))
        self.assertIn(b"<kml", r.read())
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/track/file?name=../../etc/passwd", headers={"Cookie": cookie})
        self.assertEqual(conn.getresponse().status, 404)
        st, d, _ = self.req("POST", "/api/track/delete", {"file": f}, cookie=cookie)
        self.assertEqual((st, d["ok"]), (200, True))

    def test_route_is_public(self):
        st, d, _ = self.req("GET", "/api/route")
        self.assertEqual((st, d["ok"]), (200, False))                        # no position yet, but no login needed
        c.position_once()
        st, d, _ = self.req("GET", "/api/route")
        self.assertTrue(d["ok"])
        self.assertIn("destination=10.299300,-120.839600", d["links"]["google"])
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/route/qr.svg?app=organic")
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "image/svg+xml"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/route/qr.svg?app=evil")
        self.assertEqual(conn.getresponse().status, 400)


class Pins(Api):
    def setUp(self):
        super().setUp()
        c.CONFIG["pins_file"] = os.path.join(self.tmp, "state", "pins.json")

    def test_pin_crud_palette_and_qr(self):
        self.assertEqual(self.req("GET", "/api/pins")[0], 401)
        self.assertEqual(self.req("POST", "/api/pins/save", {"pin": {}})[0], 401)
        cookie = self.req("POST", "/api/login", {"password": "correct horse battery"})[2].split(";")[0]
        st, d, _ = self.req("GET", "/api/pins", cookie=cookie)
        self.assertEqual((st, d["pins"], d["emoji"]), (200, [], c.PIN_EMOJI))
        for bad in ({"name": "x", "lat": 91, "lon": 0}, {"name": "", "lat": 1, "lon": 1}, {"name": "x", "lat": "nan", "lon": 1}, {"name": "x"}):
            self.assertEqual(self.req("POST", "/api/pins/save", {"pin": bad}, cookie=cookie)[0], 400, bad)
        st, d, _ = self.req("POST", "/api/pins/save", {"pin": {"name": "Well <b>", "emoji": "💧", "lat": 10.3, "lon": -120.84, "notes": "pump"}}, cookie=cookie)
        self.assertEqual(st, 200)
        pid = d["pin"]["id"]
        st, d, _ = self.req("POST", "/api/pins/save", {"pin": {"id": pid, "name": "Well", "emoji": "💧", "lat": 10.3, "lon": -120.84, "notes": "pump dry"}}, cookie=cookie)
        self.assertEqual(d["pin"]["notes"], "pump dry")
        self.assertEqual(self.req("POST", "/api/pins/save", {"pin": {"id": "deadbeef", "name": "x", "lat": 1, "lon": 1}}, cookie=cookie)[0], 404)
        st, d, _ = self.req("GET", "/api/pins", cookie=cookie)
        self.assertEqual(len(d["pins"]), 1)
        self.assertIn("destination=10.300000,-120.840000", d["pins"][0]["links"]["google"])
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", f"/api/pins/qr.svg?id={pid}&app=osmand", headers={"Cookie": cookie})
        r = conn.getresponse()
        self.assertEqual(r.status, 200 if c.make_qr("x") else 400)
        r.read()
        st, d, _ = self.req("POST", "/api/pins/palette", {"emoji": ["🏠", "🏠", "🐄"]}, cookie=cookie)
        self.assertEqual(d["emoji"], ["🏠", "🐄"])
        self.assertEqual(self.req("POST", "/api/pins/palette", {"emoji": []}, cookie=cookie)[0], 400)
        self.assertEqual(self.req("GET", "/api/pins", cookie=cookie)[1]["pins"][0]["name"], "Well")   # palette write keeps pins
        self.assertEqual(self.req("POST", "/api/pins/delete", {"id": pid}, cookie=cookie)[0], 200)
        self.assertEqual(self.req("POST", "/api/pins/delete", {"id": pid}, cookie=cookie)[0], 404)
        with open(c.CONFIG["pins_file"]) as fh:
            self.assertEqual(json.load(fh)["pins"], [])


class SafetyAndUplink(Base):
    """Console 0.10: roll call tile, settings validation, uplink page data (Mesher faked)."""
    def setUp(self):
        super().setUp()
        self._cg, self._cp, self._run = c.mesher_get, c.mesher_post, c.run
        self.roster = [{"peer": "aa" * 16, "name": "Ana", "state": "sos", "note": "leg", "at": 1.0, "lat": 10.0, "lon": -120.0},
                       {"peer": "bb" * 16, "name": "Bo", "state": "ok", "note": "", "at": 2.0, "lat": None, "lon": None}]
        answers = {"/api/v1/ext/safety/status": {"roster": self.roster, "rollcall": None, "zones": [], "notices": [], "settings": {}},
                   "/api/v1/peers?limit=200": [{"hash": "aa" * 16, "display_name": "Ana"}, {"hash": "cc" * 16, "alias": "Cy"}],
                   "/api/v1/extensions": [{"name": "safety", "loaded": True}, {"name": "tak", "loaded": True}, {"name": "pages", "loaded": False}],
                   "/api/v1/ext/tak/contacts": {"contacts": [], "tcp_clients": 0, "sent": 5, "multicast": True, "group": "239.2.3.1:6969", "tcp_port": 8087}}
        c.mesher_get = lambda path: json.loads(json.dumps(answers.get(path, {"error": "not faked"})))
        self.posted = []
        c.mesher_post = lambda path, body, method="POST": (self.posted.append((method, path, body)) or (200, {"saved": True}))
        c.run = lambda cmd, timeout=20, stdin=None: (1, "", "no docker") if cmd[0] == "docker" else self._run(cmd, timeout, stdin)
        c.CONFIG["uplink_state"] = os.path.join(self.tmp, "uplink.json")

    def tearDown(self):
        c.mesher_get, c.mesher_post, c.run = self._cg, self._cp, self._run
        super().tearDown()

    def test_tile_reports_sos_first(self):
        self.assertEqual(c.safety_tile(), {"state": "bad", "detail": "1 sos, 1 ok"})
        self.roster[0]["state"] = "waiting"
        self.assertEqual(c.safety_tile(), {"state": "warn", "detail": "1 waiting, 1 ok"})
        c.mesher_get = lambda path: {"error": "connection refused"}
        self.assertEqual(c.safety_tile(), {"state": "off", "detail": "roll call off"})

    def test_safety_info_adds_peer_names(self):
        d = c.safety_info()
        self.assertEqual(d["peers"], [{"hash": "aa" * 16, "name": "Ana"}, {"hash": "cc" * 16, "name": "Cy"}])

    def test_settings_are_cleaned_before_mesher_sees_them(self):
        st, out = c.safety_settings({"notify_peers": ["AA" * 16, "not-a-hash"], "sms_contacts": [" Owner ", "", 5],
                                     "sms_kinds": ["sos", "rm -rf"], "zones": [], "roster_group": "evil"})
        self.assertEqual((st, out["ok"]), (200, True))
        method, path, body = self.posted[-1]
        self.assertEqual((method, path), ("PUT", "/api/v1/ext/safety/settings"))
        self.assertEqual(body, {"notify_peers": ["aa" * 16], "sms_contacts": ["Owner"], "sms_kinds": ["sos"], "zones": []})
        self.assertEqual(c.safety_settings("nope")[0], 400)

    def test_uplink_info(self):
        with open(c.CONFIG["uplink_state"], "w") as fh:
            json.dump({"uplink": {"up": True, "checked": 5}, "tasks": {}}, fh)
        d = c.uplink_info()
        self.assertTrue(d["uplink"]["uplink"]["up"])
        self.assertEqual(d["tak"]["tcp_port"], 8087)
        self.assertEqual(d["pages"], {"error": "pages not loaded"})
        self.assertEqual(d["bridge"]["container"], "absent")
        self.assertEqual(d["extensions"], ["safety", "tak"])
