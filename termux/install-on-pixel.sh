#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
LAPTOP="${LAPTOP_SSH:-user@100.x.x.x}"
ZELLIJ_SESSION="${ZELLIJ_SESSION:-main}"

if [ "$LAPTOP" = "user@100.x.x.x" ]; then
  echo "Usage: LAPTOP_SSH=<user>@<tailscale-ip> [ZELLIJ_SESSION=main] $0" >&2
  exit 1
fi

echo "==> Installing Termux theme (palette + Nerd Font Mono)..."
mkdir -p "$HOME/.termux" "$HOME/.shortcuts" "$HOME/bin"
cp "$SRC_DIR/colors.properties" "$HOME/.termux/colors.properties"
cp "$SRC_DIR/termux.properties" "$HOME/.termux/termux.properties"
if [ -f "$SRC_DIR/font.ttf" ]; then
  cp "$SRC_DIR/font.ttf" "$HOME/.termux/font.ttf"
fi

echo "==> Installing Termux:Widget shortcuts for $LAPTOP..."

cat > "$HOME/.shortcuts/Zellij-Kimi.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
exec ssh -t ${LAPTOP} 'export PATH="\$HOME/.local/share/mise/shims:\$HOME/.local/bin:\$PATH"; exec zellij attach -c ${ZELLIJ_SESSION}'
EOF

cat > "$HOME/.shortcuts/Quick-Sidenote.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
JSON=\$(termux-dialog text -t "Quick Sidenote -> personal-db" -i "Drop a thought or link...")
CODE=\$(echo "\$JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("code",-1))')
TEXT=\$(echo "\$JSON" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("text","").strip())')
if [ "\$CODE" = "-1" ] && [ -n "\$TEXT" ]; then
  OUT=\$(printf '%s' "\$TEXT" | ssh ${LAPTOP} 'python3 ~/Projects/pixel-bridge/bin/add-sidenote.py')
  termux-toast -g top "\$OUT"
fi
EOF

cat > "$HOME/.shortcuts/Sync-Photos.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
AUTO="\${1:-}"
if [ "\$AUTO" = "--auto" ]; then
  # Only run automatically when charging AND on Wi-Fi
  BATT=\$(termux-battery-status 2>/dev/null || echo '{}')
  WIFI=\$(termux-wifi-connectioninfo 2>/dev/null || echo '{}')
  PLUGGED=\$(echo "\$BATT" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("plugged","UNPLUGGED"))')
  IP=\$(echo "\$WIFI" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("ip",""))')
  if [ "\$PLUGGED" = "UNPLUGGED" ] || [ -z "\$IP" ] || [ "\$IP" = "0.0.0.0" ]; then
    exit 0
  fi
fi
termux-toast -g top "Syncing Pixel photos to laptop..."
ssh ${LAPTOP} 'mkdir -p ~/Pictures/Pixel-Sync/DCIM'
rsync -av --progress --ignore-existing "\$HOME/storage/shared/DCIM/Camera/" "${LAPTOP}:~/Pictures/Pixel-Sync/DCIM/"
termux-toast -g top "Pixel photo sync complete!"
EOF

cat > "$HOME/bin/termux-url-opener" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
INPUT="\${1:-}"
if [ -n "\$INPUT" ]; then
  OUT=\$(printf '%s' "\$INPUT" | ssh ${LAPTOP} 'python3 ~/Projects/pixel-bridge/bin/add-sidenote.py')
  termux-toast -g top "Saved to personal-db: \$OUT"
fi
EOF

chmod +x "$HOME/.shortcuts/"*.sh "$HOME/bin/termux-url-opener"

echo "==> Installing rsync + python + zsh + starship (if missing)..."
pkg install -y rsync python zsh starship >/dev/null 2>&1 || true

termux-reload-settings || true
echo "==> Done! Add the Termux:Widget widget to your home screen, and try sharing any URL to Termux!"
