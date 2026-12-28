#!/usr/bin/env bash
# Nautilus script: Right-click -> Scripts -> Send to Pixel 8a
set -euo pipefail

SEND="$HOME/.local/bin/send-to-pixel"
count=0

while IFS= read -r path; do
    [ -n "$path" ] || continue
    "$SEND" "$path" >/dev/null 2>&1 && count=$((count + 1))
done <<< "${NAUTILUS_SCRIPT_SELECTED_FILE_PATHS:-}"

if [ "$count" -gt 0 ] && command -v notify-send >/dev/null 2>&1; then
    notify-send -a "Pixel Bridge" -t 2500 "Sent to Pixel 8a" "$count file(s) beamed via KDE Connect"
fi
