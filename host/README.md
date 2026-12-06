# Host-side tools

| File | Purpose |
|---|---|
| `rnodeconf_basestation.py` | modified copy of `rnodeconf` from `rns` 1.5.4 (Reticulum License, see `LICENSE-Reticulum`) plus the `--basestation-*` options; the installed tool stays untouched. Diff: `rnodeconf-basestation.patch`. |
| `basestation_receiver.py` | Reticulum host receiver (print / `--csv` / `--gpx` / `--json` / `--lxmf-to`), `--gen-key` |
| `basestation_codec.py` | beacon codec, key → identity → GROUP destination derivation |
| `run_tests.sh` | builds `test_codec.c` against Mbed TLS 2.28 (`brew install mbedtls@2`) and runs `test_codec.py` + `test_receiver.py` |

```bash
alias rnc='python3 basestation/host/rnodeconf_basestation.py'   # path from where you cloned
rnc --basestation-gen-key nomad.key                    # no device needed
rnc <port> --basestation-key nomad.key                 # store key + GROUP destination
rnc <port> --basestation-key-clear
rnc <port> --basestation-gps on|off                    # device resets
rnc <port> --basestation-beacon on|off
rnc <port> --basestation-interval 60                   # 10-3600 s
rnc <port> --basestation-node-id 0x0001|auto
rnc <port> --basestation-plain on|off                  # unencrypted beacons, diagnostics only
rnc <port> --basestation-status
rnc <port> --basestation-diag [--basestation-key nomad.key]  # encoded beacon, nothing transmitted
rnc <port> --config                              # stock output + BaseStation lines

python3 basestation_receiver.py --key-file nomad.key [--csv t.csv] [--gpx t.gpx] [--json] [--allow-plain] [--lxmf-to <hash>]
```

Every stock `rnodeconf` option (`--info`, `-T`, `-N`, `--firmware-hash`,
`-U`, `--eeprom-backup`, `--extract`, …) works exactly as in the original.
LXMF forwarding needs `pip3 install lxmf` (not installed here).
