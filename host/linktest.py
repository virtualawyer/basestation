#!/usr/bin/env python3
"""Two-board LoRa link test over Reticulum, plus BaseStation beacon listening.

Run one instance per RNode, each with its own Reticulum config directory
(see make_config below). Each instance:
  - registers an IN SINGLE destination "basestationtest.echo" and announces it,
  - writes its destination hash to <workdir>/<name>.hash,
  - waits for the peer's hash file, learns the path from the peer's announce,
  - sends N data packets to the peer and waits for delivery proofs (RTT),
  - registers the BaseStation GROUP destination for --key and logs beacons,
  - prints a JSON summary at the end.

Usage:
  linktest.py --name A --peer B --port /dev/cu.usbmodem101 --workdir DIR --key keys/nomad.key [--packets 5] [--duration 180]
"""
import argparse, json, os, sys, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import basestation_codec as nc
import RNS


def make_config(cfgdir, port):
    os.makedirs(cfgdir, exist_ok=True)
    with open(os.path.join(cfgdir, "config"), "w") as f:
        f.write(f"""[reticulum]
  enable_transport = No
  share_instance = No
  panic_on_interface_error = No
  loglevel = 3

[interfaces]
  [[LinkTest RNode]]
    type = RNodeInterface
    enabled = Yes
    port = {port}
    frequency = 915000000
    bandwidth = 125000
    txpower = 22
    spreadingfactor = 8
    codingrate = 5
""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True); ap.add_argument("--peer", required=True)
    ap.add_argument("--port", required=True); ap.add_argument("--workdir", required=True)
    ap.add_argument("--key", default=None); ap.add_argument("--packets", type=int, default=5)
    ap.add_argument("--duration", type=int, default=180)
    ap.add_argument("--send-after", type=int, default=0, help="seconds after start before sending (stagger two instances)")
    a = ap.parse_args()

    cfg = os.path.join(a.workdir, "rns-" + a.name)
    make_config(cfg, a.port)
    RNS.Reticulum(configdir=cfg, loglevel=3)
    log = lambda m: print(f"[{time.strftime('%H:%M:%S')}] {a.name}: {m}", flush=True)
    res = {"name": a.name, "port": a.port, "rx_packets": [], "tx": [], "beacons": [], "announce_from_peer": None}

    ident = RNS.Identity()
    dest = RNS.Destination(ident, RNS.Destination.IN, RNS.Destination.SINGLE, "basestationtest", "echo")
    dest.set_proof_strategy(RNS.Destination.PROVE_ALL)
    def on_rx(data, packet):
        res["rx_packets"].append({"data": data.decode(errors="replace"), "rssi": packet.get_rssi(), "snr": packet.get_snr()})
        log(f"received '{data.decode(errors='replace')}' rssi {packet.get_rssi()} snr {packet.get_snr()}")
    dest.set_packet_callback(on_rx)
    with open(os.path.join(a.workdir, a.name + ".hash"), "w") as f: f.write(dest.hash.hex())
    log(f"destination {dest.hash.hex()}")

    if a.key:
        key = nc.load_key(a.key)
        g = nc.group_destination(key)
        seen = set()
        def on_beacon(data, packet):
            try: b = nc.Beacon.unpack(data)
            except ValueError: return
            if (b.node_id, b.seq) in seen: return
            seen.add((b.node_id, b.seq))
            res["beacons"].append({**b.as_dict(), "rssi": packet.get_rssi(), "snr": packet.get_snr()})
            log(f"BEACON {b}  rssi {packet.get_rssi()} snr {packet.get_snr()}")
        g.set_packet_callback(on_beacon)
        log(f"listening for BaseStation beacons on {g.hash.hex()}")

    class AnnounceHandler:
        aspect_filter = "basestationtest.echo"
        def received_announce(self, destination_hash, announced_identity, app_data):
            if destination_hash != dest.hash and res["announce_from_peer"] is None:
                res["announce_from_peer"] = time.time()
                log(f"heard peer announce {destination_hash.hex()}")
    RNS.Transport.register_announce_handler(AnnounceHandler())

    def announcer():
        while True:
            dest.announce(); time.sleep(20)
    threading.Thread(target=announcer, daemon=True).start()

    start = time.time()
    peer_file = os.path.join(a.workdir, a.peer + ".hash")
    while not os.path.exists(peer_file) and time.time() - start < 30: time.sleep(0.5)
    peer_hash = bytes.fromhex(open(peer_file).read().strip()) if os.path.exists(peer_file) else None

    sent = 0
    while time.time() - start < a.duration:
        if peer_hash and sent < a.packets and time.time() - start >= a.send_after:
            if not RNS.Transport.has_path(peer_hash):
                RNS.Transport.request_path(peer_hash); time.sleep(5); continue
            pid = RNS.Identity.recall(peer_hash)
            if pid is None: time.sleep(2); continue
            out = RNS.Destination(pid, RNS.Destination.OUT, RNS.Destination.SINGLE, "basestationtest", "echo")
            msg = f"{a.name}->{a.peer} #{sent+1}"
            t0 = time.time(); entry = {"msg": msg, "delivered": False, "rtt": None}
            receipt = RNS.Packet(out, msg.encode()).send()
            if receipt:
                receipt.set_timeout(30)
                while receipt.status == RNS.PacketReceipt.SENT: time.sleep(0.1)
                if receipt.status == RNS.PacketReceipt.DELIVERED:
                    entry["delivered"] = True; entry["rtt"] = round(time.time() - t0, 2)
                    log(f"sent '{msg}' DELIVERED rtt {entry['rtt']} s")
                else:
                    log(f"sent '{msg}' NOT confirmed")
            res["tx"].append(entry); sent += 1
            time.sleep(4)
        else:
            time.sleep(1)

    res["summary"] = {"tx_sent": len(res["tx"]), "tx_delivered": sum(1 for t in res["tx"] if t["delivered"]),
                      "rx_packets": len(res["rx_packets"]), "beacons": len(res["beacons"])}
    with open(os.path.join(a.workdir, a.name + ".json"), "w") as f: json.dump(res, f, indent=1)
    log("SUMMARY " + json.dumps(res["summary"]))
    sys.stdout.flush(); os._exit(0)


if __name__ == "__main__":
    main()
