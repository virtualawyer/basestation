#!/usr/bin/env python3
"""A longer LoRa test run against the BaseStation: link quality, message sizes and every
command that does not alert or message other people.

    BASESTATION_LXMF=<the BaseStation's LXMF address> python3 host/lora_suite.py /dev/cu.usbmodem2101

Skipped on purpose (they notify or change things for real people): !sos !need !ok !rollcall
!post !join !leave !sms and !weather on/off.

Mesher answers at most 6 commands a minute per sender ("Slow down"), so sends are paced.
"""
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lora_probe import BASE, Probe, RNS  # noqa: E402

PINGS = 10
PACE = 10.5                          # seconds between sends: Mesher's limit is 6 commands a minute
COMMANDS = [   # (command, text the reply must contain; "" = any reply)
    ("!help", "!ping"),
    ("!status", "interfaces up"),
    ("!time", "UTC"),
    ("!whoami", ""),
    ("!where", ""),
    ("!groups", ""),
    ("!roster", ""),
    ("!location", "BaseStation"),
    ("!location 40.7128,-74.0060", "of you"),
    ("!weather", ""),
]
ECHO_SIZES = [20, 120, 250]          # single radio packet each way
DIRECT_SIZES = [600, 1500]           # link + multi-packet transfer each way


_last = [0.0]


def paced(p, text, **kw):
    wait = _last[0] + PACE - time.time()
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    reply, t, ok = p.ask(text, **kw)
    if reply and "slow down" in reply.lower():
        return None, t, ok                   # rate-limited: not an answer to the command
    return reply, t, ok


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    results, t_start = [], time.time()

    def record(name, ok, detail):
        results.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)

    p = Probe(sys.argv[1], name="Mac LoRa test")
    record("radio", bool(p.radio and p.radio.online), "board on USB, 915 MHz / 250 kHz / SF9 / CR 4/5")
    secs = p.find_base()
    if secs is None:
        record("path to the BaseStation", False, "none within 90 s")
        return finish(p, results, t_start)
    record("path to the BaseStation", True, f"{secs:.1f} s, {RNS.Transport.hops_to(BASE)} hop(s)")

    rtts, delivered = [], 0
    for _ in range(PINGS):
        reply, t, ok = paced(p, "!ping", wait=45)
        if reply and "pong" in reply:
            rtts.append(t)
        delivered += ok
    lost = PINGS - len(rtts)
    record("ping x10", lost == 0, f"{len(rtts)}/{PINGS} answered, {delivered}/{PINGS} delivery receipts" +
           (f", round trip min {min(rtts):.1f} / median {statistics.median(rtts):.1f} / max {max(rtts):.1f} s" if rtts else ""))

    for cmd, expect in COMMANDS:
        reply, t, _ = paced(p, cmd)
        ok = reply is not None and expect.lower() in reply.lower()
        record(cmd, ok, f"{t:.1f} s: " + (reply.replace("\n", " / ")[:150] if reply else "no reply"))

    for n in ECHO_SIZES:
        text = ("abcdefghij" * (n // 10 + 1))[:n]
        reply, t, ok = paced(p, f"!echo {text}")
        record(f"echo {n} chars (1 packet)", reply is not None and text in reply, f"{t:.1f} s, receipt {'yes' if ok else 'no'}")

    for n in DIRECT_SIZES:
        text = ("0123456789" * (n // 10 + 1))[:n]
        reply, t, ok = paced(p, f"!echo {text}", wait=240, direct=True)
        record(f"echo {n} chars (link, multi-packet)", reply is not None and text in reply,
               f"{t:.1f} s, receipt {'yes' if ok else 'no'}" + ("" if reply is None else f", reply {len(reply)} chars"))

    reply, t, _ = paced(p, "!nosuchcommand")
    record("unknown command answered", reply is not None, f"{t:.1f} s: " + (reply[:100] if reply else "no reply"))
    return finish(p, results, t_start)


def finish(p, results, t_start):
    tx, rx = p.counters()
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n{passed}/{len(results)} passed in {time.time() - t_start:.0f} s; radio sent {tx} B, received {rx} B; "
          f"announces heard: {len(p.heard)}", flush=True)
    os._exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
