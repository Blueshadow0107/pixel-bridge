#!/usr/bin/env bash
# Query Pixel 8a status over KDE Connect D-Bus, or ring the phone (--ring).
set -euo pipefail

DEV_ID="0af3bf8db6b84b5d816939e56cd7d30f"
OBJ="/modules/kdeconnect/devices/$DEV_ID"

if [[ "${1:-}" == "--ring" ]]; then
    kdeconnect-cli -d "$DEV_ID" --ring
    exit 0
fi

python3 - <<EOF
import json, subprocess

def gdbus(path, iface, prop):
    r = subprocess.run(
        ["gdbus", "call", "--session", "--dest", "org.kde.kdeconnect",
         "--object-path", path, "--method", "org.freedesktop.DBus.Properties.Get",
         iface, prop],
        capture_output=True, text=True, timeout=3
    )
    return r.stdout.strip() if r.returncode == 0 else ""

reach = "true" in gdbus("$OBJ", "org.kde.kdeconnect.device", "isReachable").lower()
charge_raw = gdbus("$OBJ/battery", "org.kde.kdeconnect.device.battery", "charge")
chg_raw = gdbus("$OBJ/battery", "org.kde.kdeconnect.device.battery", "isCharging")

import re
m = re.search(r"-?\d+", charge_raw)
charge = int(m.group(0)) if m else -1
charging = "true" in chg_raw.lower()

print(json.dumps({
    "name": "Pixel 8a",
    "reachable": reach,
    "battery": charge,
    "charging": charging,
}))
EOF
