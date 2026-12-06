"""basestation_uplink.py against a local fake internet (gate, PyPI, Kiwix catalog, Protomaps builds,
Mesher notice API) with apt-get, meshpi-maps and the restarts stubbed. Stdlib only:
    python3 -m unittest discover -s pi/uplink/tests
"""
import http.server
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("uplink", os.path.join(os.path.dirname(HERE), "basestation_uplink.py"))
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)

CATALOG = """<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><name>wikipedia_en_medicine</name>
<link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim" href="{base}/zim/wikipedia_en_medicine_maxi_2026-10.zim.meta4" length="11"/></entry>
<entry><name>wikipedia_en_medicine</name>
<link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim" href="{base}/zim/wikipedia_en_medicine_nopic_2026-11.zim.meta4" length="9"/></entry>
</feed>"""


class Fake(http.server.BaseHTTPRequestHandler):
    notices, up = [], True

    def log_message(self, *a):
        pass

    def _send(self, body, ctype="application/json", code=200):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self._send("" if Fake.up else "", code=200 if Fake.up else 503)

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        if self.path.startswith("/catalog"):
            return self._send(CATALOG.format(base=base) if "medicine" in self.path else "<feed xmlns='http://www.w3.org/2005/Atom'/>",
                              "application/atom+xml")
        if self.path == "/zim/wikipedia_en_medicine_maxi_2026-10.zim":
            return self._send(b"NEW-ZIM-OK!", "application/octet-stream")
        if self.path == "/builds.json":
            return self._send(json.dumps([{"key": "20261016.pmtiles"}, {"key": "20261026.pmtiles"}, {"key": "20250101.pmtiles"}]))
        if self.path.startswith("/pypi/"):
            pkg = self.path.split("/")[2]
            return self._send(json.dumps({"info": {"version": "1.5.8" if pkg == "rns" else "1.2.1"}}))
        self._send("", code=404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        Fake.notices.append((self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(n))))
        self._send("{}")


