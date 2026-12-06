#!/usr/bin/env python3
"""BaseStation beacon receiver for a normal Reticulum host.

Registers the GROUP destination "nomad.gps.beacon" with the shared beacon
key (and optionally the PLAIN one for diagnostics) on a stock Reticulum
instance. Any RNode attached to that instance, stock or BaseStation build,
then delivers beacons here through the ordinary RNodeInterface -> Transport
path. Nothing in Reticulum or the RNode firmware needs to change on the
receiving side.

Usage:
  basestation_receiver.py --key-file nomad.key                 # print beacons
  basestation_receiver.py --key-file nomad.key --csv track.csv --gpx track.gpx
  basestation_receiver.py --key-file nomad.key --json          # one JSON object per line
  basestation_receiver.py --allow-plain                        # also accept unencrypted beacons
  basestation_receiver.py --key-file nomad.key --lxmf-to <dest hash> [--lxmf-min-interval 300]
                                                         # forward as LXMF text messages (Sideband/Ratspeak/NomadNet)
  basestation_receiver.py --gen-key nomad.key                  # create a key (same as rnodeconf --basestation-gen-key)

Reticulum config: uses ~/.reticulum by default (or --config DIR). Runs fine
next to rnsd / Sideband thanks to Reticulum's shared instance.
"""
import argparse
import csv
import json
import os
import sys
import time
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import basestation_codec as nc
import RNS


