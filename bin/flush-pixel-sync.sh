#!/usr/bin/env bash
# Move staged Pixel 8a photos from ~/Pictures/Pixel-Sync/ to Backup Plus HDD when mounted.
set -euo pipefail

STAGE="$HOME/Pictures/Pixel-Sync"
[[ -d "$STAGE" ]] || exit 0
# Nothing to move if empty
[[ -n "$(find "$STAGE" -type f -print -quit 2>/dev/null)" ]] || exit 0

MOUNT_POINT="$(findmnt -rn -o TARGET -S /dev/disk/by-partuuid/856db607-0bbc-4bfd-9cea-acd050afe3db 2>/dev/null || true)"
[[ -n "$MOUNT_POINT" && -d "$MOUNT_POINT" ]] || exit 0

DEST="$MOUNT_POINT/Archive/Pixel-8a/Synced"
mkdir -p "$DEST"
rsync -a --remove-source-files "$STAGE/" "$DEST/"
find "$STAGE" -type d -empty -delete 2>/dev/null || true
