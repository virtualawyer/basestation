"""The safety Mesher extension against a real Mesher dispatcher and store. Run with Mesher's interpreter:
    python3 -m unittest discover -s pi/safety/tests
MESHER_SRC points at another Mesher checkout (default: the mesher checkout next to this repo).
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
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

ALICE, BOB, CARL, ADMIN = "a1" * 16, "b2" * 16, "c3" * 16, "ad" * 16
HOME = (10.4500, -119.9700)


class Messenger:
    def __init__(self):
        self.sent = []

    def send(self, to, content, title="", **kw):
        self.sent.append((to, content, title))


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, kind, data):
        self.events.append((kind, data))


class Core:
    display_name, lxmf_address, reticulum, started_at, home = "BaseStation Pi", "cd" * 16, None, 0.0, ""


class Msg:
    def __init__(self, fields=None):
        self.fields = fields or {}


class FakeVoipms:
    def __init__(self):
        self._wake = threading.Event()

    def resolve(self, target):
        if target == "Owner":
            return "Owner", "+13055550100"
        if target.startswith("+1"):
            return None, target
        raise ValueError(f"No contact named {target}")


class Loaded:
    def __init__(self, name, instance):
        self.name, self.instance = name, instance


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class Safety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfg = Config(_merge(DEFAULTS, {"safety": {"no_worker": True}}), os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "m.db"))
        self.m, self.bus, self.voip = Messenger(), Bus(), FakeVoipms()
        self.d = CommandDispatcher(cfg, self.store, self.m, Core())
        spec = importlib.util.spec_from_file_location("safety_ext", os.path.join(os.path.dirname(HERE), "mesher_ext", "safety.py"))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.ext = self.mod.Extension()
        self.services = {"extensions": [Loaded("voipms", self.voip)]}
        self.ext.setup(ExtensionContext(cfg=cfg, store=self.store, bus=self.bus, messenger=self.m, core=Core(),
                                        home=self.tmp, services=self.services))
        self.ext.commands(self.d)
        self.store.add_member("rollcall", ADMIN, "admin")
        self.settings(sms_contacts=["Owner", "+15055550111"])

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def settings(self, **kw):
        doc = dict(self.mod.DEFAULTS, **kw)
        with open(os.path.join(self.tmp, "safety.json"), "w") as fh:
            json.dump(doc, fh)
        os.utime(os.path.join(self.tmp, "safety.json"), (time.time() + len(self.m.sent) + 1,) * 2)
        self.ext.reload(force=True)

    def say(self, who, text, fields=None):
        self.assertTrue(self.d.handle({"direction": "in", "peer": who, "content": text, "hops": 1}, Msg(fields)))
        return [s for s in self.m.sent if s[0] == who][-1][1]

    def sms_rows(self):
        return self.store._all("SELECT * FROM sms_outbox ORDER BY id")

    def test_group_created_and_ok_joins_roster(self):
        self.assertIsNotNone(self.store.get_group("rollcall"))
        r = self.say(ALICE, "!ok at home")
        self.assertTrue(r.startswith("Checked in OK at "), r)
        self.assertIn(ALICE, [m["hash"] for m in self.store.list_members("rollcall")])
        self.assertEqual(self.sms_rows(), [])                             # ok raises no notice
        self.assertIn("ALICE"[:0] or "OK", self.say(ALICE, "!roster"))

    def test_sos_escalates_by_mesh_sms_and_push_with_position(self):
        self.store.insert_position(telemetry.position_row(ALICE, telemetry.decode(telemetry.encode(*HOME)), "telemetry"))
        r = self.say(ALICE, "!sos broken leg at the river")
        self.assertIn("SOS received", r)
        to_admin = [s for s in self.m.sent if s[0] == ADMIN]
        self.assertEqual(len(to_admin), 1)
        self.assertIn("SOS from a1a1a1a1: broken leg at the river @10.45000,-119.97000", to_admin[0][1])
        rows = self.sms_rows()
        self.assertEqual([r["dst"] for r in rows], ["+13055550100", "+15055550111"])
        self.assertTrue(rows[0]["text"].startswith("SOS from a1a1a1a1: broken leg"))
        self.assertTrue(self.voip._wake.is_set())
        feed = [d for k, d in self.bus.events if k == "feed.item"]
        self.assertEqual(feed[-1]["feed"], "safety")
        self.assertAlmostEqual(feed[-1]["lat"], 10.45, places=4)

    def test_sos_position_from_message_telemetry(self):
        self.say(BOB, "!sos", {LXMF.FIELD_TELEMETRY: telemetry.encode(*HOME)})
        self.assertIn("no details @10.45000,-119.97000", [s for s in self.m.sent if s[0] == ADMIN][-1][1])

    def test_need_requires_text_and_sms_kinds_respected(self):
        self.assertTrue(self.say(BOB, "!need").startswith("Say what you need"))
        self.settings(sms_contacts=["Owner"], sms_kinds=["sos"])
        self.say(BOB, "!need water for 4")
        self.assertIn("needs help: water for 4", [s for s in self.m.sent if s[0] == ADMIN][-1][1])
        self.assertEqual(self.sms_rows(), [])                             # need not in sms_kinds

    def test_keyword_sos_in_free_text_with_cooldown(self):
        ev = {"type": "message.received", "data": {"peer": CARL, "content": "mayday engine out near Lakeview"}}
        self.ext.on_event(ev)
        self.ext.on_event(ev)                                              # cooldown: one notice
        self.assertEqual(len([s for s in self.m.sent if s[0] == ADMIN]), 1)
        self.assertEqual(len(self.sms_rows()), 2)
        self.assertFalse([d for k, d in self.bus.events if k == "feed.item"])   # ntfy alerts keywords itself
        self.ext.on_event({"type": "message.received", "data": {"peer": CARL, "content": "!read emergency"}})
        self.assertEqual(self.ext.roster()[0]["state"], "sos")

    def test_rollcall_flow(self):
        for p in (ALICE, BOB, CARL):
            self.store.add_member("rollcall", p)
        self.assertIn("Only the roll call admins", self.say(ALICE, "!rollcall"))
        r = self.say(ADMIN, "!rollcall 30")
        self.assertTrue(r.startswith("Roll call sent to 4 members"), r)
        self.assertIn("Roll call from BaseStation Pi: reply !ok, !need <what> or !sos", [s for s in self.m.sent if s[0] == BOB][-1][1])
        self.assertIn("Roll call: 1 of 4 in.", self.say(ALICE, "!ok"))
        self.say(BOB, "!need insulin")
        roster = {r["peer"]: r["state"] for r in self.ext.roster()}
        self.assertEqual((roster[ALICE], roster[BOB], roster[CARL]), ("ok", "need", "waiting"))
        self.assertEqual(self.ext.close_due(), [])                          # not due yet
        missing = self.ext.close_due(now=time.time() + 31 * 60)
        self.assertEqual(sorted(missing), sorted([CARL, ADMIN]))
        last = [s for s in self.m.sent if s[0] == ADMIN][-1][1]
        self.assertIn("Roll call: 2 not heard from", last)
        self.assertIn("2 answered, 1 need help", last)
        self.assertIsNone(self.ext.open_rollcall())
        self.assertTrue(any(r["text"].startswith("Roll call: 2 not heard from") for r in self.sms_rows()))

    def test_rollcall_stop(self):
        self.say(ADMIN, "!rollcall")
        self.assertIn("Roll call closed", self.say(ADMIN, "!rollcall stop"))
        self.assertIn("No roll call is open", self.say(ADMIN, "!rollcall stop"))
        self.assertTrue(self.say(ADMIN, "!rollcall soon").startswith("Usage:"))

    def test_geofence_exit_with_hysteresis_and_cooldown(self):
        self.settings(sms_contacts=["Owner"], zones=[{"id": "camp", "name": "Camp", "lat": HOME[0], "lon": HOME[1],
                                                       "radius_m": 500, "watch": ["beacons"], "alert": "exit"}])
        b = lambda lat, lon, t: self.ext.on_event({"type": "beacon.received", "data": {"node_id": "0001", "fix": 3, "lat": lat, "lon": lon}})
        b(HOME[0], HOME[1], 0)                                                # first sighting: silent
        b(HOME[0] + 0.0048, HOME[1], 0)                                       # ~534 m: hysteresis band
        self.assertFalse([s for s in self.m.sent if s[0] == ADMIN])
        b(HOME[0] + 0.0100, HOME[1], 0)                                       # 1.1 km: exit
        notes = [s for s in self.m.sent if s[0] == ADMIN]
        self.assertEqual(len(notes), 1)
        self.assertIn("Node001 left Camp", notes[0][1])
        self.assertEqual(len(self.sms_rows()), 1)
        b(HOME[0], HOME[1], 0)                                                # back in: alert is exit only
        b(HOME[0] + 0.0100, HOME[1], 0)                                       # out again within cooldown
        self.assertEqual(len([s for s in self.m.sent if s[0] == ADMIN]), 1)
        st = self.ext.status()["zones"][0]["subjects"][0]
        self.assertEqual((st["name"], st["inside"]), ("Node001", False))

    def test_geofence_peers_enter(self):
        self.settings(zones=[{"name": "Clinic", "lat": HOME[0], "lon": HOME[1], "radius_m": 200, "watch": "peers", "alert": "enter"}])
        p = lambda lat: self.ext.on_event({"type": "position.received", "data": {"peer": ALICE, "lat": lat, "lon": HOME[1]}})
        p(HOME[0] + 0.01)
        p(HOME[0])
        self.assertIn("a1a1a1a1 entered Clinic", [s for s in self.m.sent if s[0] == ADMIN][-1][1])
        self.ext.on_event({"type": "beacon.received", "data": {"node_id": "0002", "fix": 3, "lat": HOME[0], "lon": HOME[1]}})
        self.assertEqual([z["subjects"] for z in self.ext.status()["zones"]][0][0]["subject"], ALICE)   # beacons not watched

    def test_polygon_geofence_enter_exit_and_edge_band(self):
        # a ~1 km square around HOME (0.009 deg lat is about 1 km)
        sq = [[HOME[0] - 0.0045, HOME[1] - 0.0045], [HOME[0] - 0.0045, HOME[1] + 0.0045],
              [HOME[0] + 0.0045, HOME[1] + 0.0045], [HOME[0] + 0.0045, HOME[1] - 0.0045]]
        self.settings(zones=[{"id": "farm", "name": "Farm", "shape": "polygon", "points": sq + [sq[0]],
                              "watch": ["beacons"], "alert": "both"}])
        z = self.ext.conf["zones"][0]
        self.assertEqual((z["shape"], len(z["points"])), ("polygon", 4))                  # closing point dropped
        self.assertAlmostEqual(z["lat"], HOME[0], places=6)                               # centroid kept for lists
        self.assertTrue(600 < z["radius_m"] < 750)                                        # half-diagonal
        b = lambda lat, lon: self.ext.on_event({"type": "beacon.received", "data": {"node_id": "0001", "fix": 3, "lat": lat, "lon": lon}})
        b(HOME[0], HOME[1])                                                                # first sighting: silent
        b(HOME[0] + 0.0047, HOME[1])                                                       # ~22 m outside: edge band
        self.assertFalse([s for s in self.m.sent if s[0] == ADMIN])
        b(HOME[0] + 0.0080, HOME[1])                                                       # ~390 m outside: left
        self.assertIn("Node001 left Farm", [s for s in self.m.sent if s[0] == ADMIN][-1][1])
        self.ext.track("beacon:0001", HOME[0], HOME[1] + 0.0040, now=time.time() + 700)  # inside near the east edge, after the cooldown
        self.assertIn("Node001 entered Farm", [s for s in self.m.sent if s[0] == ADMIN][-1][1])

    def test_polygon_shape_rules(self):
        with self.assertRaises(ValueError):
            self.mod.clean_zone({"shape": "polygon", "points": [[10, -85], [10.1, -85]]})  # 2 points
        with self.assertRaises(ValueError):
            self.mod.clean_zone({"shape": "polygon", "points": [[10, -85], [95, -85], [10, -84]]})
        with self.assertRaises(ValueError):
            self.mod.clean_zone({"shape": "polygon", "points": "nope"})
        # a concave L shape: the notch is outside
        L = [[0, 0], [0, 0.02], [0.01, 0.02], [0.01, 0.01], [0.02, 0.01], [0.02, 0]]
        self.assertTrue(self.mod.in_polygon(0.005, 0.015, L))
        self.assertFalse(self.mod.in_polygon(0.015, 0.015, L))
        self.assertTrue(self.mod.in_polygon(0.015, 0.005, L))
        self.assertAlmostEqual(self.mod.distance_to_outline_m(0.015, 0.015, L), 556, delta=5)   # 0.005 deg to the notch walls

    def test_bad_zone_rejected_and_skipped(self):
        with self.assertRaises(ValueError):
            self.mod.clean_zone({"lat": 95, "lon": 0, "radius_m": 100})
        with self.assertRaises(ValueError):
            self.mod.clean_zone({"lat": 10, "lon": 0, "radius_m": 100, "alert": "sometimes"})
        self.settings(zones=[{"lat": 95, "lon": 0, "radius_m": 100}, {"name": "ok", "lat": 1, "lon": 2, "radius_m": 50}])
        self.assertEqual([z["name"] for z in self.ext.conf["zones"]], ["ok"])

    def test_notify_list_overrides_admins_and_sms_off_without_voipms(self):
        self.settings(notify_peers=[BOB])
        self.services["extensions"] = []
        self.say(ALICE, "!sos")
        self.assertTrue([s for s in self.m.sent if s[0] == BOB and "SOS from" in s[1]])
        self.assertFalse([s for s in self.m.sent if s[0] == ADMIN])
        self.assertEqual(self.sms_rows(), [])
        self.assertFalse(self.ext.status()["sms_ready"])

    def test_status_and_help(self):
        self.say(ALICE, "!ok")
        st = self.ext.status()
        self.assertEqual(st["roster"][0]["state"], "unknown")      # ADMIN sorts before ok members
        self.assertEqual({r["state"] for r in st["roster"]}, {"unknown", "ok"})
        self.assertTrue(st["sms_ready"])
        help_text = self.say(ALICE, "!help")
        for cmd in ("!ok", "!need", "!sos", "!roster", "!rollcall"):
            self.assertIn(cmd, help_text)


if __name__ == "__main__":
    unittest.main()


_RNS_DIR = None


def reticulum():
    """One in-process Reticulum instance (no interfaces) for tests that build real LXMF messages."""
    global _RNS_DIR
    import RNS
    if _RNS_DIR is None:
        _RNS_DIR = tempfile.mkdtemp()
        with open(os.path.join(_RNS_DIR, "config"), "w") as fh:
            fh.write("[reticulum]\n  enable_transport = No\n  share_instance = No\n[logging]\n  loglevel = 1\n[interfaces]\n")
        RNS.Reticulum(_RNS_DIR)
    return RNS


class StoreMessenger:
    """Like Mesher's Messenger.send: stores an outbound row and returns it."""
    def __init__(self, store):
        self.store, self.sent = store, []

    def send(self, to, content, title="", **kw):
        self.sent.append((to, content, title))
        return self.store.insert_message({"id": os.urandom(8).hex(), "direction": "out", "peer": to, "source": "cd" * 16,
                                          "destination": to, "title": title, "content": content, "state": "outbound",
                                          "method": "opportunistic"})


