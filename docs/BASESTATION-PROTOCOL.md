# BaseStation protocol and storage reference (firmware 0.6)

Packet format on air: see `BEACON-FORMAT.md`. This file covers the serial
extension, the status block, persistent storage and the GNSS handling.

## 1. RNode serial (KISS) extension commands

All frames use the stock RNode framing: `FEND(0xC0) <cmd> <payload, escaped> FEND`.
Escaping is the stock rule: `0xC0 → 0xDB 0xDC`, `0xDB → 0xDB 0xDD`.
A stock firmware never answers these commands. A stock Reticulum host that
receives one of the reply frames discards it silently (verified in
`RNS/Interfaces/RNodeInterface.py`: unknown command bytes fall through).

| Cmd | Name | Host → device payload | Device → host reply |
|---|---|---|---|
| `0xA0` | `CMD_BASESTATION_MODE` | 1 byte: `0x00` off, `0x01` on, `0xFF` query | On `0xFF`: 1 byte state. On set: none, the device saves and **resets**. |
| `0xA1` | `CMD_BASESTATION_BEACON` | 1 byte: `0x00` off, `0x01` on, `0xFF` query | 1 byte state (always) |
| `0xA2` | `CMD_BASESTATION_INTERVAL` | 2 bytes big-endian seconds, `0xFFFF` query | 2 bytes interval (always); clamped to 10–3600 |
| `0xA3` | `CMD_BASESTATION_STATUS` | 1 byte, any | 66-byte status block (§2) |
| `0xA4` | `CMD_BASESTATION_KEY` | 64 bytes key; all-zero = erase key + destination | 1 byte: key-and-destination present |
| `0xA5` | `CMD_BASESTATION_DIAG` | 1 byte: `0x00` beacon diag, `0x01` UART/event dump | `0x00`: `mode(1) payload(28) packet(n)`: mode 1 GROUP, 2 PLAIN, `0xFE` no key & plain off (packet rendered as PLAIN, would not be transmitted). Payload uses the live fix, or a fixed test position flagged TEST. Nothing is transmitted. |
| `0xA6` | `CMD_BASESTATION_NODEID` | 2 bytes node id, `0xFFFF` = automatic | 2 bytes effective node id |
| `0xA7` | `CMD_BASESTATION_PLAIN` | 1 byte: `0x00` off, `0x01` on, `0xFF` query | 1 byte state (always) |
| `0xA8` | `CMD_BASESTATION_DEST` | 16 bytes GROUP destination hash for the stored key (host-computed) | 1 byte: key-and-destination present |

`0xA0–0xA8` were unused by RNode 1.86 and sit away from the upstream
allocation blocks (`0x00–0x0F`, `0x21–0x29`, `0x40–0x6E`, `0x80–0x90`).
Key provisioning order: `CMD_BASESTATION_KEY` then `CMD_BASESTATION_DEST`; beacons are
only considered "keyed" when both are stored (`rnodeconf --basestation-key` does
both).

## 2. Status block (`CMD_BASESTATION_STATUS` reply), 66 bytes, big-endian

| Offset | Type | Field |
|---|---|---|
| 0 | u8 | flags: bit0 enabled, bit1 beaconing, bit2 GNSS present, bit3 fix valid and fresh, bit4 L76K identified, bit5 key present, bit6 plain allowed, bit7 peer beacon seen |
| 1 | u8 | GNSS state: 0 off, 1 probing, 2 present, 3 absent, 4 standby |
| 2 | u8 | fix: 0 none, 2 = 2D, 3 = 3D |
| 3 | u8 | satellites in use |
| 4 | i32 | latitude, degrees × 1e7 |
| 8 | i32 | longitude, degrees × 1e7 |
| 12 | i32 | altitude above MSL, cm |
| 16 | u16 | ground speed, cm/s |
| 18 | u16 | course, degrees × 100 |
| 20 | u32 | UTC, seconds since 1970 (0 unknown) |
| 24 | u16 | HDOP × 10 |
| 26 | u16 | age of last valid fix, s (`0xFFFF` never) |
| 28 | u16 | beacon interval, s |
| 30 | u16 | effective node id |
| 32 | u32 | checksum-valid NMEA sentences since power-up |
| 36 | u32 | beacons transmitted (queued) |
| 40 | u32 | beacon attempts skipped |
| 44 | u8 | last skip reason: 0 none, 1 radio off, 2 no fix, 3 no key, 4 queue full |
| 45 | u16 | last peer node id (`0xFFFF` none) |
| 47 | u16 | age of last peer beacon, s |
| 49 | i8 | RSSI of last peer beacon, dBm |
| 50 | u16 | peer beacons decoded |
| 52 | u16 | beacons for our destination that failed HMAC/decrypt/unpack |
| 54 | u16 | current beacon sequence number |
| 56 | u32 | raw bytes received on the GNSS UART since boot |
| 60 | u32 | detected/current GNSS baud (0 = none) |
| 64 | u8 | pin config: bit0 UART pins swapped (RX 38 / TX 39), bit1 WAKE active-LOW, bit2 EN active-HIGH |
| 65 | u8 | current/last auto-detect combination index |

