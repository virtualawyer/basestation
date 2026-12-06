# BaseStation GPS beacon — packet specification (v1)

## 1. Design summary

A beacon is a **valid Reticulum packet** that the RNode builds itself. It is
not a Reticulum implementation: the firmware only prepends a fixed 19-byte
header and, in normal operation, encrypts the payload with Reticulum's own
symmetric token construction. A completely stock RNode plus stock Reticulum
on the receiving side delivers it to any application that registers the
matching destination (see `host/basestation_receiver.py`). Hosts that do not
register it drop the packet silently; Reticulum never forwards it.

Two modes:

| Mode | Reticulum destination type | Use |
|---|---|---|
| **GROUP** (default whenever a key is stored) | `GROUP` (0x01), payload wrapped in a Reticulum Token (AES-256-CBC + HMAC-SHA256, 64-byte pre-shared key) | normal operation |
| **PLAIN** (only if `--basestation-plain on` and no key) | `PLAIN` (0x02), payload in clear | bench diagnostics |

The firmware never transmits when there is no valid, fresh GNSS fix, and
never transmits a beacon flagged `TEST`.

## 2. On-air layout

RNode's own 1-byte radio header (sequence nibble + split flag) precedes
everything, exactly as for host traffic, and is stripped by the receiving
RNode. What Reticulum sees:

```
offset  size  field
0       1     flags   = 0x04 (GROUP) or 0x08 (PLAIN)
                        bit7 IFAC=0, bits6 header type HEADER_1, bit5 context flag 0,
                        bit4 transport type BROADCAST, bits3-2 destination type, bits1-0 packet type DATA
1       1     hops    = 0x00
2       16    destination hash (see §3)
18      1     context = 0x00
19      n     data    = Token(payload)  (GROUP, 80 bytes)   |   payload (PLAIN, 28 bytes)
```

Total: **99 bytes** (GROUP) or **47 bytes** (PLAIN) before RNode's radio
header. At 915 MHz / 125 kHz / SF8 / CR5 a GROUP beacon occupies about
0.3 s of airtime; at the default 60 s interval that is 0.5 % duty cycle.
The beacon goes through the same CSMA, contention-window and airtime-limit
logic as host traffic (it is inserted into the stock TX queue).

## 3. Destination hashes

- **PLAIN**: `RNS.Destination.hash(None, "nomad", "gps", "beacon")` =
  `8d3e512e406bc67da5cab55ee8ad1fcd` (constant, name hash only).
- **GROUP**: Reticulum binds an inbound GROUP destination to an identity
  (`RNS.Destination.__init__` appends one when none is given). So every
  party derives the *same* identity from the shared key:

  ```
  prv      = HKDF(length=64, derive_from=key, salt=b"nomad.gps.beacon", context=b"identity-v1")
  identity = RNS.Identity.from_bytes(prv)
  dest     = RNS.Destination(identity, IN, GROUP, "nomad", "gps", "beacon")
  dest.load_private_key(key)
  ```
  The destination hash is therefore key-specific. `rnodeconf --basestation-key`
  computes it on the host and stores it on the RNode next to the key
  (config sector `0xC0`), so the firmware never needs the Ed25519/X25519
  math. Different groups (different keys) have different destination
  hashes and cannot even attempt to decrypt each other's beacons.

## 4. Token (GROUP mode data field)

Reticulum `RNS.Cryptography.Token`, AES-256 mode:

```
key[0:32]  = HMAC-SHA256 signing key
key[32:64] = AES-256-CBC encryption key
data       = IV(16, random) || AES-256-CBC(PKCS7_16(payload)) || HMAC-SHA256(signing_key, IV || ciphertext)
```

For the 28-byte payload: 16 + 32 + 32 = **80 bytes**. The receiver verifies
the HMAC before decrypting (constant-time compare). Firmware side:
`basestation_codec.h` (`basestation_token_encrypt` / `basestation_token_decrypt`, Mbed TLS
2.28 as shipped in the ESP32 core). Host side: Reticulum's own `Token`.
The two were cross-checked byte-for-byte (`host/run_tests.sh`).

Security properties: confidentiality and integrity against anyone without
the key; any key holder can read *and forge* beacons; no forward secrecy;
the destination hash and packet length are visible metadata. The random IV
makes every beacon unique on air.

## 5. Payload (28 bytes, big-endian)

| Offset | Size | Field | Encoding |
|---|---|---|---|
| 0 | 1 | version | `0x01` |
| 1 | 1 | flags | bits1-0 fix (0 none, 2 = 2D, 3 = 3D); bit2 battery fields valid; bit3 external power / charging; bit4 host attached (USB, BLE or Wi-Fi); bit5 moving (> 1 km/h); bit6 **TEST** (diagnostic, never on air); bit7 reserved |
| 2 | 2 | node id | u16; `rnodeconf --basestation-node-id`, or bytes 14-15 of the RNode device hash (the same "RNode XXXX" shown on the OLED/BLE name) |
| 4 | 2 | sequence | u16, increments per transmitted beacon, random start at boot |
| 6 | 4 | UTC | u32 seconds since 1970 from the GNSS, 0 = unknown |
| 10 | 4 | latitude | i32 degrees × 1e7 (north positive) |
| 14 | 4 | longitude | i32 degrees × 1e7 (east positive) |
| 18 | 2 | altitude | i16 metres above MSL |
| 20 | 2 | speed | u16 cm/s (0.036 km/h resolution) |
| 22 | 1 | course | u8 degrees ÷ 2 (0–179) |
| 23 | 1 | satellites | u8 in use |
| 24 | 1 | HDOP | u8 × 10, capped at 25.5 |
| 25 | 1 | battery | u8 percent, `0xFF` unknown |
| 26 | 1 | battery voltage | u8: (mV − 2500) ÷ 10 → 2.50–5.04 V, `0xFF` unknown |
| 27 | 1 | interval | u8 beacon interval ÷ 10 s (receivers can expire stale nodes) |

Resolution: 1e-7° ≈ 1.1 cm; the L76K itself is good to a few metres.

## 6. Receiving

- **Stock Reticulum host** (Python): `host/basestation_receiver.py --key-file KEY`.
  Registers the GROUP destination, receives via any attached RNode (stock or
  BaseStation build), prints/CSV/GPX/JSON, optional LXMF forwarding.
- **BaseStation RNode without a host**: a receiving BaseStation build that holds
  the same key decodes beacons passively (`basestation_rx_peek`) and shows the last
  peer on its OLED "PEER" page and in `--basestation-status`. The packet is still
  forwarded to the host unchanged.
- **Reticulum de-duplication** does not apply to single-hop GROUP/PLAIN
  packets (verified); receivers de-duplicate by (node id, sequence).
- **Interface access codes**: an RNode interface configured with a
  `networkname`/`passphrase` drops beacons as IFAC violations (counter only).
  Not used in the current setup.

## 7. Versioning

Byte 0 of the payload is the version. Receivers must reject unknown
versions. The command IDs, EEPROM addresses and destination names are
listed in `BaseStation-PROTOCOL.md`.
