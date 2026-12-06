#!/usr/bin/env python3
"""Reach the BaseStation over LoRa from a computer with an RNode on USB.

Asks the mesh for a path to the BaseStation's LXMF address, sends each command given on the
command line (e.g. !ping !status) and prints the replies, plus every announce heard and the
radio's byte counters. Uses the BaseStation radio standard (915 MHz, 250 kHz, SF9, CR 4/5).

    BASESTATION_LXMF=<the BaseStation's LXMF address> python3 host/lora_probe.py /dev/cu.usbmodem2101 '!ping' '!status'

The BaseStation prints its LXMF address at the end of provisioning (and on the console). Needs rns, lxmf, pyserial.

host/lora_suite.py builds a longer test run on the same Probe class.

Some boards only answer when the port opens with DTR/RTS low (see RNODE_LINES_LOW in
rnodeconf_basestation.py), so the serial port is opened that way.
"""
import os
import sys
import tempfile
import time

import serial


class LinesLowSerial(serial.Serial):
    def __init__(self, *a, **kw):
        port = kw.pop("port", None)
        super().__init__(*a, **kw)
        self.dtr = False
        self.rts = False
        if port:
            self.port = port
            self.open()


serial.Serial = LinesLowSerial
import RNS  # noqa: E402  (after the serial patch, so RNodeInterface picks it up)
import LXMF  # noqa: E402

BASE = bytes.fromhex(os.environ.get("BASESTATION_LXMF", "").strip() or "00" * 16)   # set BASESTATION_LXMF to your node's address


class Probe:
    """One Reticulum + LXMF instance on the RNode, talking to the BaseStation."""

    def __init__(self, port, name="Mac LoRa probe"):
        if BASE == bytes(16):
            sys.exit("set BASESTATION_LXMF to the BaseStation's LXMF address (32 hex characters)")
        self.work = os.path.join(tempfile.gettempdir(), "basestation-lora-probe")
        os.makedirs(self.work, exist_ok=True)
        with open(os.path.join(self.work, "config"), "w") as fh:
            fh.write(f"""[reticulum]
  enable_transport = No
  share_instance = No
  panic_on_interface_error = No
[logging]
  loglevel = 2
[interfaces]
  [[LoRa probe]]
    type = RNodeInterface
    enabled = Yes
    port = {port}
    frequency = 915000000
    bandwidth = 250000
    txpower = 13
    spreadingfactor = 9
    codingrate = 5
""")
        self.heard, self.replies = [], []
        probe = self

        class Announces:
            aspect_filter = None

            def received_announce(self, destination_hash, announced_identity, app_data):
                probe.heard.append((time.strftime("%H:%M:%S"), RNS.prettyhexrep(destination_hash), (app_data or b"")[:30]))

        RNS.Reticulum(configdir=self.work)
        RNS.Transport.register_announce_handler(Announces())
        self.identity = RNS.Identity()
        self.router = LXMF.LXMRouter(identity=self.identity, storagepath=os.path.join(self.work, "lxmf"))
        self.src = self.router.register_delivery_identity(self.identity, display_name=name)
        self.router.register_delivery_callback(lambda m: self.replies.append(m.content_as_string()))
        self.dest = None
        time.sleep(4)
        self.radio = next((i for i in RNS.Transport.interfaces if "RNode" in type(i).__name__), None)

    def find_base(self, wait=90):
        """Seconds until a path to the BaseStation is known, or None."""
        t0 = time.time()
        RNS.Transport.request_path(BASE)
        while not RNS.Transport.has_path(BASE) and time.time() - t0 < wait:
            time.sleep(1)
            if int(time.time() - t0) % 30 == 0:
                RNS.Transport.request_path(BASE)
        if not RNS.Transport.has_path(BASE):
            return None
        self.dest = RNS.Destination(RNS.Identity.recall(BASE), RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        return time.time() - t0

    def ask(self, text, wait=90, direct=False):
        """Send text to the BaseStation; returns (reply or None, seconds, delivered?)."""
        method = LXMF.LXMessage.DIRECT if direct else LXMF.LXMessage.OPPORTUNISTIC
        msg = LXMF.LXMessage(self.dest, self.src, text, title="", desired_method=method)
        n, t0 = len(self.replies), time.time()
        self.router.handle_outbound(msg)
        while len(self.replies) == n and time.time() - t0 < wait:
            time.sleep(0.5)
        reply = self.replies[n] if len(self.replies) > n else None
        return reply, time.time() - t0, msg.state == LXMF.LXMessage.DELIVERED

    def counters(self):
        return (self.radio.txb, self.radio.rxb) if self.radio else (None, None)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    p = Probe(sys.argv[1])
    print("radio up:", bool(p.radio and p.radio.online), flush=True)
    secs = p.find_base()
    if secs is None:
        print("NO PATH to the BaseStation within 90 s", flush=True)
    else:
        print(f"path to the BaseStation after {secs:.0f} s, {RNS.Transport.hops_to(BASE)} hop(s)", flush=True)
        for cmd in sys.argv[2:]:
            reply, t, _ = p.ask(cmd)
            print(f"{cmd} -> " + (f"{reply}  ({t:.0f} s)" if reply is not None else "no reply in 90 s"), flush=True)
    tx, rx = p.counters()
    print(f"radio counters: sent {tx} B, received {rx} B", flush=True)
    print("announces heard:", p.heard or "none", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
