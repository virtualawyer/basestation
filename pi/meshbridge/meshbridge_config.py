#!/usr/bin/env python3
"""Turn mesh-api's stock config.json into the BaseStation's: no AI replies, no GitHub polling,
radio ports as the container sees them, and which networks are on.

    meshbridge_config.py <config.json> [--meshtastic on|off] [--meshcore on|off]
"""
import argparse
import json
import os
import sys


def apply(cfg: dict, meshtastic: bool | None = None, meshcore: bool | None = None) -> dict:
    cfg = dict(cfg)
    cfg.update({
        "serial_port": "/dev/ttyUSB0",              # /dev/meshradio0 on the host
        "use_wifi": False, "use_bluetooth": False, "use_mesh_interface": False,
        "ai_provider": "", "ai_command": "", "reply_in_channels": False, "reply_in_directs": False,
        "ai_respond_on_longfast": False, "respond_to_mqtt_messages": False,
        "ai_node_name": "BaseStation", "local_location_string": "@ BaseStation",
        "enable_twilio": False, "enable_smtp": False,
    })
    cfg["firmware"] = {**(cfg.get("firmware") or {}), "auto_check": False, "allow_flashing": False, "auto_update": False}
    cfg["mcp"] = {**(cfg.get("mcp") or {}), "enabled": False}
    mc = {**(cfg.get("meshcore") or {}), "connection_type": "serial", "serial_port": "/dev/ttyUSB1"}
    if meshtastic is not None:
        cfg["meshtastic_enabled"] = meshtastic
    if meshcore is not None:
        mc["enabled"] = meshcore
        if meshcore and not cfg.get("meshtastic_enabled"):
            mc["serial_port"] = "/dev/ttyUSB0"      # MeshCore-only: its board is the one radio
    cfg["meshcore"] = mc
    cfg["default_send_network"] = "auto"
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--meshtastic", choices=("on", "off"))
    ap.add_argument("--meshcore", choices=("on", "off"))
    a = ap.parse_args(argv)
    with open(a.path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    flag = lambda v: None if v is None else v == "on"
    out = apply(cfg, flag(a.meshtastic), flag(a.meshcore))
    tmp = a.path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    os.replace(tmp, a.path)
    print(f"mesh-api config: meshtastic {'on' if out.get('meshtastic_enabled') else 'off'}, "
          f"meshcore {'on' if out['meshcore'].get('enabled') else 'off'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
