# BaseStation configuration and button operation

All commands use the patched tool `host/rnodeconf_basestation.py` (a copy of
`rnodeconf` 1.5.4 with the BaseStation options; every stock option still
works). `<port>` is the RNode's USB port, `/dev/cu.usbmodem101` on macOS or `/dev/ttyACM0` on Linux.

```bash
alias rnc='python3 basestation/host/rnodeconf_basestation.py'   # from the folder you cloned into
```

## 1. Defaults after flashing

| Setting | Default | Meaning |
|---|---|---|
| BaseStation mode | **off** | device is a stock RNode: no GNSS power, no pages, stock button |
| GPS beaconing | off | |
| beacon interval | 60 s | 10–3600 |
| node id | auto | last two bytes of the device hash ("RNode XXXX") |
| beacon key | none | without a key beacons are **not** sent (unless plain mode is enabled) |
| unencrypted (plain) beacons | off | diagnostics only |

## 2. Commands

| Command | Effect |
|---|---|
| `rnc <port> --basestation-gps on` / `off` | enable/disable BaseStation; the device **resets** |
| `rnc <port> --basestation-beacon on` / `off` | GPS beaconing (live, no reset) |
| `rnc <port> --basestation-interval 60` | beacon interval in seconds |
| `rnc <port> --basestation-node-id 0x0042` / `auto` | node identifier in the beacon |
| `rnc --basestation-gen-key nomad.key` | create a new 64-byte key file (no device needed) |
| `rnc <port> --basestation-key nomad.key` | store the key + its GROUP destination on the device |
| `rnc <port> --basestation-key-clear` | erase the key |
| `rnc <port> --basestation-plain on` / `off` | allow unencrypted beacons when no key is stored |
| `rnc <port> --basestation-status` | live GNSS/beacon/peer status |
| `rnc <port> --basestation-diag` | encode a beacon and print it, nothing transmitted; add `--basestation-key nomad.key` to verify host-side decryption |
| `rnc <port> --basestation-uart` | GNSS event log + last raw UART bytes (wiring/baud debugging) |
| `rnc <port> --config` | stock configuration printout plus the BaseStation lines |

Several options can be combined in one call except `--basestation-gps`, which
resets the device and therefore exits.

## 3. Provisioning a beaconing node (typical)

```bash
rnc --basestation-gen-key ~/nomad.key                 # once per group of nodes
rnc /dev/cu.usbmodem101 --basestation-key ~/nomad.key --basestation-interval 60 --basestation-node-id 0x0001
rnc /dev/cu.usbmodem101 --basestation-gps on          # resets
rnc /dev/cu.usbmodem101 --basestation-diag --basestation-key ~/nomad.key   # optional: format check
rnc /dev/cu.usbmodem101 --basestation-beacon on       # or double-click the button
```

Give the same `nomad.key` to every node that should exchange beacons and
to every host running `basestation_receiver.py`. Treat it like a password: anyone
holding it can read and forge positions.

## 4. Standalone (no host attached) — TNC mode

The RNode's radio is only on while a host has configured it, **or** when the
device is in TNC mode. For beaconing without a laptop or phone, put the
board in TNC mode once with the same radio parameters you use in Reticulum:

```bash
rnc /dev/cu.usbmodem101 -T --freq 915000000 --bw 250000 --txp 22 --sf 9 --cr 5
```

(The stock `rnodeconf` prompts interactively for any `--txp` above 17 dBm;
the patched copy accepts it directly. With the stock tool use
`echo 22 | rnodeconf … -T …`.)

`rnc <port> -N` returns it to host mode. In host mode the beacon simply
uses Reticulum's radio session and needs nothing else. Either way, the
beacon obeys the same CSMA and airtime limits as host traffic.

## 5. Button (GPIO 0, PRG)

Stock behaviour is unchanged while BaseStation is **off**. While it is
**on**:

| Gesture | Action |
|---|---|
| double-click (two clicks within 350 ms) | toggle GPS beaconing on/off, persisted; the status page is shown and the LED blinks twice (on) or once (off) |
| single click (< 0.7 s) | stock: toggle Bluetooth; delivered 350 ms late so it can be distinguished from a double-click |
| hold 0.7–5 s | stock: deep sleep (also cuts GNSS power) |
| hold 5–10 s | stock: BLE pairing |
| hold > 10 s | stock: web console |
| any press while the display is blanked | wakes the display only |

## 6. OLED

Everything stock stays. With BaseStation on:

- a 7-px marker under the Bluetooth icon: **X** no module, **hollow +
  blinking dot** module present but no fix, **solid** fix;
- page rotation (4 s each) gains a **status page** (`RNODE xxxx`, frequency
  or `RADIO OFF`, `RNS: ON/OFF`, `GPS: PROBE/NONE/NOFIX/FIX2D/FIX3D/SLEEP`,
  `SAT nn Hx.x`, `BCN 60s` / `BEACON OFF` / `BCN NO KEY` / `BCN 60s!`
  (unencrypted), `TX n` / `TX WAIT`, `RXn` peer beacons), a **position
  page**, and, once another node has been heard, a **PEER page** (node id,
  position, altitude, RSSI, age, battery).
- Display blanking (`rnodeconf --timeout`) applies as before.

## 7. Power behaviour

- GNSS (L76K, ≈ 29 mA) is powered only while BaseStation is on.
- With beaconing on and an interval ≥ 120 s, the module is put into standby
  via its WAKE pin after each successful beacon and woken 30 s before the
  next one (`BASESTATION_DUTY_*` in `BaseStation.h`). With shorter intervals, or with
  beaconing off (live display wanted), it stays on. If a module ignores the
  pin, behaviour degrades to always-on.
- The ESP32 itself stays awake (a stock RNode does too). Deep sleep (button
  hold) stops everything, including beaconing; the GNSS cold-starts after
  wake because Vext is cut.
- A beacon that cannot be sent (radio off, no fix, no key, queue full) is
  retried every 5 s; the reason is visible in `--basestation-status` ("last skip").

## 8. Persistence map

EEPROM reserved block: `0xBC` mode, `0xBD` beacon, `0xBE-0xBF` interval,
`0xC0-0xC1` node id, `0xC2` key-present flag, `0xC3` plain-allowed.
Config sector: `0x80-0xBF` key (64 B), `0xC0-0xCF` GROUP destination hash.
Stock firmware ignores all of them; `rnodeconf --eeprom-backup` includes
the reserved block. Only `--eeprom-wipe` (which also erases provisioning)
clears them, so prefer `--basestation-gps off` and `--basestation-key-clear`.
