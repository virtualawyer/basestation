# keys/

Your node's secrets live here. Everything in this folder except this README,
`.gitignore` and `pi-secrets.env.example` is ignored by git: never commit it.

| File | What | How to make it |
|---|---|---|
| `pi-secrets.env` | Pi admin login, Mesher API key, console and admin Wi-Fi passwords, optional SSH key and timezone (read by `pi/flash-sd.sh`) | `cp keys/pi-secrets.env.example keys/pi-secrets.env`, then replace every `change-me` |
| `nomad.key` | 64-byte beacon key shared by every board and receiver of one group (GROUP destination) | `python3 host/rnodeconf_basestation.py --basestation-gen-key keys/nomad.key` |
| `basestation-backup.agekey` | age private key that opens the Pi's encrypted backups; only its public half goes on the Pi (`pi/backup/backup-recipient.txt`) | `age-keygen -o keys/basestation-backup.agekey`, then put the `age1...` public key line into `pi/backup/backup-recipient.txt` |

Keep an offline copy of `nomad.key` and `basestation-backup.agekey` (paper or a
password manager): without the age key no backup can be opened, and without
`nomad.key` new boards cannot join the beacon group.