Only flag bit3 decides whether a position may be used: GNSS present, RMC
status `A`, GSA/GGA report a fix, last valid RMC younger than 10 s, lat/lon
not both zero.

## 3. Persistent storage

RNode keeps a 200-byte provisioning/config block at the end of its
emulated EEPROM (`eeprom_addr()`), and a 256-byte config sector at offset 0
(`config_addr()`) for Wi-Fi strings (`0x00–0x49` used upstream).

| Where | Address | Name | Meaning |
|---|---|---|---|
| reserved block | `0xBC` | `ADDR_CONF_BASESTATION` | `0x73` = enabled (flash default `0xFF` = disabled) |
| reserved block | `0xBD` | `ADDR_CONF_NBCN` | `0x73` = beaconing on |
| reserved block | `0xBE–0xBF` | `ADDR_CONF_NINT` | interval u16; `0xFFFF`/out of range → 60 |
| reserved block | `0xC0–0xC1` | `ADDR_CONF_NID` | node id; `0xFFFF` = device hash bytes 14-15 |
| reserved block | `0xC2` | `ADDR_CONF_NKST` | `0x73` = key stored |
| reserved block | `0xC3` | `ADDR_CONF_NPLN` | `0x73` = unencrypted beacons allowed |
| config sector | `0x80–0xBF` | `ADDR_CONF_NKEY` | 64-byte Reticulum GROUP key |
| config sector | `0xC0–0xCF` | `ADDR_CONF_NDST` | 16-byte GROUP destination hash for that key |

`rnodeconf --config` downloads the reserved block (`CMD_ROM_READ`), so the
patched tool prints the BaseStation lines without new read commands. The
key itself is never read back over serial. Stock firmware ignores all of
these bytes.

## 4. GNSS handling

- UART `HardwareSerial(1)`, 9600 8N1. **Verified on hardware 2026-09-26:**
  the L76K's TX arrives on ESP32 **GPIO 39** and its RX is driven from
  **GPIO 38** (the opposite of the Meshtastic pin names). `GNSS_EN` 34
  LOW = on, `GNSS_RST` 42 HIGH, `GNSS_WAKE` 40 HIGH = awake, Vext 36 LOW
  (already on for the OLED).
- Auto-detection: probing cycles 24 combinations (baud 9600 / 115200 /
  38400 × UART pin order × WAKE polarity × EN polarity), 3 s each, starting
  from the verified defaults, and keeps the first one that yields a
  checksum-valid sentence. The result (baud, pin config, combo index, raw
  byte count) is in the status block and `--basestation-status`.
- Probe: 1.2 s into each step `$PCAS06,0*1B`; an L76K answers
  `$GPTXT,01,01,02,SW=…` (flag bit4).
- Configure once, 5 s after output is stable: `$PCAS03,1,0,1,0,1,0,0,0,0,0,,,0,0`
  (GGA, GSA, RMC), `$PCAS02,1000` (1 Hz). The constellation is left at the
  module default (`$PCAS04` restarts the receiver).
- Absent: no sentence in the whole cycle (≈ 72 s) → power off, re-probe
  after 60 s (5 min after 3 misses). Silent for 20 s while present → absent.
- Debug: `--basestation-uart` (CMD_BASESTATION_DIAG with request byte `0x01`) returns
  the event log (combo applied, probe sent, first NMEA, present,
  configured, silent, absent, L76K, standby, wake; with seconds since boot)
  and the last 240 raw UART bytes.
- Duty cycle (beaconing on, interval ≥ 120 s, after a successful beacon):
  WAKE LOW → `standby`; WAKE HIGH 30 s before the next beacon; sleeps only
  if at least 20 s remain. Beaconing off → always awake.
- Parser: integer-only RMC/GGA/GSA, 96-byte sentence limit, checksum
  verified, ≤ 64 UART bytes per `loop()` pass.

## 5. Beacon scheduler

Every `loop()`: if beaconing is on and the next-beacon time has passed:
radio must be online, a key (or plain mode) must exist, the module is
woken if in standby, the fix must be valid → build packet → insert into
the stock TX ring (`basestation_queue_packet` in `RNode_Firmware.ino`, same
bookkeeping as a host `CMD_DATA` frame, refuses to interleave with a host
frame in progress). Success: next = now + interval. Any failure: next =
now + 5 s (2 s when the queue was full) and the reason is recorded.

## 6. Receive side

For every packet received from the radio (before it is forwarded to the
host), `basestation_rx_peek` checks the 19-byte header against the stored GROUP
destination (or the PLAIN hash), verifies/decrypts, unpacks, ignores TEST
beacons, and stores the last peer for the OLED and the status block. The
packet is always forwarded to the host unchanged.
