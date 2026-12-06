# BaseStation

An off-grid base station for a small community: Heltec V4 LoRa boards that send
encrypted GPS beacons, and a Raspberry Pi 4 that runs a Reticulum/LXMF node with
a map, messaging, roll call and SOS alerts, offline weather, an offline wiki,
books and maps, and a tablet control panel.

Full build guide: https://redcr.org/build-your-own-base-station/

## Folder map

| Folder | What |
|---|---|
| `firmware/` | RNode Firmware 1.86 (Mark Qvist, GPL-3.0) with the BaseStation beacon mode for the Heltec WiFi LoRa 32 V4. `make prep-esp32`, `make firmware-heltec32_v4_basestation`, `make upload-heltec32_v4_basestation PORT=<port>`. |
| `host/` | Computer-side tools: `rnodeconf_basestation.py` (rnodeconf with the `--basestation-*` options), the beacon receiver and codec, and their tests (`sh host/run_tests.sh`). |
| `pi/` | Everything for the Raspberry Pi: `flash-sd.sh` (builds a ready SD card), first-boot provisioning, the console, weather, backup/restore, safety, pages, TAK, uplink, captive portal and Meshtastic bridge add-ons. Start with `pi/README.md`. |
| `docs/` | Beacon format and protocol, button use, configuration, build/flash/rollback, test procedure. |
| `keys/` | Where your own secrets go (git-ignored). Start from `keys/pi-secrets.env.example`; see `keys/README.md`. |

The Pi image also needs two sibling repos, checked out next to this one:
`mesher` (the Reticulum dashboard/API, built as a wheel) and `meshpi` (the
offline library stack, built as a bundle):

```
basestation/   mesher/   meshpi/        # all three in one folder
(cd mesher && python3 -m pip wheel . -w dist --no-deps)
(cd meshpi && tools/publish.sh --build-only)
cp basestation/keys/pi-secrets.env.example basestation/keys/pi-secrets.env   # then edit it
python3 basestation/host/rnodeconf_basestation.py --basestation-gen-key basestation/keys/nomad.key
bash basestation/pi/flash-sd.sh <raspios-trixie-arm64-lite.img.xz> <diskN>  # macOS: uses hdiutil/diskutil
```

## Radio

Defaults are 915 MHz, 250 kHz, SF 9, CR 5 (the Ratspeak "Americas / Medium
Fast" preset). 915 MHz is the ISM band in the Americas; set a frequency that is
legal where you operate.

## What is not in this repo

Development logs, verification records, field-kit notes, a stock-firmware
baseline checksum list and the full firmware diff were left out: they record one
particular build and contain details of that installation. The firmware diff
can be recreated against upstream commit d39339f. No keys, backups or field logs
are included.

## License

Two licences apply, by folder:

- `firmware/` is a modified copy of the RNode Firmware and stays under the
  **GNU GPL version 3** (`firmware/LICENSE`, unchanged; see `firmware/NOTICE`).
- `host/rnodeconf_basestation.py` is a modified copy of Reticulum's `rnodeconf`
  and keeps **Mark Qvist's Reticulum License** (`host/LICENSE-Reticulum`).
- Everything else (the rest of `host/`, `pi/`, `docs/`, `keys/` and the
  top-level files) is under the **Reticulum License**, Copyright (c) 2026
  BaseStation contributors (`LICENSE`).

The Reticulum License is a permissive MIT-style licence with two extra
conditions: the software may not be used in any system meant to harm people,
and it may not be used, directly or indirectly, to build AI, machine-learning or
language-model training datasets. Because of those use restrictions it is **not
an OSI-approved open-source licence**. Read `LICENSE` before you reuse the code.