class Router:
    def __init__(self, hosting=True):
        self.propagation_node, self.stored = hosting, []

    def lxmf_propagation(self, lxmf_data, stamp_data=None, stamp_value=None, **kw):
        # LXMF 1.2.1 clean_message_store keeps only files named <id>_<received>_<value> with value >= 1
        assert stamp_value is not None and stamp_value >= 1, "a stamp value of 0/None gets purged"
        self.stored.append((lxmf_data, stamp_data))
        return True


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class Pickup(unittest.TestCase):
    """Alerts the phone does not confirm go to the node's own propagation store."""
    def setUp(self):
        RNS = reticulum()
        self.RNS = RNS
        self.tmp = tempfile.mkdtemp()
        cfg = Config(_merge(DEFAULTS, {"safety": {"no_worker": True}}), os.path.join(self.tmp, "config.toml"))
        self.store = Store(os.path.join(self.tmp, "m.db"))
        self.phone = RNS.Identity()
        self.phone_hash = RNS.Destination.hash(self.phone, "lxmf", "delivery").hex()
        RNS.Identity.remember(RNS.Identity.get_random_hash(), bytes.fromhex(self.phone_hash), self.phone.get_public_key())
        node = RNS.Identity()
        core = Core()
        core.delivery_destination = RNS.Destination(node, RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
        core.router = self.router = Router()
        self.core = core
        self.m = StoreMessenger(self.store)
        spec = importlib.util.spec_from_file_location("safety_ext_p", os.path.join(os.path.dirname(HERE), "mesher_ext", "safety.py"))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.ext = self.mod.Extension()
        self.ext.setup(ExtensionContext(cfg=cfg, store=self.store, bus=Bus(), messenger=self.m, core=core,
                                        home=self.tmp, services={"extensions": []}))
        self.ext.save({**self.ext.conf, "notify_peers": [self.phone_hash]})

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def alert(self):
        self.ext.notify("sos", "SOS from Ana", "leg broken @10.1,-120.1")
        return self.store.list_messages(peer=self.phone_hash)[0]["id"]

    def notice(self):
        return dict(self.ext.db.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 1").fetchone())

    def test_failed_alert_is_filed_for_pickup_and_readable_by_the_phone(self):
        mid = self.alert()
        self.assertEqual(self.ext.check_pending(), [])                       # still in flight, not yet due
        self.store.set_message_state(mid, "failed")
        self.ext.on_event({"type": "message.state", "data": {"id": mid, "state": "failed"}})
        self.assertEqual(len(self.router.stored), 1)
        data, stamp = self.router.stored[0]
        self.assertEqual(data[:16].hex(), self.phone_hash)
        self.assertEqual(stamp, b"\x00" * 32)
        import LXMF
        msg = LXMF.LXMessage.unpack_from_bytes(data[:16] + self.phone.decrypt(data[16:]))
        self.assertEqual(msg.content_as_string(), "SOS from Ana: leg broken @10.1,-120.1")
        self.assertEqual(msg.title_as_string(), "SOS from Ana")
        self.assertEqual(self.notice()["pickup"], 1)
        self.assertEqual(self.ext.db.execute("SELECT count(*) FROM pending").fetchone()[0], 0)

    def test_unconfirmed_after_the_wait_and_delivered_ones_left_alone(self):
        mid = self.alert()
        self.store.set_message_state(mid, "sent")
        self.assertEqual(self.ext.check_pending(now=time.time() + 4 * 60), [])
        self.assertEqual(self.ext.check_pending(now=time.time() + 6 * 60), [mid])
        self.assertEqual(len(self.router.stored), 1)
        mid2 = self.alert()
        self.store.set_message_state(mid2, "delivered")
        self.assertEqual(self.ext.check_pending(now=time.time() + 60 * 60), [mid2])
        self.assertEqual(len(self.router.stored), 1)                         # delivered: nothing filed
        self.assertEqual(self.notice()["pickup"], 0)

    def test_not_hosting_or_unknown_phone(self):
        self.router.propagation_node = False
        mid = self.alert()
        self.store.set_message_state(mid, "failed")
        self.ext.check_pending()
        self.assertEqual(self.router.stored, [])
        self.assertEqual(self.notice()["pickup"], 0)
        self.router.propagation_node = True
        self.assertEqual(self.ext.store_for_pickup("ee" * 16, "x", "y"), "the phone's key is unknown (never announced)")

    def test_pending_survives_a_restart(self):
        mid = self.alert()
        self.store.set_message_state(mid, "failed")
        again = self.mod.Extension()
        again.setup(ExtensionContext(cfg=self.ext.ctx.cfg, store=self.store, bus=Bus(), messenger=self.m, core=self.core,
                                     home=self.tmp, services={"extensions": []}))
        self.assertEqual(again.check_pending(), [mid])
        self.assertEqual(len(self.router.stored), 1)


@unittest.skipIf(CommandDispatcher is None, "Mesher is not importable")
class PickupRealRouter(unittest.TestCase):
    """Against LXMF's own router: the filed alert survives clean_message_store and is listed for the phone."""
    def test_survives_lxmf_cleanup(self):
        RNS = reticulum()
        import LXMF
        tmp = tempfile.mkdtemp()
        try:
            router = LXMF.LXMRouter(identity=RNS.Identity(), storagepath=os.path.join(tmp, "lxmf"))
            router.enable_propagation()
            node = router.register_delivery_identity(RNS.Identity(), display_name="Node")
            phone = RNS.Identity()
            phone_hash = RNS.Destination.hash(phone, "lxmf", "delivery")
            RNS.Identity.remember(RNS.Identity.get_random_hash(), phone_hash, phone.get_public_key())
            core = Core()
            core.router, core.delivery_destination = router, node
            spec = importlib.util.spec_from_file_location("safety_ext_r", os.path.join(os.path.dirname(HERE), "mesher_ext", "safety.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            ext = mod.Extension()
            cfg = Config(_merge(DEFAULTS, {"safety": {"no_worker": True}}), os.path.join(tmp, "config.toml"))
            ext.setup(ExtensionContext(cfg=cfg, store=Store(os.path.join(tmp, "m.db")), bus=Bus(), messenger=Messenger(),
                                       core=core, home=tmp, services={"extensions": []}))
            self.assertEqual(ext.store_for_pickup(phone_hash.hex(), "SOS from Ana: test", "SOS"), "stored")
            router.clean_message_store()
            entries = [e for e in router.propagation_entries.values() if e[0] == phone_hash]
            self.assertEqual(len(entries), 1, "LXMF purged the filed alert")
            self.assertTrue(os.path.isfile(entries[0][1]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
