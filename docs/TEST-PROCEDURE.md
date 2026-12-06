# Test procedure

Boards: **M** = modified Heltec V4 (BaseStation build), **S** = stock
reference Heltec V4 (never flashed, never reconfigured). Host: a computer with
`rns` 1.5.4, Reticulum config in `~/.reticulum`.
`rnc` = `python3 basestation/host/rnodeconf_basestation.py`.

Record results in your own test log.

## 0. Before flashing anything

- [ ] `rnodeconf <S> --info` and `rnodeconf <M> --info`: both report 1.86,
      915 MHz / 125 kHz / SF8 / CR5 / 22 dBm config, device verified.
- [ ] `rnodeconf <M> --eeprom-backup` and `rnodeconf <M> --extract`.
- [ ] Baseline: `rnsd -v` with both interfaces, `rnstatus`, send a Sideband
      message M ↔ S. Note RSSI/SNR.

## 1. Stock behaviour with the BaseStation build (Phase 2 gate)

Flash M (`BUILD-FLASH-ROLLBACK.md`), BaseStation still off.

- [ ] `rnodeconf <M> --info` shows 1.86 and a *locally* trusted firmware
      hash (community build), radio config unchanged.
- [ ] `rnc <M> --config` ends with `BaseStation GNSS mode : Disabled`.
- [ ] OLED identical to before (no marker, 3 rotating pages).
- [ ] `rnstatus`: M online; Sideband message M ↔ S both directions.
- [ ] Button: single click toggles BLE (immediately), 1 s hold sleeps,
      wake on press.
- [ ] `rnpath`/`rnprobe` to S's LXMF destination works as before.

## 2. GNSS (Phase 2)

- [ ] `rnc <M> --basestation-gps on` → reset; marker appears; `--basestation-status`
      shows `GNSS module: present (L76K)` within 15 s and `NMEA sentences`
      rising ≈ 3/s.
- [ ] Outdoors: `Fix: 2D/3D`, sats ≥ 4, position matches the phone within
      ~10 m; OLED position page; UTC correct.
- [ ] Module unplugged: `absent` after ~12 s, marker X, socket unpowered;
      re-probe after 60 s; plug in → `present`.
- [ ] Repeat 1.4 (Reticulum traffic) with GNSS running.

## 3. Configuration, button, persistence (Phase 3)

- [ ] `--basestation-beacon on|off`, `--basestation-interval 30`, `--basestation-node-id
      0x0001`, `--basestation-plain on|off` each echo the new value and appear in
      `--config` and `--basestation-status`.
- [ ] Double-click: beaconing toggles, LED blinks (2 = on, 1 = off), status
      page shows `BCN …`/`BEACON OFF`; `--basestation-status` agrees.
- [ ] Single click still toggles BLE (with a ~0.35 s delay); a double-click
      does **not** toggle BLE; hold 1 s still sleeps.
- [ ] Power-cycle four times: BaseStation off / on, beacon off / on. Every
      state persists. `--basestation-gps off` restores the stock display and
      immediate single click.

## 4. Beacon format without transmitting (Phase 4)

- [ ] `rnc --basestation-gen-key ~/nomad.key`; `rnc <M> --basestation-key ~/nomad.key`
      → "Beacon key stored"; `--config` shows key Set.
- [ ] `rnc <M> --basestation-diag --basestation-key ~/nomad.key` with no fix: mode
      GROUP, decoded payload flagged TEST, `Host-side decrypt: OK,
      identical`. Packet 99 bytes, flags 0x04, dest = the hash printed when
      the key was stored.
- [ ] Same with a fix: real position in the payload, no TEST flag.
- [ ] `--basestation-key-clear` then `--basestation-diag`: mode "no key stored and
      plain mode off"; `--basestation-status` shows `last skip: no key` once
      beaconing is on. Beacons sent stays 0 (verify with S + receiver: nothing).
- [ ] `--basestation-plain on`, `--basestation-diag`: mode PLAIN, 47 bytes, flags 0x08.
      Then `--basestation-plain off` and re-store the key.

## 5. Receiving (Phase 5)

Host receiver on the computer with S attached (M standalone or on a second
host):

```bash
python3 basestation/host/basestation_receiver.py --key-file ~/nomad.key --csv track.csv -v
```

- [ ] M in TNC mode (`rnc <M> -T --freq 915000000 --bw 250000 --txp 22 --sf 9 --cr 5`),
      beacon on, outdoors with a fix: one line per interval with RSSI/SNR,
      sequence increments by 1, `--basestation-status` on M shows `Beacons sent`
      rising and `last skip: none`.
- [ ] Wrong key on the receiver: nothing printed, no errors in `rnsd`.
- [ ] `--allow-plain` only prints PLAIN beacons when M is in plain mode.
- [ ] Second BaseStation build with the same key (if a third board exists):
      its PEER page shows M. Otherwise skip.
- [ ] Optional: `pip3 install lxmf`, then `--lxmf-to <Sideband address>`;
      Sideband on the phone receives a text message with the position.

## 6. Interoperability (Phase 6)

Radio parameters must stay 915000000 / 125000 / 22 / 8 / 5 everywhere.

| # | Test | Pass criterion |
|---|---|---|
| 6.1 | modified → stock | Sideband message from M's host to S's host |
| 6.2 | stock → modified | reverse direction |
| 6.3 | USB RNode | M over USB in `rnsd`, `rnstatus` online, 6.1/6.2 |
| 6.4 | Wi-Fi RNode | M in Wi-Fi mode (`rnodeconf -w …`, existing "BaseStation RNode" tcp interface), same |
| 6.5 | Sideband | messages both ways, delivery proofs arrive |
| 6.6 | path discovery | `rnpath -r <dest>` from each side succeeds |
| 6.7 | ordinary traffic while beaconing | M beacon on at 30 s; send 20 messages over 5 min; all delivered; `rnstatus` shows no errors; beacon count rises |
| 6.8 | beaconing while traffic active | start a file transfer (`rncp`) M ↔ S, beacons keep arriving at the receiver during the transfer (some may be delayed by CSMA, none lost outright) |
| 6.9 | stock host ignores beacons | `rnsd -vvv` on S's host without the receiver: no errors, beacons invisible except as RX counters |
| 6.10 | Ratspeak (if used) | Ratspeak connected to M or S keeps messaging; no log complaints while beacons arrive |
| 6.11 | rollback | `rnodeconf <M> -u -U --fw-version 1.86`, repeat §0 baseline |

## 7. Power (optional, USB power meter)

- [ ] BaseStation off vs on (GNSS tracking): expect ≈ +29 mA.
- [ ] Beacon on, interval 300 s: GNSS standby between beacons (`--basestation-status`
      shows `standby`, current drops), wakes 30 s before each beacon.