def script(path, body):
    with open(path, "w") as fh:
        fh.write("#!/bin/sh\n" + body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class Uplink(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Fake.notices.clear()
        Fake.up = True
        self.tmp = tempfile.mkdtemp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        script(os.path.join(self.bin, "apt-get"),
               'echo "$*" >> "%s/apt.log"\ncase "$*" in *-s*) echo "Inst libc6 [2.41-1] (2.41-2 Debian)"; echo "Inst openssl [3.5] (3.5.1)";; esac\n' % self.tmp)
        script(os.path.join(self.bin, "venvpy"), 'case "$*" in *rns*) echo 1.5.7;; *) echo 1.2.1;; esac\n')
        script(os.path.join(self.bin, "maps"), 'mkdir -p "$LOCAL_ROOT/maps"; echo "cut $2" > "$LOCAL_ROOT/maps/myarea.pmtiles"\n'
                                               'echo "{\\"new\\": true}" > "$LOCAL_ROOT/maps/tiles.json"; echo "$*" > "%s/maps.args"\n' % self.tmp)
        self.maps = os.path.join(self.tmp, "local", "maps")
        os.makedirs(self.maps)
        for f, body in (("myarea.pmtiles", "old"), ("myarea-terrain.pmtiles", "terrain"), ("tiles.json", json.dumps({"basemap": "myarea.pmtiles", "bbox": [1.5, 2, 3, 4], "region": "My area", "maxzoom": 12}))):
            with open(os.path.join(self.maps, f), "w") as fh:
                fh.write(body)
        self.kiwix = os.path.join(self.tmp, "kiwix")
        os.makedirs(self.kiwix)
        with open(os.path.join(self.kiwix, "wikipedia_en_medicine_maxi_2026-01.zim"), "w") as fh:
            fh.write("old")
        with open(os.path.join(self.kiwix, "custom-notes.zim"), "w") as fh:
            fh.write("not dated")
        env = os.path.join(self.tmp, "mesher.env")
        with open(env, "w") as fh:
            fh.write("MESHER_API_KEY=k123\n")
        self.cfg = os.path.join(self.tmp, "uplink.json")
        with open(self.cfg, "w") as fh:
            json.dump({"root": os.path.join(self.tmp, "state"), "gate_urls": [self.base + "/gate"],
                       "kiwix_dir": self.kiwix, "kiwix_catalog": self.base + "/catalog", "maps_dir": self.maps,
                       "maps_builds": self.base + "/builds.json", "maps_cmd": [os.path.join(self.bin, "maps")],
                       "restart_tiles": ["true"], "restart_kiwix": ["true"], "venv_python": os.path.join(self.bin, "venvpy"),
                       "pypi": self.base + "/pypi", "mesher_api": self.base + "/api/v1", "mesher_env": env, "timeout": 5}, fh)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = self.bin + ":" + self.old_path

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        shutil.rmtree(self.tmp)

    def state(self):
        with open(os.path.join(self.tmp, "state", "state.json")) as fh:
            return json.load(fh)

    def test_no_uplink_fetches_nothing(self):
        Fake.up = False
        U.main(["--config", self.cfg])
        st = self.state()
        self.assertFalse(st["uplink"]["up"])
        self.assertEqual(st["tasks"], {})
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "apt.log")))

    def test_full_pass(self):
        U.main(["--config", self.cfg])
        st = self.state()
        self.assertTrue(st["uplink"]["up"])
        sysres = st["tasks"]["system"]["result"]
        self.assertEqual(sysres["os_packages"], ["libc6", "openssl"])
        self.assertEqual(sysres["pip"], {"rns": {"installed": "1.5.7", "latest": "1.5.8"}})
        apt = open(os.path.join(self.tmp, "apt.log")).read()
        self.assertIn("-d -y -q upgrade", apt)                       # downloaded, never installed
        self.assertNotIn("\nupgrade", "\n" + apt.replace("-d -y -q upgrade", ""))
        self.assertEqual(sorted(os.listdir(self.kiwix)), ["custom-notes.zim", "wikipedia_en_medicine_maxi_2026-10.zim"])
        self.assertEqual(open(os.path.join(self.kiwix, "wikipedia_en_medicine_maxi_2026-10.zim")).read(), "NEW-ZIM-OK!")
        self.assertEqual(st["tasks"]["kiwix"]["result"], {"checked": 1, "updated": ["wikipedia_en_medicine_maxi_2026-10.zim"]})
        self.assertEqual(open(os.path.join(self.maps, "myarea.pmtiles")).read().strip(), "cut 20261026")
        self.assertEqual(open(os.path.join(self.maps, "myarea-terrain.pmtiles")).read(), "terrain")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "local", ".maps-next")))
        self.assertEqual(st["tasks"]["maps"]["result"]["build"], "20261026")
        self.assertEqual(open(os.path.join(self.tmp, "maps.args")).read().strip(),   # same region as the last cut
                         "--build 20261026 --name myarea --bbox 1.5,2,3,4 --region My area --maxzoom 12")
        titles = [n[2]["title"] for n in Fake.notices]
        self.assertEqual(titles, ["Updates ready", "Wiki updated", "Offline map updated"])
        self.assertEqual(Fake.notices[0][0], "/api/v1/ext/safety/notice")
        self.assertEqual(Fake.notices[0][1], "Bearer k123")
        self.assertIn("2 OS package updates downloaded", Fake.notices[0][2]["text"])
        self.assertIn("rns 1.5.8 out (have 1.5.7)", Fake.notices[0][2]["text"])

    def test_cadence_and_no_repeat_notice(self):
        U.main(["--config", self.cfg])
        Fake.notices.clear()
        U.main(["--config", self.cfg])                               # nothing due a minute later
        self.assertEqual(Fake.notices, [])
        U.main(["--config", self.cfg, "--force", "system"])           # same updates: no second notice
        self.assertEqual(Fake.notices, [])
        U.main(["--config", self.cfg, "--force", "maps"])             # already on the newest build
        self.assertFalse(self.state()["tasks"]["maps"]["result"]["changed"])

    def test_failed_map_cut_keeps_the_live_map(self):
        script(os.path.join(self.bin, "maps"), "echo boom >&2; exit 1\n")
        U.main(["--config", self.cfg, "--force", "maps"])
        st = self.state()
        self.assertIn("meshpi-maps failed: boom", st["tasks"]["maps"]["error"])
        self.assertEqual(open(os.path.join(self.maps, "myarea.pmtiles")).read(), "old")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "local", ".maps-next")))

    def test_check_mode(self):
        U.main(["--config", self.cfg, "--check"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "state.json")))


if __name__ == "__main__":
    unittest.main()
