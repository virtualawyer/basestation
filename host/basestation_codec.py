"""BaseStation beacon codec (Python side).

Mirrors firmware/basestation_codec.h. Used by basestation_receiver.py, the
patched rnodeconf, and the test suite. Only needs the `rns` package for
the Token (AES-256-CBC + HMAC-SHA256) implementation.
"""
import struct
import time

import RNS
from RNS.Cryptography import Token

# On-air names are frozen from the N.O.M.A.D. era: the destination hashes and the
# key derivation depend on them, so changing them would cut off every flashed board.
APP_NAME = "nomad"
ASPECTS = ("gps", "beacon")

BEACON_VERSION = 0x01
PAYLOAD_LEN = 28
RNS_HDR_LEN = 19
KEY_LEN = 64

FLAGS_GROUP = 0x04
FLAGS_PLAIN = 0x08
CONTEXT_NONE = 0x00

BF_FIX_MASK = 0x03
BF_BATT_VALID = 0x04
BF_EXT_POWER = 0x08
BF_HOST = 0x10
BF_MOVING = 0x20
BF_TEST = 0x40

# PLAIN destination (diagnostics): fixed name hash, no identity.
DEST_HASH = RNS.Destination.hash(None, APP_NAME, *ASPECTS)
assert DEST_HASH.hex() == "8d3e512e406bc67da5cab55ee8ad1fcd", "destination hash drifted from the firmware constant"

# GROUP destination (normal operation): Reticulum binds an IN GROUP
# destination to an identity (RNS.Destination.__init__ appends one), so the
# identity is derived deterministically from the shared key. Everyone with
# the key computes the same identity, hence the same destination hash, and
# rnodeconf stores that hash on the RNode next to the key.
IDENTITY_SALT = b"nomad.gps.beacon"
IDENTITY_CONTEXT = b"identity-v1"


def derive_identity(key: bytes) -> "RNS.Identity":
    if len(key) != KEY_LEN: raise ValueError("key must be 64 bytes")
    prv = RNS.Cryptography.hkdf(length=RNS.Identity.KEYSIZE // 8, derive_from=key, salt=IDENTITY_SALT, context=IDENTITY_CONTEXT)
    return RNS.Identity.from_bytes(prv)


def group_dest_hash(key: bytes) -> bytes:
    return RNS.Destination.hash(derive_identity(key), APP_NAME, *ASPECTS)


def group_destination(key: bytes, direction=None) -> "RNS.Destination":
    """Registered IN GROUP destination for this key (needs a running Reticulum)."""
    if direction is None: direction = RNS.Destination.IN
    d = RNS.Destination(derive_identity(key), direction, RNS.Destination.GROUP, APP_NAME, *ASPECTS)
    d.load_private_key(key)
    assert d.hash == group_dest_hash(key)
    return d

_FMT = ">BBHHIiihHBBBBBB"
assert struct.calcsize(_FMT) == PAYLOAD_LEN


class Beacon:
    __slots__ = ("fix", "flags", "node_id", "seq", "utc", "lat_e7", "lon_e7", "alt_m",
                 "speed_cms", "course_half", "sats", "hdop_x10", "batt_pct", "batt_v", "interval_10s")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k, 0))
        if "batt_pct" not in kw: self.batt_pct = 0xFF
        if "batt_v" not in kw: self.batt_v = 0xFF

    # ---- derived values -------------------------------------------------
    @property
    def lat(self): return self.lat_e7 / 1e7
    @property
    def lon(self): return self.lon_e7 / 1e7
    @property
    def speed_kmh(self): return self.speed_cms * 0.036
    @property
    def course(self): return self.course_half * 2
    @property
    def hdop(self): return self.hdop_x10 / 10.0
    @property
    def interval_s(self): return self.interval_10s * 10
    @property
    def battery_percent(self): return None if self.batt_pct == 0xFF else self.batt_pct
    @property
    def battery_volts(self): return None if self.batt_v == 0xFF else 2.5 + self.batt_v / 100.0
    @property
    def is_test(self): return bool(self.flags & BF_TEST)
    @property
    def moving(self): return bool(self.flags & BF_MOVING)
    @property
    def host_attached(self): return bool(self.flags & BF_HOST)
    @property
    def ext_power(self): return bool(self.flags & BF_EXT_POWER)
    @property
    def fix_name(self): return {0: "none", 2: "2D", 3: "3D"}.get(self.fix, str(self.fix))

    def pack(self) -> bytes:
        flags = (self.flags & ~BF_FIX_MASK) | (self.fix & BF_FIX_MASK)
        return struct.pack(_FMT, BEACON_VERSION, flags, self.node_id, self.seq, self.utc,
                           self.lat_e7, self.lon_e7, self.alt_m, self.speed_cms, self.course_half,
                           self.sats, self.hdop_x10, self.batt_pct, self.batt_v, self.interval_10s)

    @classmethod
    def unpack(cls, data: bytes):
        if len(data) < PAYLOAD_LEN or data[0] != BEACON_VERSION:
            raise ValueError("not a BaseStation v1 beacon payload")
        f = struct.unpack(_FMT, data[:PAYLOAD_LEN])
        b = cls(flags=f[1], fix=f[1] & BF_FIX_MASK, node_id=f[2], seq=f[3], utc=f[4], lat_e7=f[5], lon_e7=f[6],
                alt_m=f[7], speed_cms=f[8], course_half=f[9], sats=f[10], hdop_x10=f[11], batt_pct=f[12],
                batt_v=f[13], interval_10s=f[14])
        return b

    def as_dict(self):
        return {
            "node_id": f"{self.node_id:04x}", "seq": self.seq, "fix": self.fix_name,
            "utc": self.utc, "utc_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.utc)) if self.utc else None,
            "lat": round(self.lat, 7), "lon": round(self.lon, 7), "alt_m": self.alt_m,
            "speed_kmh": round(self.speed_kmh, 1), "course": self.course, "sats": self.sats, "hdop": self.hdop,
            "battery_percent": self.battery_percent, "battery_volts": self.battery_volts,
            "ext_power": self.ext_power, "host_attached": self.host_attached, "moving": self.moving,
            "interval_s": self.interval_s, "test": self.is_test,
        }

    def __str__(self):
        d = self.as_dict()
        batt = f" bat {d['battery_percent']}%" if d["battery_percent"] is not None else ""
        return (f"node {d['node_id']} seq {d['seq']} {d['fix']} {d['lat']:.6f},{d['lon']:.6f} alt {d['alt_m']} m "
                f"{d['speed_kmh']:.1f} km/h crs {d['course']} sats {d['sats']} hdop {d['hdop']}{batt} "
                f"utc {d['utc_iso']}" + (" TEST" if d["test"] else ""))


