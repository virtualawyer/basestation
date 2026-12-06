"""basestation_weather checks with every HTTP call faked. Run:
    python3 -m unittest discover -s pi/weather/tests
"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import basestation_weather as w  # noqa: E402

TZ = ZoneInfo("Etc/GMT+6")
FORECAST = {"latitude": 10.5, "longitude": -120.0, "elevation": 551.0,
            "current": {"temperature_2m": 27.1, "relative_humidity_2m": 80, "precipitation": 0.0, "wind_speed_10m": 9.4, "wind_direction_10m": 60},
            "daily": {"time": ["2026-10-18", "2026-10-19", "2026-10-20"], "temperature_2m_max": [31.2, 30.1, 29.8], "temperature_2m_min": [22.4, 22.0, 21.7],
                      "precipitation_probability_max": [80, 60, 95], "precipitation_sum": [12.3, 4.0, 30.5], "wind_speed_10m_max": [15.2, 12.0, 20.4],
                      "wind_direction_10m_dominant": [45, 90, 200], "uv_index_max": [9.1, 8.5, 6.0],
                      "sunrise": ["2026-10-18T05:31", "2026-10-19T05:31", "2026-10-20T05:31"], "sunset": ["2026-10-18T17:28", "2026-10-19T17:27", "2026-10-20T17:27"]}}
RAINVIEWER = {"host": "https://tiles.example", "radar": {"past": [{"time": 1792366800, "path": "/v2/radar/old"}, {"time": 1792371000, "path": "/v2/radar/new"}]},
              "satellite": {"infrared": [{"time": 1792370400, "path": "/v2/satellite/ir"}]}}
NHC_QUIET = "<html><pre>Tropical Weather Outlook\nTropical cyclone formation is not expected during the next 7 days.</pre></html>"
NHC_WATCH = "<html><pre>Tropical Weather Outlook\n1. A tropical wave ... Formation chance through 7 days...medium...40 percent.</pre></html>"
IMN = ("<html><script>x</script><div class='nav'>Inicio</div><h1>Pronóstico</h1><p>Válido para: Lunes 19 de octubre de 2026 Elaboró: X</p>"
       "<p>Pacífico Norte: lluvias por la tarde.</p>" + "<p>texto</p>" * 60 + "<p>Mapa del sitio | Términos</p></html>")
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
PNG = b"\x89PNG" + b"0" * 10


class Fake:
    def __init__(self, down=False, fail=()):
        self.down, self.fail, self.calls, self.posts = down, set(fail), [], []

    def fetch(self, url, timeout=20, binary=False):
        self.calls.append(url)
        if self.down:
            raise OSError("no route to host")
        for f in self.fail:
            if f in url:
                raise OSError("boom " + f)
        if "open-meteo" in url:
            return json.dumps(FORECAST if "daily=" in url else {"current": {"temperature_2m": 27}})
        if "bulletin.example" in url:
            return IMN
        if "MIATWOAT" in url:
            return NHC_QUIET
        if "MIATWOEP" in url:
            return NHC_WATCH if "watch" in self.fail else NHC_QUIET
        if "GEOCOLOR" in url:
            return JPEG
        if "rainviewer" in url:
            return json.dumps(RAINVIEWER)
        if "gibs.earthdata" in url:
            if "gibs" in self.fail:
                raise OSError("503")
            if "IMERG_Precipitation_Rate/" in url and "imerg-daily" in self.fail:
                return b"<html>no</html>"       # not an image: the layer must be dropped, not stored
            if "GeoColor" in url and "/2026-10-18T23:30:00Z/" in url:
                raise OSError("400")             # the newest GOES frame is not published yet
            return PNG
        if "tiles.example" in url:
            z = int(url.split("/256/")[1].split("/")[0])
            if z == 7 and "radar" in url and "/7/22/" in url:
                raise OSError("404")       # a column of radar tiles missing, like real life over the ocean
            return PNG
        raise AssertionError("unexpected url " + url)

    def post(self, url, body):
        self.posts.append((url, body))
        if url.endswith("/groups"):
            return 201, "{}"
        if "weather/post" in url:
            return (404, "{}") if not any(u.endswith("/groups") for u, _ in self.posts) else (202, "{}")
        return 500, ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = dict(w.DEFAULTS, root=os.path.join(self.tmp, "weather"), node_json=os.path.join(self.tmp, "node.json"),
                        tiles_json=os.path.join(self.tmp, "tiles.json"), zooms=[5, 6], tile_pause=0, mesher_key="k", max_frames=2,
                        tz="Etc/GMT+6", lat=10.47, lon=-119.97, bbox=[-122.8, 7.0, -112.0, 15.2],
                        imn_url="https://bulletin.example/regional")   # a made-up test region
        self.cfg["towns_json"] = os.path.join(self.tmp, "towns.json")
        with open(self.cfg["towns_json"], "w") as fh:   # made-up towns in that region
            json.dump({"towns": [["Rivertown", 10.632, -120.439, "city", 46000], ["Lakeview", 10.47119, -119.96766, "town", 20000],
                                 ["Hillcrest", 10.3065, -120.8035, "village", 2000], ["Beachside", 10.29841, -120.83995, "neighbourhood", 9000]]}, fh)
        w.RUN_LOG.clear()
        self.now = dt.datetime(2026, 10, 18, 17, 34, tzinfo=TZ)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def node(self, **doc):
        with open(self.cfg["node_json"], "w") as fh:
            json.dump(doc, fh)


class Helpers(Base):
    def test_tiles_for_bbox(self):
        t = w.tiles_for([-122.8, 7.0, -112.0, 15.2], [5])
        self.assertEqual(t, [(5, 5, 14), (5, 5, 15), (5, 6, 14), (5, 6, 15)])
        all_t = w.tiles_for([-122.8, 7.0, -112.0, 15.2], [5, 6, 7])
        self.assertEqual(len(all_t), len(set(all_t)))
        self.assertEqual([sum(1 for t in all_t if t[0] == z) for z in (5, 6, 7)], [4, 6, 20])   # 30 radar tiles, 10 satellite (zoom 6 cap)
        self.assertTrue(all(0 <= x < 2 ** z and 0 <= y < 2 ** z for z, x, y in all_t))

    def test_tile_xy_known_point(self):
        self.assertEqual(w.tile_xy(-119.97, 10.47, 8), (42, 120))

    def test_slots(self):
        self.assertEqual(w.slot_for(dt.datetime(2026, 10, 18, 17, 34, tzinfo=TZ), self.cfg), "2026-10-18 17:30")
        self.assertEqual(w.slot_for(dt.datetime(2026, 10, 18, 11, 29, tzinfo=TZ), self.cfg), "2026-10-18 05:30")
        self.assertEqual(w.slot_for(dt.datetime(2026, 10, 18, 4, 0, tzinfo=TZ), self.cfg), "2026-10-17 17:30")
        self.assertEqual(w.next_slot(dt.datetime(2026, 10, 18, 17, 34, tzinfo=TZ), self.cfg).strftime("%d %H:%M"), "19 05:30")
        self.assertEqual(w.next_slot(dt.datetime(2026, 10, 18, 11, 29, tzinfo=TZ), self.cfg).strftime("%d %H:%M"), "18 11:30")

    def test_strip_html_and_truncate(self):
        self.assertEqual(w.strip_html("<p>Hola<br>mundo</p><script>no()</script>&amp; ya"), "Hola\nmundo\n& ya")
        s = w.truncate_utf8("á" * 150, 200)
        self.assertLessEqual(len(s.encode()), 200)
        self.assertTrue(s.endswith("…"))

    def test_position_and_bbox_fallbacks(self):
        state, t = {}, 1792400000.0
        self.assertEqual(w.position(self.cfg, state, t), {"lat": 10.47, "lon": -119.97, "kind": "fallback", "fix_at": None})
        self.node(fix=True, updated=t - 5, lat=10.2993, lon=-120.8396, fixed_at=t - 5)
        p = w.position(self.cfg, state, t)
        self.assertEqual((p["lat"], p["lon"], p["kind"]), (10.2993, -120.8396, "gps"))
        self.assertEqual(state["last_fix"], {"lat": 10.2993, "lon": -120.8396, "at": t - 5})
        self.assertEqual(w.bbox(self.cfg), [-122.8, 7.0, -112.0, 15.2])
        with open(self.cfg["tiles_json"], "w") as fh:
            json.dump({"bbox": [-86, 8, -82, 11]}, fh)
        self.assertEqual(w.bbox(self.cfg), [-86.0, 8.0, -82.0, 11.0])

    def test_last_fix_is_remembered(self):
        t = 1792400000.0
        state = {"last_fix": {"lat": 10.63, "lon": -120.44, "at": t - 7200}}
        self.node(fix=False, updated=t, mode=1)                                          # no fix, nothing remembered by the console
        self.assertEqual(w.position(self.cfg, state, t)["kind"], "last_fix")
        self.assertEqual(w.position(self.cfg, state, t)["lat"], 10.63)
        self.node(fix=False, stale=True, updated=t, lat=10.30, lon=-120.84, fixed_at=t - 600)  # console's stale fix is newer: it wins
        p = w.position(self.cfg, state, t)
        self.assertEqual((p["kind"], p["lat"], p["fix_at"]), ("last_fix", 10.30, t - 600))
        self.assertEqual(state["last_fix"]["lat"], 10.30)
        self.node(fix=False, stale=True, updated=t, lat=9.9, lon=-119.0, fixed_at=t - 99999)   # an older one does not
        self.assertEqual(w.position(self.cfg, state, t)["lat"], 10.30)
        self.node(fix=True, updated=t - 3600, lat=9.9, lon=-119.0)                      # console stopped writing an hour ago: not current
        self.assertEqual(w.position(self.cfg, state, t)["kind"], "last_fix")
        os.remove(self.cfg["node_json"])
        self.assertEqual(w.position(self.cfg, state, t)["lat"], 10.30)                  # node.json gone: state still has it
        self.assertEqual(w.position_label(p, "near Beachside", t), "last GPS fix 10 min ago, near Beachside")
        self.assertEqual(w.position_label(dict(p, fix_at=t - 3 * 3600), None, t), "last GPS fix 3 h ago,")
        self.assertEqual(w.position_label({"kind": "gps"}, "near Rivertown", t), "GPS position near Rivertown")
        self.assertEqual(w.position_label({"kind": "fallback"}, "near Lakeview", t), "fixed position near Lakeview")

    def test_place_names(self):
        path = os.path.join(self.tmp, "towns.json")
        with open(path, "w") as fh:
            json.dump({"towns": [["Rivertown", 10.632, -120.439, "city", 46000], ["Hillcrest", 10.3065, -120.8035, "village", 2000],
                                 ["Beachside", 10.29841, -120.83995, "neighbourhood", 9000]]}, fh)
        cfg = dict(self.cfg, towns_json=path)
        self.assertEqual(w.place_name(cfg, 10.64, -120.44), "near Rivertown")              # city within 5 km
        self.assertEqual(w.place_name(cfg, 10.299, -120.840), "near Beachside")         # no town near, nearest small place within 3 km
        self.assertEqual(w.place_name(cfg, 10.306, -120.805), "near Hillcrest")
        self.assertRegex(w.place_name(cfg, 10.75, -120.30), r"^20 km NE of Rivertown$")   # far from everything: distance + direction
        self.assertIsNone(w.place_name(dict(self.cfg, towns_json=os.path.join(self.tmp, "none.json")), 10, -85))
        self.assertAlmostEqual(w.distance_km(10.632, -120.439, 10.47119, -119.96766), 54.6, delta=1)
        # the shipped list is empty on purpose (build yours with tools/build_towns.py): no place names
        real = dict(self.cfg, towns_json=w.DEFAULTS["towns_json"])
        with open(w.DEFAULTS["towns_json"], encoding="utf-8") as fh:
            self.assertIsInstance(json.load(fh)["towns"], list)
        self.assertIsNone(w.place_name(real, 10.47, -119.97))

    def test_digest_body_keeps_the_place(self):
        a = "Weather near Rivertown 18/10 17:34: today rain 80%"
        self.assertEqual(w.digest_body(a), w.digest_body("Weather near Rivertown 19/10 05:31: today rain 80%"))
        self.assertNotEqual(w.digest_body(a), w.digest_body("Weather near Beachside 18/10 17:34: today rain 80%"))
        self.assertEqual(w.digest_body("Clima 18/10 17:30: hoy"), "Clima hoy")

    def test_nhc_of_old_runs(self):
        run = os.path.join(self.tmp, "run")
        os.makedirs(run)
        self.assertIsNone(w.nhc_of(run, {}))
        with open(os.path.join(run, "nhc.txt"), "w") as fh:
            fh.write("== ATLANTIC (no cyclones expected)\ntext\n\n== PACIFIC (WATCH)\ntext\n")
        self.assertEqual(w.nhc_of(run, {}), {"atlantic": {"quiet": True}, "pacific": {"quiet": False}})
        self.assertEqual(w.nhc_of(run, {"nhc_quiet": {"atlantic": True}}), {"atlantic": {"quiet": True}})

    def test_frame_times(self):
        now = dt.datetime(2026, 10, 18, 23, 34, tzinfo=dt.timezone.utc)
        self.assertEqual([t.strftime("%H:%M") for t in w.frame_times(now, 10, 6)], ["23:30", "23:20", "23:10", "23:00", "22:50", "22:40"])
        self.assertEqual([t.strftime("%H:%M") for t in w.frame_times(now, 30, 3)], ["23:30", "23:00", "22:30"])
        self.assertEqual(w.frame_times(now, 0, 6), [None])

    def test_in_season(self):
        self.assertTrue(w.in_season(self.now, self.cfg))
        self.assertFalse(w.in_season(dt.datetime(2026, 1, 5, tzinfo=TZ), self.cfg))


class Runs(Base):
    def test_full_run(self):
        f = Fake()
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertEqual(r["stamp"], "20261018-1734")
        self.assertEqual(r["products"], {"forecast": True, "imn": True, "nhc": True, "goes": True, "tiles": True})
        run = os.path.join(self.cfg["root"], "20261018-1734")
        for name in ("weather.json", "report.json", "report.txt", "digest.txt", "imn.txt", "nhc.txt", "goes.jpg"):
            self.assertTrue(os.path.isfile(os.path.join(run, name)), name)
        self.assertEqual(os.readlink(os.path.join(self.cfg["root"], "latest")), "20261018-1734")
        L = r["tiles"]["layers"]
        self.assertEqual(list(L), ["geocolor", "ir", "rain30", "rainday", "airmass", "visible", "dust", "fire", "radar", "infrared"])   # menu order
        # now is 17:34 local = 23:34 UTC; GOES 10-min cadence, newest first: 23:30 is not published yet, so the two
        # frames kept are 23:10 and 23:20 (oldest first in the result), and the search stops there
        self.assertEqual([x["dir"] for x in L["geocolor"]["frames"]], ["20261018T2310", "20261018T2320"])
        self.assertEqual((L["geocolor"]["tiles"], L["geocolor"]["maxzoom"], L["geocolor"]["source"]), (20, 6, "NASA GIBS GOES-East_ABI_GeoColor"))
        self.assertTrue(os.path.isfile(os.path.join(run, "tiles", "geocolor", "20261018T2320", "5", "5", "14.png")))
        self.assertFalse(os.path.exists(os.path.join(run, "tiles", "geocolor", "20261018T2330")))   # the empty frame leaves no folder
        self.assertFalse(any("GeoColor/default/2026-10-18T23:00:00Z" in u for u in f.calls))        # stopped after two frames
        self.assertEqual([x["dir"] for x in L["ir"]["frames"]], ["20261018T2320", "20261018T2330"])
        self.assertEqual((L["ir"]["tiles"], L["ir"]["maxzoom"], L["ir"]["time"]), (8, 5, L["ir"]["frames"][-1]["time"]))   # 2 frames x 4 tiles, zoom 5
        self.assertEqual([x["dir"] for x in L["rain30"]["frames"]], ["20261018T2300", "20261018T2330"])                  # 30-min cadence
        self.assertEqual(len(L["rainday"]["frames"]), 1)                                                                   # no cadence: one frame
        self.assertEqual((L["dust"]["tiles"], L["dust"]["maxzoom"]), (20, 6))                                             # Level7 layers reach zoom 6
        self.assertEqual([x["time"] for x in L["radar"]["frames"]], [1792366800, 1792371000])                              # RainViewer's own past frames
        self.assertEqual((L["radar"]["tiles"], L["radar"]["maxzoom"]), (20, 6))
        self.assertEqual(r["tiles"]["errors"], {})
        self.assertTrue(any("GOES-East_ABI_GeoColor/default/2026-10-18T23:20:00Z/" in u and "/6/29/10.png" in u for u in f.calls))   # WMTS order: z/row/col, explicit time
        self.assertEqual(sum(1 for u in f.calls if "rainviewer.com" in u), 1)         # the RainViewer index is fetched once
        digest = open(os.path.join(run, "digest.txt")).read().strip()
        self.assertEqual(digest, "Weather near Lakeview 18/10 17:34: today rain 80% (12 mm), 22-31C, wind 15 km/h NE; tomorrow rain 60%, 22-30C. No tropical alerts.")
        self.assertLessEqual(len(digest.encode()), 200)
        # posted once, after creating the group
        self.assertEqual([u.rsplit("/", 2)[-2:] for u, _ in f.posts], [["weather", "post"], ["v1", "groups"], ["weather", "post"]])
        self.assertEqual((f.posts[1][1]["id"], f.posts[1][1]["name"]), ("weather", "Weather"))
        state = w.read_state(self.cfg)
        self.assertEqual((state["last_slot"], state["last_success"], state["posted"]), ("2026-10-18 17:30", "20261018-1734", True))
        imn = open(os.path.join(run, "imn.txt")).read()
        self.assertTrue(imn.startswith("Válido para: Lunes 19"))
        self.assertIn("Pacífico Norte", imn)
        self.assertNotIn("Mapa del sitio", imn)
        self.assertIn("no cyclones expected", open(os.path.join(run, "report.txt")).read())

    def test_uplink_down_leaves_nothing(self):
        f = Fake(down=True)
        self.assertIsNone(w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now))
        self.assertEqual(sorted(os.listdir(self.cfg["root"])), [])
        self.assertEqual(len(f.calls), 1)                                           # one probe, nothing else

    def test_partial_run_keeps_the_rest(self):
        f = Fake(fail=("GEOCOLOR", "rainviewer", "watch"))
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertEqual(r["products"], {"forecast": True, "imn": True, "nhc": True, "goes": False, "tiles": True})
        self.assertIn("goes", r["errors"])
        self.assertNotIn("radar", r["tiles"]["layers"]); self.assertNotIn("infrared", r["tiles"]["layers"])   # RainViewer down: its layers are dropped
        self.assertIn("rainviewer", r["tiles"]["errors"])
        self.assertEqual(r["tiles"]["names"]["infrared"], "Infrared, RainViewer")          # failed layers keep a readable name
        self.assertIn("geocolor", r["tiles"]["layers"])
        run = os.path.join(self.cfg["root"], "20261018-1734")
        self.assertTrue(os.path.isfile(os.path.join(run, "report.txt")))
        self.assertFalse(os.path.exists(os.path.join(run, "goes.jpg")))
        self.assertTrue(os.readlink(os.path.join(self.cfg["root"], "latest")).endswith("1734"))
        self.assertIn("NHC watching: pacific", r["digest"])

    def test_unchanged_digest_not_resent_and_prune(self):
        f = Fake()
        w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        n = len(f.posts)
        later = self.now + dt.timedelta(minutes=1)
        w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=later)
        self.assertEqual(len(f.posts), n)                                            # same forecast, different clock: not re-sent
        # six runs are kept, the seventh prunes the oldest
        for i in range(2, 9):
            w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now + dt.timedelta(minutes=i))
        runs = sorted(x for x in os.listdir(self.cfg["root"]) if x[0].isdigit())
        self.assertEqual(len(runs), 6)
        self.assertEqual(runs[0], "20261018-1737")

    def test_layers_capped_per_source(self):
        self.cfg["zooms"] = [5, 6, 7, 8]
        f = Fake()
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        L = r["tiles"]["layers"]
        self.assertEqual((L["geocolor"]["tiles"], L["geocolor"]["maxzoom"]), (20, 6))
        self.assertEqual((L["ir"]["tiles"], L["ir"]["maxzoom"]), (8, 5))
        radar = L["radar"]
        self.assertEqual((radar["tiles"] + radar["missing"], radar["maxzoom"]), (60, 7))
        self.assertGreaterEqual(radar["missing"], 1)
        self.assertFalse(any("tiles.example" in u and "/256/8/" in u for u in f.calls))        # zoom 8 never asked of RainViewer
        self.assertFalse(any("Level6/6/" in u for u in f.calls))                                # Level6 layers never asked for zoom 6

    def test_bad_image_drops_the_layer(self):
        f = Fake(fail=("imerg-daily",))
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertNotIn("rainday", r["tiles"]["layers"])
        self.assertEqual(r["tiles"]["errors"]["rainday"], "no frame of 1 tried had tiles")
        self.assertFalse(os.path.exists(os.path.join(self.cfg["root"], "20261018-1734", "tiles", "rainday")))

    def test_gibs_down_keeps_rainviewer_layers(self):
        f = Fake(fail=("gibs",))
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertEqual(r["products"]["tiles"], True)
        self.assertEqual(sorted(r["tiles"]["layers"]), ["infrared", "radar"])
        self.assertEqual(r["tiles"]["errors"]["geocolor"], "no frame of 14 tried had tiles")

    def test_out_of_season_skips_nhc(self):
        f = Fake()
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=dt.datetime(2026, 2, 3, 11, 31, tzinfo=TZ))
        self.assertIsNone(r["products"]["nhc"])
        self.assertIn("Outside hurricane season", r["digest"])
        self.assertFalse(any("nhc.noaa" in u for u in f.calls))

    def test_no_key_no_post(self):
        self.cfg["mesher_key"] = ""
        f = Fake()
        w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertEqual(f.posts, [])

    def test_gps_run_names_the_place(self):
        t = self.now.timestamp()
        self.node(fix=True, updated=t, lat=10.2993, lon=-120.8396, fixed_at=t - 2)
        f = Fake()
        r = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertTrue(r["digest"].startswith("Weather near Beachside 18/10 17:34: today rain 80%"))
        self.assertLessEqual(len(r["digest"].encode()), 200)
        self.assertEqual((r["position"]["kind"], r["position"]["place"], r["position"]["label"]), ("gps", "near Beachside", "GPS position near Beachside"))
        self.assertTrue(any("latitude=10.2993&longitude=-120.8396" in u for u in f.calls))
        report = open(os.path.join(self.cfg["root"], "20261018-1734", "report.txt")).read()
        self.assertIn("(GPS position near Beachside)", report.splitlines()[0])
        state = w.read_state(self.cfg)
        self.assertEqual(state["forecast_position"]["lat"], 10.2993)
        self.assertEqual(state["last_fix"]["lat"], 10.2993)
        self.assertEqual(r["nhc_quiet"], {"atlantic": True, "pacific": True})

    def test_move_refreshes_the_forecast(self):
        t = self.now.timestamp()
        self.node(fix=True, updated=t, lat=10.632, lon=-120.44, fixed_at=t)          # Rivertown
        f = Fake()
        first = w.run_once(self.cfg, fetch=f.fetch, poster=f.post, now=self.now)
        self.assertTrue(first["digest"].startswith("Weather near Rivertown"))
        posts, calls = len(f.posts), len(f.calls)
        later = self.now + dt.timedelta(minutes=10)
        state = w.read_state(self.cfg)
        d = w.decide(self.cfg, state, later)
        self.assertEqual((d["action"], d["moved_km"]), ("none", 0.0))               # slot done, not moved
        self.node(fix=True, updated=later.timestamp(), lat=10.2993, lon=-120.8396, fixed_at=later.timestamp())   # drove to Beachside
        d = w.decide(self.cfg, w.read_state(self.cfg), later)
        self.assertEqual(d["action"], "move")
        self.assertAlmostEqual(d["moved_km"], 57.3, delta=0.5)
        r = w.refresh_forecast(self.cfg, fetch=f.fetch, poster=f.post, now=later)
        self.assertEqual(r["refreshed"], "moved")
        self.assertTrue(r["digest"].startswith("Weather near Beachside 18/10 17:44:"))
        self.assertEqual(len(f.posts), posts + 1)                                    # new place: posted
        new_calls = f.calls[calls:]
        self.assertEqual(len(new_calls), 2)                                          # the uplink probe + one forecast, no tiles
        self.assertIn("latitude=10.2993", new_calls[1])
        self.assertTrue(os.readlink(os.path.join(self.cfg["root"], "latest")).endswith("1734"))   # same run folder, updated in place
        run = os.path.join(self.cfg["root"], "20261018-1734")
        self.assertIn("near Beachside", open(os.path.join(run, "digest.txt")).read())
        self.assertEqual(json.load(open(os.path.join(run, "weather.json")))["tiles"], first["tiles"])
        self.assertTrue(open(os.path.join(run, "report.txt")).readline().rstrip().endswith("(GPS position near Beachside)"))
        # moved back right away: waits for move_min_interval
        self.node(fix=True, updated=later.timestamp(), lat=10.632, lon=-120.44, fixed_at=later.timestamp())
        d = w.decide(self.cfg, w.read_state(self.cfg), later + dt.timedelta(minutes=10))
        self.assertEqual(d["action"], "none")
        self.assertGreater(d["move_wait_s"], 0)
        d = w.decide(self.cfg, w.read_state(self.cfg), later + dt.timedelta(minutes=70))
        self.assertEqual(d["action"], "move")
        # the fallback point never counts as a move
        os.remove(self.cfg["node_json"])
        st = w.read_state(self.cfg); st.pop("last_fix")
        self.assertEqual(w.decide(self.cfg, st, later + dt.timedelta(minutes=70))["action"], "none")

    def test_move_with_uplink_down_keeps_everything(self):
        t = self.now.timestamp()
        self.node(fix=True, updated=t, lat=10.632, lon=-120.44, fixed_at=t)
        w.run_once(self.cfg, fetch=Fake().fetch, poster=Fake().post, now=self.now)
        before = open(os.path.join(self.cfg["root"], "latest", "digest.txt")).read()
        self.assertIsNone(w.refresh_forecast(self.cfg, fetch=Fake(down=True).fetch, poster=Fake().post, now=self.now))
        self.assertEqual(open(os.path.join(self.cfg["root"], "latest", "digest.txt")).read(), before)

    def test_main_check_and_due(self):
        os.makedirs(self.cfg["root"])
        w.DEFAULTS["root"] = self.cfg["root"]
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(w.main(["--check", "--root", self.cfg["root"]]), 0)
        d = json.loads(out.getvalue())
        self.assertTrue(d["due"]); self.assertIn("slot", d)
        # slot done: nothing to do, unless the console left a force file
        w.write_state(self.cfg, {"last_slot": d["slot"], "last_success": "x"})
        for force, action in ((False, "none"), (True, "run")):
            if force:
                open(os.path.join(self.cfg["root"], "force"), "w").close()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                w.main(["--check", "--root", self.cfg["root"]])
            self.assertEqual(json.loads(out.getvalue())["action"], action)


if __name__ == "__main__":
    unittest.main()
