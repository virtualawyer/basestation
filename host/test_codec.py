#!/usr/bin/env python3
"""Cross-check the firmware codec (compiled natively) against Reticulum's Token
and the Python codec, in both directions."""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import basestation_codec as nc
from RNS.Cryptography import Token

BIN = sys.argv[1]
KEY = bytes(range(64))                       # deterministic test key
IV = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
DEST = nc.group_dest_hash(KEY)
assert DEST != nc.DEST_HASH and len(DEST) == 16
ok = 0

def run(*args):
    return subprocess.run([BIN, *args], capture_output=True, text=True, check=False).stdout.strip()

# 1. Firmware-side GROUP packet must decrypt with Reticulum's own Token
pkt = bytes.fromhex(run("encode", KEY.hex(), DEST.hex(), IV.hex()))
assert len(pkt) == 19 + 16 + 32 + 32, f"unexpected GROUP packet length {len(pkt)}"
assert pkt[0] == 0x04 and pkt[1] == 0x00 and pkt[2:18] == DEST and pkt[18] == 0x00
plain = Token(KEY).decrypt(pkt[19:])
b = nc.Beacon.unpack(plain)
assert (b.node_id, b.seq, b.fix, b.lat_e7, b.lon_e7, b.alt_m, b.speed_cms, b.course_half, b.sats, b.hdop_x10,
        b.batt_pct, b.batt_v, b.interval_10s, b.utc) == (0xBEEF, 4242, 3, 102996123, -858378456, -12, 1234, 91, 11, 9, 87, 150, 6, 1790400000)
assert b.flags & nc.BF_BATT_VALID and b.flags & nc.BF_MOVING and not b.is_test
kind, b2 = nc.parse_packet(pkt, key=KEY)
assert kind == 1 and b2.pack() == plain
ok += 1; print("PASS firmware GROUP packet -> Reticulum Token.decrypt -> Python codec")

# 2. Same packet with the firmware's IV must equal the Python build with that IV
# (Token uses a random IV, so patch os.urandom for a deterministic comparison)
import RNS.Cryptography.Token  # noqa: F401  (ensure the module is loaded)
tokmod = sys.modules["RNS.Cryptography.Token"]   # the package re-exports the class under the same name
real_urandom = tokmod.os.urandom
tokmod.os.urandom = lambda n: IV if n == 16 else real_urandom(n)
try:
    py_pkt = nc.build_packet(b, key=KEY)
finally:
    tokmod.os.urandom = real_urandom
assert py_pkt == pkt, "Python and C encoders disagree byte-for-byte"
ok += 1; print("PASS Python build_packet is byte-identical to the firmware encoder")

# 3. Python-built GROUP packet (random IV) must verify and decode on the firmware side
py_pkt2 = nc.build_packet(b, key=KEY)
out = run("decode", KEY.hex(), DEST.hex(), py_pkt2.hex())
assert out.startswith("kind=1 fix=3 flags=0x27 node=beef seq=4242 utc=1790400000 lat=102996123 lon=-858378456 alt=-12 spd=1234 crs=91 sats=11 hdop=9 bpct=87 bv=150 int=6"), out
ok += 1; print("PASS Python GROUP packet -> firmware HMAC verify + decrypt + unpack")

# 4. Tampering must be rejected by both sides
bad = bytearray(py_pkt2); bad[30] ^= 0x01
assert run("decode", KEY.hex(), DEST.hex(), bytes(bad).hex()).startswith("FAIL")
try:
    nc.parse_packet(bytes(bad), key=KEY); raise SystemExit("tampered packet accepted by Python side")
except ValueError:
    pass
wrong_key = bytes(64)
assert run("decode", wrong_key.hex(), DEST.hex(), py_pkt2.hex()).startswith("FAIL")
other = nc.build_packet(b, key=bytes(range(1, 65)))          # valid beacon for a different key
assert run("decode", KEY.hex(), DEST.hex(), other.hex()).startswith("FAIL kind")
assert nc.packet_kind(other, KEY) == 0 and nc.packet_kind(other, bytes(range(1, 65))) == 1
ok += 1; print("PASS tampered packet, wrong key and other-group beacons are rejected on both sides")
# key -> identity -> destination derivation is deterministic and key-specific
assert nc.group_dest_hash(KEY) == nc.group_dest_hash(bytes(KEY)) and nc.group_dest_hash(bytes(range(1, 65))) != DEST
assert nc.derive_identity(KEY).hash == nc.derive_identity(KEY).hash
ok += 1; print("PASS per-key GROUP destination hash is deterministic and differs between keys")

# 5. PLAIN mode
ppkt = bytes.fromhex(run("encode_plain"))
assert len(ppkt) == 19 + 28 and ppkt[0] == 0x08
kind, b3 = nc.parse_packet(ppkt, allow_plain=True)
assert kind == 2 and b3.node_id == 0xBEEF
try:
    nc.parse_packet(ppkt); raise SystemExit("plain packet accepted without allow_plain")
except ValueError:
    pass
ok += 1; print("PASS PLAIN packet decodes only when explicitly allowed")

# 6. Reticulum's own packet parser accepts the frame as a GROUP DATA packet with the right hash
# (delivery through a live Transport and Destination.decrypt is covered by test_receiver.py)
import RNS
p = RNS.Packet(None, pkt); assert p.unpack()
assert p.destination_type == RNS.Destination.GROUP and p.packet_type == RNS.Packet.DATA
assert p.destination_hash == DEST and p.header_type == RNS.Packet.HEADER_1 and p.hops == 0
assert p.transport_type == RNS.Transport.BROADCAST and p.context == RNS.Packet.NONE
ok += 1; print("PASS RNS.Packet.unpack sees a HEADER_1 BROADCAST GROUP DATA packet for nomad.gps.beacon")

print(f"{ok} checks passed")