# ---- packet level ---------------------------------------------------------
def rns_header(group: bool, key: bytes = None) -> bytes:
    dest = group_dest_hash(key) if group else DEST_HASH
    return bytes([FLAGS_GROUP if group else FLAGS_PLAIN, 0x00]) + dest + bytes([CONTEXT_NONE])


def build_packet(beacon: Beacon, key: bytes = None) -> bytes:
    """Build the on-air packet exactly like the firmware (GROUP if key given)."""
    payload = beacon.pack()
    if key is not None:
        if len(key) != KEY_LEN: raise ValueError("key must be 64 bytes")
        return rns_header(True, key) + Token(key).encrypt(payload)
    return rns_header(False) + payload


def packet_kind(raw: bytes, key: bytes = None) -> int:
    """1 = GROUP beacon for this key, 2 = PLAIN beacon, 0 = not ours."""
    if len(raw) < RNS_HDR_LEN + 1: return 0
    if raw[1] > 1: return 0
    if raw[18] != CONTEXT_NONE: return 0
    f = raw[0] & 0x7F
    if f == FLAGS_GROUP: return 1 if (key is not None and raw[2:18] == group_dest_hash(key)) else 0
    if f == FLAGS_PLAIN: return 2 if raw[2:18] == DEST_HASH else 0
    return 0


def parse_packet(raw: bytes, key: bytes = None, allow_plain: bool = False):
    """Return (kind, Beacon). Raises ValueError when it cannot be decoded."""
    kind = packet_kind(raw, key)
    if kind == 0: raise ValueError("not a BaseStation packet (or not for this key)")
    data = raw[RNS_HDR_LEN:]
    if kind == 1:
        if key is None: raise ValueError("encrypted beacon but no key")
        payload = Token(key).decrypt(data)   # raises on bad HMAC
    else:
        if not allow_plain: raise ValueError("plain beacon rejected (allow_plain is off)")
        payload = data
    return kind, Beacon.unpack(payload)


def generate_key() -> bytes:
    return Token.generate_key()


def load_key(arg: str) -> bytes:
    """Accept a 128-hex-char string or a path to a file containing it (or raw 64 bytes)."""
    import os
    s = arg.strip()
    if os.path.isfile(s):
        with open(s, "rb") as f: raw = f.read()
        try:
            txt = raw.decode("ascii").strip()
            if len(txt) == KEY_LEN * 2: return bytes.fromhex(txt)
        except Exception:
            pass
        if len(raw) == KEY_LEN: return raw
        raise ValueError(f"{s}: expected 64 raw bytes or 128 hex characters")
    if len(s) == KEY_LEN * 2: return bytes.fromhex(s)
    raise ValueError("key must be 128 hex characters or a path to a key file")