class Receiver:
    def __init__(self, args):
        self.args = args
        self.key = nc.load_key(args.key_file) if args.key_file else None
        self.seen = {}            # node_id -> (seq, time)
        self.count = 0
        self.lock = threading.Lock()
        self.csv_writer = None
        self.gpx = None
        self.lxmf = None
        self.lxmf_last = {}

        if args.csv:
            new = not os.path.exists(args.csv)
            self.csv_fh = open(args.csv, "a", newline="")
            self.csv_writer = csv.writer(self.csv_fh)
            if new:
                self.csv_writer.writerow(["received_utc", "node_id", "seq", "fix", "utc", "lat", "lon", "alt_m",
                                          "speed_kmh", "course", "sats", "hdop", "battery_percent", "battery_volts",
                                          "ext_power", "host_attached", "moving", "interval_s", "rssi", "snr", "mode"])
                self.csv_fh.flush()
        if args.gpx:
            self.gpx = open(args.gpx, "a")
            if self.gpx.tell() == 0:
                self.gpx.write('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="basestation_receiver">\n')
            self.gpx.flush()

    # ---- Reticulum wiring ----------------------------------------------
    def start(self):
        RNS.Reticulum(configdir=self.args.config, loglevel=self.args.loglevel)
        if self.key is not None:
            self.group = nc.group_destination(self.key)
            self.group.set_packet_callback(lambda data, packet: self.on_packet(data, packet, 1))
            RNS.log(f"Listening for encrypted BaseStation beacons on {RNS.prettyhexrep(self.group.hash)}", RNS.LOG_INFO)
        else:
            RNS.log("No --key-file given: encrypted beacons will be ignored", RNS.LOG_WARNING)
        if self.args.allow_plain:
            self.plain = RNS.Destination(None, RNS.Destination.IN, RNS.Destination.PLAIN, nc.APP_NAME, *nc.ASPECTS)
            self.plain.set_packet_callback(lambda data, packet: self.on_packet(data, packet, 2))
            RNS.log("Also accepting UNENCRYPTED beacons (--allow-plain)", RNS.LOG_WARNING)
        if self.args.lxmf_to:
            self.setup_lxmf()

    def setup_lxmf(self):
        try:
            import LXMF
        except ImportError:
            RNS.log("LXMF forwarding requested but the lxmf package is not installed (pip3 install lxmf)", RNS.LOG_ERROR)
            sys.exit(2)
        storage = os.path.join(os.path.expanduser("~"), ".basestation_receiver")
        os.makedirs(storage, exist_ok=True)
        idpath = os.path.join(storage, "identity")
        if os.path.isfile(idpath):
            identity = RNS.Identity.from_file(idpath)
        else:
            identity = RNS.Identity(); identity.to_file(idpath)
        self.lxmf_router = LXMF.LXMRouter(identity=identity, storagepath=storage)
        self.lxmf_source = self.lxmf_router.register_delivery_identity(identity, display_name="BASESTATION Receiver")
        self.lxmf_router.announce(self.lxmf_source.hash)
        self.lxmf_dest_hash = bytes.fromhex(self.args.lxmf_to)
        self.lxmf = LXMF
        RNS.log(f"LXMF forwarding to {self.args.lxmf_to} from {RNS.prettyhexrep(self.lxmf_source.hash)}", RNS.LOG_INFO)

    def forward_lxmf(self, b, rssi, snr):
        now = time.time()
        last = self.lxmf_last.get(b.node_id, 0)
        if now - last < self.args.lxmf_min_interval:
            return
        self.lxmf_last[b.node_id] = now
        if not RNS.Transport.has_path(self.lxmf_dest_hash):
            RNS.Transport.request_path(self.lxmf_dest_hash)
            RNS.log("No path to LXMF destination yet, requested one; message queued for next beacon", RNS.LOG_VERBOSE)
            return
        identity = RNS.Identity.recall(self.lxmf_dest_hash)
        if identity is None:
            RNS.log("LXMF destination identity unknown yet, waiting for its announce", RNS.LOG_VERBOSE)
            return
        dest = RNS.Destination(identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        d = b.as_dict()
        text = (f"BASESTATION {d['node_id']} {d['fix']} fix\n"
                f"{d['lat']:.6f}, {d['lon']:.6f}  alt {d['alt_m']} m\n"
                f"{d['speed_kmh']:.1f} km/h crs {d['course']}  sats {d['sats']}\n"
                f"geo:{d['lat']:.6f},{d['lon']:.6f}\n"
                f"utc {d['utc_iso']}  rssi {rssi} dBm")
        if d["battery_percent"] is not None:
            text += f"  bat {d['battery_percent']}%"
        msg = self.lxmf.LXMessage(dest, self.lxmf_source, text, title=f"BASESTATION {d['node_id']}",
                                  desired_method=self.lxmf.LXMessage.DIRECT)
        msg.try_propagation_on_fail = True
        self.lxmf_router.handle_outbound(msg)

    # ---- packet handling -------------------------------------------------
    def on_packet(self, data, packet, kind):
        try:
            b = nc.Beacon.unpack(data)
        except ValueError as e:
            RNS.log(f"Undecodable beacon payload: {e}", RNS.LOG_DEBUG)
            return
        if b.is_test:
            RNS.log(f"Ignoring diagnostic (TEST) beacon from {b.node_id:04x}", RNS.LOG_VERBOSE)
            return
        rssi = packet.get_rssi() if hasattr(packet, "get_rssi") else None
        snr = packet.get_snr() if hasattr(packet, "get_snr") else None
        mode = "group" if kind == 1 else "plain"
        with self.lock:
            prev = self.seen.get(b.node_id)
            # Reticulum does not de-duplicate single-hop GROUP/PLAIN packets, so
            # drop an exact repeat of the last sequence number from this node.
            if prev and prev[0] == b.seq and time.time() - prev[1] < 120:
                RNS.log(f"Duplicate beacon {b.node_id:04x}/{b.seq} ignored", RNS.LOG_DEBUG)
                return
            self.count += 1
            self.seen[b.node_id] = (b.seq, time.time())
        self.emit(b, rssi, snr, mode, prev)
        if self.lxmf:
            try: self.forward_lxmf(b, rssi, snr)
            except Exception as e: RNS.log(f"LXMF forward failed: {e}", RNS.LOG_ERROR)

    def emit(self, b, rssi, snr, mode, prev):
        d = b.as_dict()
        d.update({"received_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "rssi": rssi, "snr": snr, "mode": mode})
        if self.args.json:
            print(json.dumps(d), flush=True)
        else:
            extra = f"  rssi {rssi} dBm snr {snr} dB" if rssi is not None else ""
            gap = ""
            if prev and b.seq > prev[0] + 1:
                gap = f"  (missed {b.seq - prev[0] - 1})"
            print(f"[{d['received_utc']}] {b}{extra} [{mode}]{gap}", flush=True)
        if self.csv_writer:
            self.csv_writer.writerow([d["received_utc"], d["node_id"], d["seq"], d["fix"], d["utc"], d["lat"], d["lon"],
                                      d["alt_m"], d["speed_kmh"], d["course"], d["sats"], d["hdop"], d["battery_percent"],
                                      d["battery_volts"], d["ext_power"], d["host_attached"], d["moving"], d["interval_s"],
                                      rssi, snr, mode])
            self.csv_fh.flush()
        if self.gpx:
            t = d["utc_iso"] or d["received_utc"]
            self.gpx.write(f'<wpt lat="{d["lat"]:.7f}" lon="{d["lon"]:.7f}"><ele>{d["alt_m"]}</ele><time>{t}</time>'
                           f'<name>{d["node_id"]}-{d["seq"]}</name><desc>sats {d["sats"]} rssi {rssi}</desc></wpt>\n')
            self.gpx.flush()

    def close(self):
        if self.gpx:
            self.gpx.write("</gpx>\n"); self.gpx.close()
        if self.csv_writer:
            self.csv_fh.close()


def main():
    ap = argparse.ArgumentParser(description="Receive BaseStation GPS beacons on a Reticulum host")
    ap.add_argument("--key-file", metavar="file", help="64-byte beacon key (128 hex chars or raw), same as stored on the RNodes")
    ap.add_argument("--allow-plain", action="store_true", help="also accept unencrypted beacons (diagnostics)")
    ap.add_argument("--config", metavar="dir", default=None, help="Reticulum config directory (default ~/.reticulum)")
    ap.add_argument("--csv", metavar="file", help="append every beacon to this CSV file")
    ap.add_argument("--gpx", metavar="file", help="append waypoints to this GPX file")
    ap.add_argument("--json", action="store_true", help="print one JSON object per beacon instead of text")
    ap.add_argument("--lxmf-to", metavar="hash", help="forward each beacon as an LXMF message to this delivery destination (Sideband/Ratspeak address)")
    ap.add_argument("--lxmf-min-interval", type=int, default=300, metavar="s", help="minimum seconds between LXMF messages per node (default 300)")
    ap.add_argument("--gen-key", metavar="file", help="generate a new beacon key into file and exit")
    ap.add_argument("-v", "--verbose", action="count", default=0)
    args = ap.parse_args()
    args.loglevel = 3 + args.verbose

    if args.gen_key:
        key = nc.generate_key()
        with open(args.gen_key, "w") as f: f.write(key.hex() + "\n")
        try: os.chmod(args.gen_key, 0o600)
        except Exception: pass
        print(f"Wrote new beacon key to {args.gen_key}. Store it on each RNode with: rnodeconf_basestation.py <port> --basestation-key {args.gen_key}")
        return
    if not args.key_file and not args.allow_plain:
        ap.error("give --key-file (normal operation) and/or --allow-plain (diagnostics)")

    rx = Receiver(args)
    rx.start()
    RNS.log("basestation_receiver running, Ctrl-C to stop", RNS.LOG_INFO)
    try:
        while True: time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        rx.close()
        print(f"\n{rx.count} beacons received", file=sys.stderr)


if __name__ == "__main__":
    main()
