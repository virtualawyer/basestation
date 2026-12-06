#!/usr/bin/env python3
"""End-to-end check without radio: feed a firmware-format beacon into a real
Reticulum Transport (isolated config, no interfaces) and verify it is
delivered to the registered GROUP destination, that a PLAIN beacon is only
delivered when registered, and that unrelated hosts drop it silently."""
import os, sys, tempfile, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import basestation_codec as nc
import RNS

tmp = tempfile.mkdtemp(prefix="basestation-rns-")
with open(os.path.join(tmp, "config"), "w") as f:
    f.write("[reticulum]\n  enable_transport = No\n  share_instance = No\n  loglevel = 0\n[interfaces]\n")
RNS.Reticulum(configdir=tmp, loglevel=0)

class DummyInterface(RNS.Interfaces.Interface.Interface):
    """Stands in for an RNodeInterface: no IFAC, 508-byte MTU, RSSI reporting."""
    def __init__(self):
        super().__init__()
        self.name = "DummyRNode"; self.HW_MTU = 508; self.online = True
        self.ifac_size = 0; self.ifac_identity = None; self.ifac_key = None
        self.r_stat_rssi = -71; self.r_stat_snr = 9.5; self.r_stat_q = None
        self.reports_phy_stats = True          # RNodeInterface sets this, it gates RSSI/SNR attachment
        self.mode = RNS.Interfaces.Interface.Interface.MODE_FULL
    def process_outgoing(self, data): pass
    def __str__(self): return self.name

iface = DummyInterface()
RNS.Transport.interfaces.append(iface)

KEY = nc.generate_key()
received = []
def on_packet(data, packet):
    received.append((data, packet))

# Case A: GROUP destination registered with the right key (identity derived from the key)
dest = nc.group_destination(KEY)
dest.set_packet_callback(on_packet)
assert dest.hash == nc.group_dest_hash(KEY) and dest.hash in RNS.Transport.destinations_map

b = nc.Beacon(fix=3, node_id=0x1234, seq=7, utc=int(time.time()), lat_e7=102996000, lon_e7=-858378000,
              alt_m=20, speed_cms=0, course_half=0, sats=8, hdop_x10=12, batt_pct=90, batt_v=140, interval_10s=6)
pkt = nc.build_packet(b, key=KEY)
RNS.Transport.inbound(pkt, iface)
time.sleep(0.3)
assert len(received) == 1, f"GROUP beacon not delivered ({len(received)})"
data, packet = received[0]
got = nc.Beacon.unpack(data)
assert got.node_id == 0x1234 and got.seq == 7 and got.lat_e7 == 102996000
assert packet.rssi == -71 and packet.snr == 9.5, "RSSI/SNR not attached to the delivered packet"
print("PASS GROUP beacon delivered through RNS.Transport to the registered destination (with RSSI)")

# Reticulum deliberately does not de-duplicate single-hop GROUP/PLAIN packets
# (Transport.packet_filter returns before the hashlist check for them), so a
# repeated raw packet is delivered again and the application must de-duplicate
# by (node id, sequence). basestation_receiver.py does that.
RNS.Transport.inbound(pkt, iface); time.sleep(0.2)
assert len(received) == 2, f"expected the repeat to be delivered again, got {len(received)}"
received.pop()
print("PASS repeated GROUP packet is delivered again by Reticulum (application-level de-dup required)")
RNS.Transport.inbound(nc.build_packet(b, key=KEY), iface); time.sleep(0.2)
assert len(received) == 2

# Case B1: a beacon from another group (other key -> other destination hash) never reaches us
RNS.Transport.inbound(nc.build_packet(b, key=nc.generate_key()), iface); time.sleep(0.2)
assert len(received) == 2, "beacon of another group was delivered"
# Case B2: forged packet with OUR destination hash but encrypted with another key -> HMAC fails
# inside Destination.decrypt, callback not called, no exception
from RNS.Cryptography import Token
forged = nc.rns_header(True, KEY) + Token(nc.generate_key()).encrypt(b.pack())
RNS.Transport.inbound(forged, iface); time.sleep(0.2)
assert len(received) == 2, "forged beacon was delivered"
print("PASS other-group beacons and forged packets are dropped silently")

# Case C: PLAIN beacon is not delivered to the GROUP destination (type mismatch) ...
RNS.Transport.inbound(nc.build_packet(b), iface); time.sleep(0.2)
assert len(received) == 2, "PLAIN beacon reached the GROUP destination"
# ... but is delivered once a PLAIN destination is registered
pdest = RNS.Destination(None, RNS.Destination.IN, RNS.Destination.PLAIN, nc.APP_NAME, *nc.ASPECTS)
pdest.set_packet_callback(on_packet)
RNS.Transport.inbound(nc.build_packet(b), iface); time.sleep(0.2)
assert len(received) == 3 and nc.Beacon.unpack(received[2][0]).node_id == 0x1234
print("PASS PLAIN beacon only reaches a PLAIN destination")

# Case D: an IFAC-enabled interface drops the beacon (documented limitation), no crash
ifac_if = DummyInterface(); ifac_if.name = "IFAC"; ifac_if.ifac_size = 8
ifac_if.ifac_identity = RNS.Identity(); ifac_if.ifac_key = os.urandom(32)
RNS.Transport.interfaces.append(ifac_if)
RNS.Transport.inbound(nc.build_packet(b, key=KEY), ifac_if); time.sleep(0.2)
assert len(received) == 3 and ifac_if.ifac_violations == 1
print("PASS beacon on an IFAC interface is counted as an IFAC violation and dropped")

# Case E: a host with no BaseStation destination at all drops it without error
RNS.Transport.deregister_destination(dest); RNS.Transport.deregister_destination(pdest)
RNS.Transport.inbound(nc.build_packet(b, key=KEY), iface); time.sleep(0.2)
assert len(received) == 3
print("PASS uninterested host drops the beacon silently")

print("receiver path: 6 checks passed")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
