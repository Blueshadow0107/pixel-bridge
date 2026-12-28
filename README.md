# pixel-bridge

Lightweight, Tailscale-native Pixel 8a ↔ Hyprland/Caelestia companion suite: a mobile-first **Pocket Hub PWA**, Termux rice/widgets, KDE Connect helpers, and a thermostat-controlled Hand Warmer.

## Components

- **Pocket Hub PWA (`hub.py`, default `:5124`):**
  - Mobile-first web hub over Tailscale with PWA icons.
  - Live laptop stats, Bedside media & volume controls, 2-way clipboard sync, file upload/download (`~/Downloads`), pinnable `service-panel` toggles.
  - `ttyd` zsh + Zellij terminal, Antigravity `/remote-control` session links, and direct Kimi Zellij pane messaging.
  - **Hand Warmer (`termux/Hand-Warmer.sh`):** thermostat-controlled Collatz / 2D Heat Equation compute toggle.
- **Core sync:** KDE Connect (`kdeconnectd.service`) over Tailscale (`clipboard`, `file drop`, `battery`, `ring`).
- **Termux rice & widgets (`termux/`):**
  - Purple palette (`colors.properties`), extra keys (`termux.properties`), and `install-on-pixel.sh` installer.
  - `Termux:Widget` shortcuts: `Zellij-Kimi.sh`, `Quick-Sidenote.sh`, `Sync-Photos.sh`, plus Android Share Sheet (`termux-url-opener`).
- **Laptop helpers (`bin/`):**
  - `send-to-pixel` & `nautilus-send-to-pixel.sh` — send files/URLs/text from CLI or Nautilus right-click menu.
  - `pixel-status.sh` — query battery/status or ring phone over KDE Connect D-Bus.
  - `add-sidenote.py` — write captured sidenotes into `personal-db`.
  - `flush-pixel-sync.sh` — move staged `~/Pictures/Pixel-Sync/` to external backup HDD.

## Configuration

Create a local `.env` (gitignored) next to `hub.py` or export these env vars:

```bash
PIXEL_HUB_PORT=5124
PIXEL_TS_IP=100.x.x.x        # Pixel Tailscale IP (Termux SSH on :8022)
ZELLIJ_SESSION=main          # Desktop Zellij session name
AGY_ACCOUNT_INDEX=0          # Optional Antigravity /u/<idx>/r/... index
# PIXEL_HUB_HOST_LABEL=Laptop
```

On the phone (Termux):

```bash
LAPTOP_SSH=<user>@<laptop-tailscale-ip> ZELLIJ_SESSION=main bash termux/install-on-pixel.sh
```
