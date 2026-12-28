#!/usr/bin/env python3
"""Pixel Pocket Hub — Mobile-first PWA backend for Pixel 8a <-> Hyprland/Caelestia."""

from __future__ import annotations

import glob
import io
import json
import mimetypes
import os
import re
import socket
import subprocess
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

# Load optional local .env (gitignored) without external deps
_env_file = Path(__file__).resolve().parent / ".env"
if _env_file.is_file():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

PORT = int(os.environ.get("PIXEL_HUB_PORT", "5124"))
HOME = Path.home()
DOWNLOADS = HOME / "Downloads"
PIXEL_TS_IP = os.environ.get("PIXEL_TS_IP", "")
PIXEL_SSH = ["ssh", "-p", "8022", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", PIXEL_TS_IP] if PIXEL_TS_IP else []
ZELLIJ_SESSION = os.environ.get("ZELLIJ_SESSION", "main")
SERVICE_PANEL = HOME / ".local/bin/service-panel"
AGY_LOG_DIR = HOME / ".gemini/antigravity-cli/log"
AGY_ACCOUNT_INDEX = os.environ.get("AGY_ACCOUNT_INDEX", "0")
ADD_SIDENOTE = HOME / "Projects/pixel-bridge/bin/add-sidenote.py"
SAY_SH = HOME / "tools/say.sh"

UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
RE_WORKSPACE = re.compile(r"workspaceDirs=\[([^\]]+)\]")
RE_CONV = re.compile(rf"(?:Streaming conversation|Created conversation|GetConversationDetail: found conversation) ({UUID_RE})")
RE_PROJECT = re.compile(r"(?:Backend project ID updated dynamically to:|Conversation using project ID:)\s+(\S+)")
RE_CONNECTED = re.compile(rf"\[remote-control-({UUID_RE}(?:-v\d+)?)\]\s+Connection status:\s+Connected")
RE_TOGGLE_OFF = re.compile(r"\[RemoteControl\]\s+Session toggle set to false")


def run_cmd(cmd: list[str], timeout: int = 6, stdin_text: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:
        return 1, str(e)


def get_laptop_stats() -> dict[str, Any]:
    # Battery
    batt = -1
    batt_status = ""
    for p in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        try:
            batt = int(Path(p, "capacity").read_text().strip())
            batt_status = Path(p, "status").read_text().strip()
            break
        except Exception:
            pass

    # RAM
    ram_pct = 0
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            mem[k] = int(v.strip().split()[0])
        ram_pct = round((1 - mem["MemAvailable"] / mem["MemTotal"]) * 100)
    except Exception:
        pass

    # CPU load (1m / ncpu)
    cpu_pct = 0
    try:
        load1 = os.getloadavg()[0]
        ncpu = os.cpu_count() or 1
        cpu_pct = min(100, round((load1 / ncpu) * 100))
    except Exception:
        pass

    # GPU
    gpu_str = "n/a"
    rc, out = run_cmd(["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"], 3)
    if rc == 0 and "," in out:
        u, t = [x.strip() for x in out.splitlines()[0].split(",")[:2]]
        gpu_str = f"{u}% · {t}°C"

    # Backup Plus HDD + Root SSD
    hdd_str = "unmounted"
    rc, mp = run_cmd(["findmnt", "-rn", "-o", "TARGET", "-S", "/dev/disk/by-partuuid/856db607-0bbc-4bfd-9cea-acd050afe3db"], 2)
    if rc == 0 and mp:
        mp_clean = mp.splitlines()[0].replace("\\x20", " ")
        try:
            st = os.statvfs(mp_clean)
            free_tb = (st.f_bavail * st.f_frsize) / 1e12
            hdd_str = f"{free_tb:.1f}T free"
        except OSError:
            hdd_str = "mounted"

    ssd_str = "n/a"
    try:
        st_root = os.statvfs(str(HOME))
        free_gb = (st_root.f_bavail * st_root.f_frsize) / 1e9
        ssd_str = f"{free_gb:.0f}G free"
    except OSError:
        pass

    host_label = os.environ.get("PIXEL_HUB_HOST_LABEL") or socket.gethostname().replace("cyanidepopcorn-", "")
    return {
        "host": host_label,
        "battery": batt,
        "battery_status": batt_status,
        "stats": [
            {"label": "COMPUTE", "line1": f"CPU {cpu_pct}% · RAM {ram_pct}%", "line2": f"GPU {gpu_str}"},
            {"label": "STORAGE", "line1": f"HDD {hdd_str}", "line2": f"SSD {ssd_str}"},
        ],
    }


def get_agy_sessions() -> list[dict[str, str]]:
    sessions: list[dict[str, str]] = []
    if not AGY_LOG_DIR.is_dir():
        return sessions
    now = time.time()
    logs = sorted(AGY_LOG_DIR.glob("cli-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    seen: set[str] = set()
    for lp in logs[:12]:
        try:
            if now - lp.stat().st_mtime > 24 * 3600:
                continue
            txt = lp.read_text(errors="ignore")
        except Exception:
            continue
        inst = None
        ws = "~"
        conv = None
        proj = None
        for line in txt.splitlines():
            if m := RE_WORKSPACE.search(line):
                first = m.group(1).split()[0]
                home_s = str(HOME)
                ws = "~" if first == home_s else ("~" + first[len(home_s):] if first.startswith(home_s + "/") else first)
            if m := RE_CONV.search(line):
                conv = m.group(1)
            if m := RE_PROJECT.search(line):
                proj = m.group(1)
            if m := RE_CONNECTED.search(line):
                inst = m.group(1)
            if RE_TOGGLE_OFF.search(line):
                inst = None
        if inst and inst not in seen:
            seen.add(inst)
            prefix = f"/u/{AGY_ACCOUNT_INDEX}" if AGY_ACCOUNT_INDEX else ""
            url = f"https://antigravity.google.com{prefix}/r/{inst}"
            if conv:
                pval = f"c/{conv}" + (f"?project={proj}" if proj else "")
                url += f"?p={urllib.parse.quote(pval, safe='')}"
            sessions.append({"workspace": ws, "url": url, "instance": inst[:8]})
    return sessions


def get_kimi_panes() -> list[dict[str, str]]:
    zellij = str(HOME / ".local/share/mise/shims/zellij")
    if not os.path.exists(zellij):
        zellij = "zellij"
    rc, out = run_cmd([zellij, "--session", ZELLIJ_SESSION, "action", "list-panes", "--all"], 4)
    if rc != 0:
        return []
    panes = []
    for line in out.splitlines()[1:]:
        if "kimi" in line.lower():
            parts = line.split()
            if parts:
                panes.append({"id": parts[0], "summary": " ".join(parts[1:])[:70]})
    return panes


def send_kimi(pane_id: str, prompt: str) -> tuple[bool, str]:
    zellij = str(HOME / ".local/share/mise/shims/zellij")
    if not os.path.exists(zellij):
        zellij = "zellij"
    wrapped = f"[from Pocket Hub — reply via ~/tools/tg-msg.sh] {prompt}"
    rc1, o1 = run_cmd([zellij, "--session", ZELLIJ_SESSION, "action", "write-chars", "--pane-id", pane_id, wrapped], 5)
    if rc1 != 0:
        return False, o1
    time.sleep(0.4)
    rc2, o2 = run_cmd([zellij, "--session", ZELLIJ_SESSION, "action", "send-keys", "--pane-id", pane_id, "Enter"], 5)
    return rc2 == 0, o2 if rc2 != 0 else f"Sent to pane {pane_id}"


def get_services() -> list[dict[str, Any]]:
    if not SERVICE_PANEL.exists():
        return []
    rc, out = run_cmd([str(SERVICE_PANEL), "tiles"], 8)
    if rc != 0:
        return []
    try:
        tiles = json.loads(out)
        return [t for t in tiles if t.get("id") != "pixel" and not t.get("hidden")]
    except Exception:
        return []


def get_recent_downloads() -> list[dict[str, Any]]:
    if not DOWNLOADS.is_dir():
        return []
    items = []
    for p in DOWNLOADS.iterdir():
        if p.is_file() and not p.name.startswith("."):
            try:
                st = p.stat()
                items.append({"name": p.name, "size": st.st_size, "mtime": int(st.st_mtime)})
            except OSError:
                pass
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items[:12]


def get_media() -> dict[str, Any]:
    vol = 50
    muted = False
    rc, out = run_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], 2)
    if rc == 0:
        if "MUTED" in out:
            muted = True
        m = re.search(r"([0-9]+\.[0-9]+)", out)
        if m:
            vol = min(150, round(float(m.group(1)) * 100))
    status = "Stopped"
    title = ""
    rc2, out2 = run_cmd(["playerctl", "metadata", "--format", "{{status}}|||{{title}}"], 2)
    if rc2 == 0 and "|||" in out2:
        status, title = out2.split("|||", 1)
    return {"volume": vol, "muted": muted, "status": status.strip(), "title": title.strip()[:60]}


def get_clipboard() -> str:
    rc, out = run_cmd(["wl-paste", "--no-newline"], 2)
    return out[:400] if rc == 0 else ""


def get_pixel_gadgets() -> dict[str, Any]:
    if not PIXEL_SSH:
        return {"running": False, "temp": None, "battery": None}
    rc, out = run_cmd(PIXEL_SSH + ["~/.shortcuts/Hand-Warmer.sh status"], 5)
    if rc == 0:
        try:
            return json.loads(out.splitlines()[-1])
        except Exception:
            pass
    return {"running": False, "temp": None, "battery": None}


def make_icon_png(size: int) -> bytes:
    """Render a crisp Pocket Hub PWA app icon."""
    im = Image.new("RGBA", (size, size), (19, 17, 23, 255))
    d = ImageDraw.Draw(im)
    pad = int(size * 0.08)
    r = int(size * 0.24)
    d.rounded_rectangle([pad, pad, size - pad, size - pad], radius=r, fill=(32, 27, 42, 255), outline=(65, 57, 79, 255), width=max(2, size // 64))
    # Minimal geometric bridge / bento glyph in lavender
    c = (200, 179, 255, 255)
    m = int(size * 0.26)
    g = int(size * 0.06)
    mid = size // 2
    d.rounded_rectangle([m, m, mid - g // 2, size - m], radius=size // 16, fill=c)
    d.rounded_rectangle([mid + g // 2, m, size - m, mid - g // 2], radius=size // 16, fill=(132, 114, 180, 255))
    d.rounded_rectangle([mid + g // 2, mid + g // 2, size - m, size - m], radius=size // 16, fill=(107, 229, 189, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


ICON_192 = make_icon_png(192)
ICON_512 = make_icon_png(512)

MANIFEST_JSON = json.dumps(
    {
        "name": "Pixel Pocket Hub",
        "short_name": "Pocket Hub",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#131117",
        "theme_color": "#131117",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
        "share_target": {
            "action": "/share",
            "method": "GET",
            "params": {"title": "title", "text": "text", "url": "url"},
        },
    }
)

SW_JS = """
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
"""

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#131117">
<link rel="manifest" href="/manifest.json">
<link rel="icon" type="image/png" sizes="192x192" href="/icon-192.png">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>Pocket Hub</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root {
  --bg: #131117;
  --surface: #1b1822;
  --surface-2: #24202d;
  --border: #2e2938;
  --border-strong: #41394f;
  --text: #f0ecf7;
  --text-dim: #9e96ae;
  --text-muted: #6f687d;
  --accent: #c8b3ff;
  --accent-fg: #1c1133;
  --accent-soft: rgba(200, 179, 255, 0.16);
  --good: #6be5bd;
  --hot: #ff6b35;
}
body[data-accent="orange"] {
  --bg: #141312; --surface: #1d1b19; --surface-2: #262320;
  --border: #312d29; --border-strong: #463f39;
  --text: #f2efe9; --text-dim: #a39d94; --text-muted: #706b63;
  --accent: #ff6b35; --accent-fg: #180c06; --accent-soft: rgba(255,107,53,0.18);
}
body[data-accent="mint"] {
  --bg: #101514; --surface: #171f1d; --surface-2: #1f2a27;
  --border: #273532; --border-strong: #374a45;
  --text: #ebf5f1; --text-dim: #93aba3; --text-muted: #637871;
  --accent: #6be5bd; --accent-fg: #08241b; --accent-soft: rgba(107,229,189,0.16);
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body {
  margin: 0; padding: 0;
  height: 100dvh; width: 100vw; overflow: hidden;
  background: var(--bg); color: var(--text);
  font-family: "DM Sans", system-ui, sans-serif;
  -webkit-font-smoothing: antialiased;
}
.mono { font-family: "IBM Plex Mono", monospace; font-variant-numeric: tabular-nums; }
svg.ic { width: 18px; height: 18px; stroke: currentColor; fill: none; stroke-width: 1.75; stroke-linecap: round; stroke-linejoin: round; flex-shrink: 0; }
svg.ic-sm { width: 14px; height: 14px; }
svg.ic-lg { width: 20px; height: 20px; }
button { font: inherit; cursor: pointer; }

.shell {
  max-width: 480px; margin: 0 auto;
  height: 100dvh; display: flex; flex-direction: column;
  background: var(--bg);
}

/* Editorial Header: fixed laptop pill top-left above title, laptop-only stat cycler top-right */
.head {
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--border);
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  flex-shrink: 0;
}
.head-l { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
.host-pill {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 11px; color: var(--text-dim);
  padding: 0; letter-spacing: 0.01em;
}
.head h1 { margin: 0; font-size: 21px; font-weight: 700; letter-spacing: -0.03em; line-height: 1.05; }
.led { width: 7px; height: 7px; border-radius: 50%; background: var(--good); display: inline-block; flex-shrink: 0; }
.led.off { background: var(--text-muted); }
.led.warn { background: #f5b851; animation: led-pulse 1.4s ease-in-out infinite; }
.led.hot { background: var(--hot); }
@keyframes led-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }

.stat-btn {
  background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
  padding: 6px 11px; text-align: right; color: var(--text);
  display: flex; flex-direction: column; align-items: flex-end; gap: 2px;
  width: fit-content; transition: width 160ms ease;
}
.stat-btn:active { background: var(--surface-2); }
.stat-l1 { font-size: 11.5px; font-weight: 600; color: var(--text); white-space: nowrap; }
.stat-l2 { font-size: 10.5px; color: var(--text-dim); white-space: nowrap; }

/* Main area: Left separated-pill rail + scrolling content */
.mid { flex: 1; min-height: 0; display: flex; overflow: hidden; }
.rail {
  width: 62px; flex-shrink: 0;
  background: var(--bg);
  border-right: 1px solid var(--border);
  display: flex; flex-direction: column; align-items: center;
  padding: 12px 8px; gap: 10px;
}
.rail-btn {
  width: 44px; height: 44px; border-radius: 15px;
  background: var(--surface); border: 1px solid var(--border);
  color: var(--text-dim);
  display: grid; place-items: center; position: relative;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}
.rail-btn:hover { background: var(--surface-2); color: var(--text); }
.rail-btn.active {
  background: var(--accent-soft); color: var(--accent); border-color: var(--accent);
}
.rail-pip {
  position: absolute; top: 6px; right: 6px;
  width: 6px; height: 6px; border-radius: 50%; background: var(--good); display: none;
}
.rail-pip.show { display: block; }
.rail-div { width: 24px; height: 1px; background: var(--border-strong); margin: 2px 0; }
.rail-spacer { flex: 1; }
.rail-temp {
  font-size: 10px; color: var(--text-dim);
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 10px; padding: 5px 6px; text-align: center; width: 44px;
}
.rail-temp.hot { border-color: var(--hot); color: #ffb99e; }

.content {
  flex: 1; min-width: 0; overflow-y: auto; scrollbar-width: none;
  padding: 14px 14px 16px; display: flex; flex-direction: column; gap: 12px;
}
.content::-webkit-scrollbar { display: none; }

/* Bento + Tactile Buttons */
.bento { display: grid; grid-template-columns: 1.18fr 1fr; gap: 9px; }
.hero-pad {
  background: var(--accent); color: var(--accent-fg);
  border: none; border-radius: 18px; padding: 14px;
  display: flex; flex-direction: column; justify-content: space-between;
  min-height: 112px; text-align: left; text-decoration: none;
}
.hero-top { display: flex; justify-content: space-between; align-items: center; width: 100%; }
.hero-title { font-size: 16px; font-weight: 700; letter-spacing: -0.02em; margin-top: 12px; }
.hero-sub { font-size: 11px; opacity: 0.8; margin-top: 2px; }
.bento-stack { display: flex; flex-direction: column; gap: 9px; }
.sub-pad {
  flex: 1; background: var(--surface); color: var(--text);
  border: 1px solid var(--border); border-radius: 15px; padding: 10px 12px;
  display: flex; flex-direction: column; justify-content: space-between; text-align: left;
}
.sub-row { display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; font-weight: 600; }
.sub-meta { font-size: 10.5px; color: var(--text-dim); margin-top: 2px; }

.sec-bar {
  display: flex; justify-content: space-between; align-items: baseline;
  padding-top: 6px; border-top: 1px solid var(--border);
  font-size: 12px; font-weight: 600; color: var(--text-dim);
}
.sec-bar .m { font-weight: 400; font-size: 11px; color: var(--text-muted); }

.sw-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.sw {
  background: var(--surface); border: 1px solid var(--border); border-radius: 13px;
  padding: 11px 12px; color: var(--text-dim);
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  font-size: 12px; font-weight: 500; text-align: left;
}
.sw.on { background: var(--surface-2); border-color: var(--border-strong); color: var(--text); }
.sw.starting { background: var(--surface-2); border-color: rgba(245,184,81,0.45); color: var(--text); }
.sw.hot { border-color: var(--hot); background: rgba(255,107,53,0.16); color: #ffc2ab; }
.sw-label { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.bed-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 7px; }
.bed-btn {
  background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
  padding: 10px 6px; color: var(--text-dim); font-size: 11.5px; font-weight: 500;
  display: flex; align-items: center; justify-content: center; gap: 5px;
}
.media-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
  padding: 10px 12px; display: flex; flex-direction: column; gap: 9px;
}
.media-top {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  font-size: 12px; color: var(--text);
}
.media-top span.trunc { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.media-ctrls { display: flex; align-items: center; gap: 6px; }
.m-btn {
  width: 34px; height: 32px; border-radius: 9px;
  background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
  display: grid; place-items: center; flex-shrink: 0;
}
.m-btn.play { background: var(--accent); color: var(--accent-fg); border-color: var(--accent); }
.vol-wrap { flex: 1; display: flex; align-items: center; gap: 7px; margin-left: 4px; }
.vol-wrap input[type="range"] { flex: 1; accent-color: var(--accent); margin: 0; min-width: 0; }
.list-row {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 10px 12px; border-radius: 13px;
  background: var(--surface); border: 1px solid var(--border);
  color: var(--text); font-size: 12.5px; width: 100%; text-align: left; text-decoration: none;
}
.list-row span.trunc { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.prompt-box {
  display: flex; gap: 6px; background: var(--surface); border: 1px solid var(--border);
  border-radius: 13px; padding: 6px 6px 6px 12px;
}
.prompt-box input { flex: 1; background: none; border: none; outline: none; color: var(--text); font-size: 12.5px; min-width: 0; }
.prompt-box button {
  background: var(--accent); color: var(--accent-fg); border: none; border-radius: 9px;
  padding: 7px 12px; font-size: 11.5px; font-weight: 700;
}
.term-wrap {
  flex: 1; display: flex; flex-direction: column; gap: 8px; min-height: 0; height: 100%;
}
.term-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-shrink: 0;
}
.term-bar .tb-l { display: flex; gap: 6px; }
.term-btn {
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 6px 10px; color: var(--text-dim); font-size: 11.5px; font-weight: 500;
  text-decoration: none; display: inline-flex; align-items: center; gap: 5px;
}
.term-btn:hover { background: var(--surface-2); color: var(--text); }
.term-btn.accent { border-color: var(--accent); color: var(--accent); }
.term-frame {
  flex: 1; width: 100%; min-height: 360px;
  border: 1px solid var(--border); border-radius: 14px;
  background: #131117;
}
.swatches { display: flex; gap: 10px; align-items: center; }
.sw-dot { width: 24px; height: 24px; border-radius: 50%; border: 2px solid transparent; }
.sw-dot.active { border-color: #fff; }

/* Bottom Thumb-Reach Sidenote Dock */
.dock {
  padding: 10px 14px calc(12px + env(safe-area-inset-bottom));
  border-top: 1px solid var(--border); background: var(--bg); flex-shrink: 0;
}
.dock-pill {
  display: flex; align-items: center; gap: 8px;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 999px; padding: 5px 5px 5px 15px;
}
.dock-pill:focus-within { border-color: var(--accent); }
.dock-pill input { flex: 1; background: none; border: none; outline: none; color: var(--text); font-size: 13px; min-width: 0; }
.dock-pill input::placeholder { color: var(--text-muted); }
.dock-pill button {
  background: var(--accent); color: var(--accent-fg); border: none; border-radius: 999px;
  width: 34px; height: 34px; display: grid; place-items: center; flex-shrink: 0;
}

.toast {
  position: fixed; top: 14px; left: 50%; transform: translateX(-50%); z-index: 90;
  background: var(--surface-2); color: var(--text); border: 1px solid var(--border-strong);
  border-radius: 999px; padding: 7px 14px; font-size: 12px;
  opacity: 0; pointer-events: none; transition: opacity 180ms ease;
}
.toast.show { opacity: 1; }
</style>
</head>
<body>
<div class="shell">
  <header class="head">
    <div class="head-l">
      <div class="host-pill mono"><span class="led"></span><span id="host-txt">LOQ-15ARP9 · …</span></div>
      <h1 id="view-title">Pocket Hub</h1>
    </div>
    <button class="stat-btn mono" type="button" id="stat-btn" onclick="cycleStat(true)">
      <span class="stat-l1" id="stat-l1">…</span>
      <span class="stat-l2" id="stat-l2">…</span>
    </button>
  </header>

  <div class="mid">
    <nav class="rail" aria-label="Sections">
      <button class="rail-btn active" data-tab="home" title="Overview" onclick="setTab('home')">
        <svg class="ic" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>
      </button>
      <button class="rail-btn" data-tab="agents" title="Agents" onclick="setTab('agents')">
        <span class="rail-pip" id="pip-agents"></span>
        <svg class="ic" viewBox="0 0 24 24"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>
      </button>
      <button class="rail-btn" data-tab="files" title="File Drop" onclick="setTab('files')">
        <svg class="ic" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
      </button>
      <button class="rail-btn" data-tab="services" title="Services" onclick="setTab('services')">
        <svg class="ic" viewBox="0 0 24 24"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
      </button>
      <button class="rail-btn" data-tab="term" title="Terminal" onclick="setTab('term')">
        <svg class="ic" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><polyline points="7 10 10 13 7 16"/><line x1="12" y1="16" x2="17" y2="16"/></svg>
      </button>
      <div class="rail-div"></div>
      <button class="rail-btn" data-tab="gadgets" title="Pixel Gadgets" onclick="setTab('gadgets')">
        <svg class="ic" viewBox="0 0 24 24"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>
      </button>
      <div class="rail-spacer"></div>
      <div class="rail-temp mono" id="rail-temp">--°</div>
    </nav>

    <main class="content" id="content"></main>
  </div>

  <footer class="dock">
    <form class="dock-pill" onsubmit="sendSidenote(event)">
      <input type="text" id="sn-input" placeholder="Sidenote → personal-db…">
      <button type="submit" aria-label="Save sidenote">
        <svg class="ic" viewBox="0 0 24 24"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>
      </button>
    </form>
  </footer>
</div>

<input type="file" id="file-picker" style="display:none" multiple onchange="uploadFiles(this.files)">
<div class="toast" id="toast"></div>

<script>
const TITLES = { home: "Pocket Hub", agents: "Agents", files: "File Drop", services: "Services", term: "Terminal", gadgets: "Gadgets" };
let STATE = { laptop: { host: "LOQ", battery: -1, stats: [] }, agy: [], kimi: [], services: [], files: [], clipboard: "", media: { volume: 50, muted: false, status: "Stopped", title: "" }, pixel: { running: false, temp: null } };
let activeTab = "home";
let termMode = "zsh";
let statIdx = 0;
let toastTimer = null;

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2400);
}
function fmtBytes(b) {
  if (b >= 1e9) return (b/1e9).toFixed(1) + "G";
  if (b >= 1e6) return (b/1e6).toFixed(1) + "M";
  if (b >= 1e3) return (b/1e3).toFixed(0) + "K";
  return b + "B";
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}

function setAccent(a) {
  document.body.setAttribute("data-accent", a);
  localStorage.setItem("pocket_accent", a);
  render();
}
const DEFAULT_PINS = ["backup-plus", "sketchpad", "piper", "whisper"];
function getPins() {
  try {
    const p = JSON.parse(localStorage.getItem("pocket_pins") || "null");
    if (Array.isArray(p) && p.length) return p;
  } catch (e) {}
  return DEFAULT_PINS;
}
function togglePin(id, e) {
  e.stopPropagation();
  let pins = getPins();
  if (pins.includes(id)) pins = pins.filter(x => x !== id);
  else pins = [...pins, id].slice(-6);
  localStorage.setItem("pocket_pins", JSON.stringify(pins));
  toast(pins.includes(id) ? `Pinned ${id} to Overview` : `Unpinned ${id}`);
  render();
}
const savedAccent = localStorage.getItem("pocket_accent") || "lavender";
document.body.setAttribute("data-accent", savedAccent);

let statTimer = null;
function cycleStat(manual) {
  const stats = STATE.laptop.stats || [];
  if (!stats.length) return;
  statIdx = (statIdx + 1) % stats.length;
  renderHeader();
  if (manual) resetStatTimer();
}
function resetStatTimer() {
  clearInterval(statTimer);
  statTimer = setInterval(() => cycleStat(false), 5000);
}

function renderHeader() {
  const l = STATE.laptop;
  const batt = l.battery >= 0 ? ` · ${l.battery}%` : "";
  document.getElementById("host-txt").textContent = `${l.host || "LOQ"}${batt}`;
  const stats = l.stats || [];
  if (stats.length) {
    const s = stats[statIdx % stats.length];
    document.getElementById("stat-l1").textContent = s.line1 || "";
    document.getElementById("stat-l2").textContent = s.line2 || "";
  }
  const rt = document.getElementById("rail-temp");
  if (STATE.pixel && STATE.pixel.temp != null) {
    rt.textContent = `${Math.round(STATE.pixel.temp)}°`;
    rt.classList.toggle("hot", !!STATE.pixel.running);
  }
  document.getElementById("pip-agents").classList.toggle("show", (STATE.agy.length + STATE.kimi.length) > 0);
}

function setTab(t) {
  activeTab = t;
  document.getElementById("view-title").textContent = TITLES[t];
  document.querySelectorAll(".rail-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
  render();
}

function svcCls(s) { return s.state >= 2 ? "on" : (s.state === 1 ? "starting" : ""); }
function ledCls(s) { return s.state >= 2 ? "" : (s.state === 1 ? "warn" : "off"); }

function render() {
  const el = document.getElementById("content");
  const upCount = STATE.services.filter(s => s.state >= 1).length;

  if (activeTab === "home") {
    const agy0 = STATE.agy[0];
    const kimi0 = STATE.kimi[0];
    const pins = getPins();
    const byId = Object.fromEntries(STATE.services.map(s => [s.id, s]));
    let quickSvcs = pins.map(id => byId[id]).filter(Boolean);
    if (!quickSvcs.length) quickSvcs = STATE.services.slice(0, 4);
    el.innerHTML = `
      <div class="bento">
        ${agy0 ? `<a class="hero-pad" href="${esc(agy0.url)}" target="_blank">
          <div class="hero-top">
            <svg class="ic ic-lg" viewBox="0 0 24 24"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>
            <svg class="ic" viewBox="0 0 24 24"><path d="M7 17L17 7"/><path d="M7 7h10v10"/></svg>
          </div>
          <div><div class="hero-title">Antigravity</div><div class="hero-sub mono">${esc(agy0.workspace)} · live</div></div>
        </a>` : `<button class="hero-pad" type="button" onclick="setTab('agents')">
          <div class="hero-top"><svg class="ic ic-lg" viewBox="0 0 24 24"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg></div>
          <div><div class="hero-title">Agents</div><div class="hero-sub mono">no /remote-control</div></div>
        </button>`}
        <div class="bento-stack">
          <button class="sub-pad" type="button" onclick="openTerm('zellij')">
            <div class="sub-row"><span>Kimi · Zellij</span><span class="led ${kimi0 ? "" : "off"}"></span></div>
            <div class="sub-meta mono">${kimi0 ? `pane ${esc(kimi0.id)} · live` : "open session"}</div>
          </button>
          <button class="sub-pad" type="button" onclick="setTab('files')">
            <div class="sub-row"><span>File Drop</span><svg class="ic ic-sm" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg></div>
            <div class="sub-meta mono">${STATE.files.length} in Downloads</div>
          </button>
        </div>
      </div>

      <div class="sec-bar"><span>Quick Toggles</span><span class="m mono">${upCount} active</span></div>
      <div class="sw-grid">
        ${quickSvcs.map(s => `<button class="sw ${svcCls(s)}" type="button" onclick="toggleSvc('${esc(s.id)}')">
          <span class="sw-label">${esc(s.label)}</span><span class="led ${ledCls(s)}"></span>
        </button>`).join("")}
      </div>

      <div class="sec-bar"><span>Media &amp; Bedside</span><span class="m mono">${STATE.media.muted ? "muted" : STATE.media.volume + "%"}</span></div>
      <div class="media-card">
        <div class="media-top">
          <span class="trunc">${esc(STATE.media.title || "Nothing playing")}</span>
          <span class="mono" style="font-size:10.5px;color:var(--text-muted);">${esc(STATE.media.status)}</span>
        </div>
        <div class="media-ctrls">
          <button class="m-btn" type="button" onclick="mediaAct('previous')" aria-label="Previous"><svg class="ic ic-sm" viewBox="0 0 24 24"><polygon points="19 20 9 12 19 4 19 20"/><line x1="5" y1="19" x2="5" y2="5"/></svg></button>
          <button class="m-btn play" type="button" onclick="mediaAct('play-pause')" aria-label="Play or pause">${STATE.media.status === "Playing"
            ? '<svg class="ic ic-sm" viewBox="0 0 24 24"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>'
            : '<svg class="ic ic-sm" viewBox="0 0 24 24"><polygon points="5 3 19 12 5 21 5 3"/></svg>'}</button>
          <button class="m-btn" type="button" onclick="mediaAct('next')" aria-label="Next"><svg class="ic ic-sm" viewBox="0 0 24 24"><polygon points="5 4 15 12 5 20 5 4"/><line x1="19" y1="5" x2="19" y2="19"/></svg></button>
          <button class="m-btn" type="button" onclick="mediaAct('mute')" aria-label="Mute"><svg class="ic ic-sm" viewBox="0 0 24 24"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>${STATE.media.muted ? '<line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/>' : '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>'}</svg></button>
          <div class="vol-wrap">
            <input type="range" min="0" max="100" value="${Math.min(100, STATE.media.volume)}" onchange="setVol(this.value)" oninput="document.getElementById('vol-num').textContent=this.value+'%'">
            <span class="mono" id="vol-num" style="font-size:10.5px;color:var(--text-dim);width:30px;text-align:right;">${STATE.media.volume}%</span>
          </div>
        </div>
      </div>
      <div class="bed-row">
        <button class="bed-btn" type="button" onclick="bedside('lock')"><svg class="ic ic-sm" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>Lock</button>
        <button class="bed-btn" type="button" onclick="bedside('night')"><svg class="ic ic-sm" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>Night</button>
        <button class="bed-btn" type="button" onclick="bedside('sleep')"><svg class="ic ic-sm" viewBox="0 0 24 24"><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/></svg>Sleep</button>
      </div>
    `;
  } else if (activeTab === "agents") {
    el.innerHTML = `
      <div class="sec-bar" style="border-top:none;padding-top:0;"><span>Antigravity Remote</span><span class="m mono">${STATE.agy.length} live</span></div>
      ${STATE.agy.length ? STATE.agy.map(a => `<a class="list-row" href="${esc(a.url)}" target="_blank">
        <span class="trunc">AGY · ${esc(a.workspace)}</span><span class="mono" style="color:var(--accent);font-size:11px;">Open ↗</span>
      </a>`).join("") : `<div class="list-row" style="color:var(--text-muted);">No active /remote-control sessions</div>`}

      <div class="sec-bar"><span>Kimi Zellij Panes</span><span class="m mono">${STATE.kimi.length} live</span></div>
      ${STATE.kimi.length ? `
        <form class="prompt-box" onsubmit="sendKimi(event)">
          <input type="text" id="kimi-in" placeholder="Send prompt to pane ${esc(STATE.kimi[0].id)}…">
          <button type="submit">Send</button>
        </form>
        ${STATE.kimi.map(k => `<div class="list-row"><span class="trunc mono" style="font-size:11px;">#${esc(k.id)} ${esc(k.summary)}</span></div>`).join("")}
      ` : `<div class="list-row" style="color:var(--text-muted);">No Kimi panes open in Zellij</div>`}

      <div class="sec-bar"><span>Local Apps</span><span class="m mono">Tailscale</span></div>
      <div class="sw-grid">
        <a class="sw" style="text-decoration:none;" href="http://${location.hostname}:5098" target="_blank"><span>Sketchpad</span><span class="mono">↗</span></a>
        <button class="sw" type="button" onclick="refreshAll()"><span>Refresh</span><span class="mono">↻</span></button>
      </div>
    `;
  } else if (activeTab === "files") {
    el.innerHTML = `
      <button class="hero-pad" style="min-height:84px;" type="button" onclick="document.getElementById('file-picker').click()">
        <div class="hero-top"><span class="mono" style="font-size:11px;">UPLOAD → ~/Downloads</span><svg class="ic" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg></div>
        <div class="hero-title" style="margin-top:6px;">Send files to Laptop</div>
      </button>
      <div class="sec-bar"><span>Grab from Laptop</span><span class="m mono">~/Downloads</span></div>
      ${STATE.files.map(f => `<a class="list-row" href="/api/download?name=${encodeURIComponent(f.name)}">
        <span class="trunc">${esc(f.name)}</span><span class="mono" style="font-size:11px;color:var(--text-dim);">${fmtBytes(f.size)} ↓</span>
      </a>`).join("")}
    `;
  } else if (activeTab === "services") {
    el.innerHTML = `
      <div class="sec-bar" style="border-top:none;padding-top:0;"><span>Synced with Caelestia</span><span class="m mono">tap ★ to pin</span></div>
      <div class="sw-grid">
        ${STATE.services.map(s => {
          const pinned = getPins().includes(s.id);
          return `<div class="sw ${svcCls(s)}" style="cursor:pointer;" onclick="toggleSvc('${esc(s.id)}')">
            <span class="sw-label">${esc(s.label)}</span>
            <span style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
              <span onclick="togglePin('${esc(s.id)}', event)" title="Pin to Overview" style="font-size:12px;color:${pinned ? 'var(--accent)' : 'var(--text-muted)'};padding:0 2px;">${pinned ? '★' : '☆'}</span>
              <span class="led ${ledCls(s)}"></span>
            </span>
          </div>`;
        }).join("")}
      </div>
      <div class="sec-bar"><span>Speak on Laptop</span><span class="m mono">say.sh</span></div>
      <form class="prompt-box" onsubmit="speakLaptop(event)">
        <input type="text" id="say-in" placeholder="Type text for Piper TTS…">
        <button type="submit">Say</button>
      </form>
    `;
  } else if (activeTab === "term") {
    const isLocal = location.hostname === "127.0.0.1" || location.hostname === "localhost";
    const termSrc = termMode === "zellij"
      ? (isLocal ? "http://127.0.0.1:5126/" : "/zellij/")
      : (isLocal ? "http://127.0.0.1:5125/" : "/term/");
    el.innerHTML = `
      <div class="term-wrap">
        <div class="term-bar">
          <div class="tb-l">
            <button class="term-btn ${termMode==='zsh'?'accent':''}" type="button" onclick="openTerm('zsh')">zsh</button>
            <button class="term-btn ${termMode==='zellij'?'accent':''}" type="button" onclick="openTerm('zellij')">Zellij · Kimi</button>
            <button class="term-btn" type="button" onclick="setTab('term')">↻</button>
          </div>
          <a class="term-btn" href="intent://#Intent;package=com.termux;end">Termux ↗</a>
        </div>
        <iframe class="term-frame" src="${termSrc}" allow="clipboard-read; clipboard-write"></iframe>
      </div>
    `;
  } else if (activeTab === "gadgets") {
    const hot = !!STATE.pixel.running;
    const wMode = STATE.pixel.mode || "collatz";
    const tempTxt = STATE.pixel.temp != null ? `${STATE.pixel.temp}°C` : "offline";
    const curAcc = document.body.getAttribute("data-accent") || "lavender";
    el.innerHTML = `
      <div class="sec-bar" style="border-top:none;padding-top:0;"><span>Pixel Tools</span><span class="m mono">${tempTxt}</span></div>
      <div class="sw-grid">
        <button class="sw" type="button" onclick="syncPhotos()"><span>Sync Photos</span><span class="mono">↗</span></button>
        <button class="sw ${hot ? "hot" : ""}" type="button" onclick="toggleWarmer()">
          <span>${hot ? "Warmer ON" : "Hand Warmer"}</span><span class="led ${hot ? "hot" : "off"}"></span>
        </button>
      </div>
      <div class="sw-grid">
        <button class="sw ${wMode==='collatz'?'on':''}" type="button" onclick="setWarmerMode('collatz')"><span>Collatz</span><span class="mono">${STATE.pixel.collatz_best_steps ? STATE.pixel.collatz_best_steps + 'st' : 'mode'}</span></button>
        <button class="sw ${wMode==='heat'?'on':''}" type="button" onclick="setWarmerMode('heat')"><span>2D Heat Eq</span><span class="mono">CFD</span></button>
      </div>
      <div class="sec-bar"><span>Clipboard Bridge</span><span class="m mono">2-way</span></div>
      <button class="list-row" type="button" onclick="copyClip()">
        <span class="trunc">${esc(STATE.clipboard || "(laptop clipboard empty)")}</span><span class="mono" style="color:var(--accent);font-size:11px;">Copy</span>
      </button>
      <div class="sw-grid">
        <button class="sw" type="button" onclick="pushClip()"><span>Push Phone Clip</span><span class="mono">→ PC</span></button>
        <button class="sw" type="button" onclick="refreshAll()"><span>Pull Laptop Clip</span><span class="mono">↻</span></button>
      </div>
      <form class="prompt-box" onsubmit="pushManualClip(event)">
        <input type="text" id="clip-in" placeholder="Or paste/type text → laptop clipboard…">
        <button type="submit">Push</button>
      </form>
      <div class="sec-bar"><span>Accent Theme</span><span class="m mono">${curAcc}</span></div>
      <div class="swatches">
        <button class="sw-dot ${curAcc==="lavender"?"active":""}" style="background:#c8b3ff" onclick="setAccent('lavender')"></button>
        <button class="sw-dot ${curAcc==="orange"?"active":""}" style="background:#ff6b35" onclick="setAccent('orange')"></button>
        <button class="sw-dot ${curAcc==="mint"?"active":""}" style="background:#6be5bd" onclick="setAccent('mint')"></button>
      </div>
    `;
  }
}

function openTerm(mode) {
  termMode = mode;
  setTab("term");
}
async function mediaAct(action) {
  await fetch("/api/media", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action}) });
  setTimeout(refreshAll, 350);
}
async function setVol(val) {
  await fetch("/api/media", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action: "volume", value: Number(val)}) });
}
let refreshSeq = 0;
let svcSeq = 0;
let svcWatchTimers = [];

async function refreshAll() {
  const seq = ++refreshSeq;
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    const data = await r.json();
    if (seq !== refreshSeq) return;
    STATE = data;
    renderHeader();
    render();
  } catch (e) { toast("Refresh failed"); }
}
async function refreshServices() {
  const seq = ++svcSeq;
  try {
    const r = await fetch("/api/services", { cache: "no-store" });
    const data = await r.json();
    if (seq !== svcSeq || !Array.isArray(data.services)) return;
    STATE.services = data.services;
    render();
  } catch (e) {}
}
async function sendSidenote(e) {
  e.preventDefault();
  const inp = document.getElementById("sn-input");
  const text = inp.value.trim();
  if (!text) return;
  inp.value = "";
  const r = await fetch("/api/sidenote", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({text}) });
  const j = await r.json();
  toast(j.msg || "Saved!");
}
async function toggleSvc(id) {
  toast(`Toggling ${id}…`);
  svcWatchTimers.forEach(clearTimeout);
  svcWatchTimers = [];
  await fetch("/api/service", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({id}) });
  for (const ms of [900, 2500, 5000, 9000, 15000]) {
    svcWatchTimers.push(setTimeout(refreshServices, ms));
  }
}
async function bedside(action) {
  if (action === "sleep" && !confirm("Suspend laptop now?")) return;
  const r = await fetch("/api/bedside", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action}) });
  const j = await r.json();
  toast(j.msg || action);
}
async function sendKimi(e) {
  e.preventDefault();
  const inp = document.getElementById("kimi-in");
  const prompt = inp.value.trim();
  if (!prompt || !STATE.kimi.length) return;
  inp.value = "";
  const r = await fetch("/api/kimi", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({pane_id: STATE.kimi[0].id, prompt}) });
  const j = await r.json();
  toast(j.msg || "Sent to Kimi");
}
async function speakLaptop(e) {
  e.preventDefault();
  const inp = document.getElementById("say-in");
  const text = inp.value.trim();
  if (!text) return;
  inp.value = "";
  await fetch("/api/say", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({text}) });
  toast("Spoken on laptop");
}
async function uploadFiles(files) {
  for (const f of files) {
    toast(`Uploading ${f.name}…`);
    await fetch(`/api/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
  }
  toast(`Uploaded ${files.length} file(s) ✓`);
  refreshAll();
}
async function syncPhotos() {
  toast("Starting Pixel photo sync…");
  await fetch("/api/pixel", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action: "sync"}) });
}
async function toggleWarmer() {
  const mode = STATE.pixel.mode || "collatz";
  const r = await fetch("/api/pixel", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action: "warmer", mode}) });
  const j = await r.json();
  toast(j.msg || "Toggled Hand Warmer");
  setTimeout(refreshAll, 1200);
}
async function setWarmerMode(mode) {
  STATE.pixel.mode = mode;
  render();
  await fetch("/api/pixel", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({action: "warmer_mode", mode}) });
  toast(`Warmer mode: ${mode === 'heat' ? '2D Heat Eq' : 'Collatz'}`);
}
async function copyClip() {
  if (!STATE.clipboard) return;
  await navigator.clipboard.writeText(STATE.clipboard);
  toast("Copied laptop clipboard!");
}
async function pushClip() {
  try {
    const text = await navigator.clipboard.readText();
    if (!text) { toast("Phone clipboard is empty"); return; }
    await fetch("/api/clipboard", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({text}) });
    toast("Pushed to laptop clipboard ✓");
    setTimeout(refreshAll, 300);
  } catch (e) {
    toast("Paste into the box below to push");
  }
}
async function pushManualClip(e) {
  e.preventDefault();
  const inp = document.getElementById("clip-in");
  const text = inp.value;
  if (!text) return;
  inp.value = "";
  await fetch("/api/clipboard", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({text}) });
  toast("Pushed to laptop clipboard ✓");
  setTimeout(refreshAll, 300);
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshAll(); });
refreshAll();
resetStatTimer();
setInterval(refreshAll, 30000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def send_json(self, obj: Any, code: int = 200) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(n).decode()) if n > 0 else {}

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path in ("/icon-192.png", "/icon-512.png"):
            body = ICON_192 if parsed.path == "/icon-192.png" else ICON_512
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/manifest.json":
            body = MANIFEST_JSON.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/sw.js":
            body = SW_JS.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/share":
            qs = urllib.parse.parse_qs(parsed.query)
            parts = [qs.get(k, [""])[0].strip() for k in ("title", "text", "url")]
            note = " — ".join(p for p in parts if p)
            if note:
                run_cmd(["python3", str(ADD_SIDENOTE)], 5, stdin_text=note)
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        if parsed.path == "/api/services":
            self.send_json({"services": get_services()})
            return

        if parsed.path == "/api/state":
            self.send_json(
                {
                    "laptop": get_laptop_stats(),
                    "agy": get_agy_sessions(),
                    "kimi": get_kimi_panes(),
                    "services": get_services(),
                    "files": get_recent_downloads(),
                    "clipboard": get_clipboard(),
                    "media": get_media(),
                    "pixel": get_pixel_gadgets(),
                }
            )
            return

        if parsed.path == "/api/download":
            qs = urllib.parse.parse_qs(parsed.query)
            name = os.path.basename(qs.get("name", [""])[0])
            fp = (DOWNLOADS / name).resolve()
            if not name or fp.parent != DOWNLOADS.resolve() or not fp.is_file():
                self.send_error(404)
                return
            ctype, _ = mimetypes.guess_type(str(fp))
            data = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_error(404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/sidenote":
            text = (self.read_json().get("text") or "").strip()
            rc, out = run_cmd(["python3", str(ADD_SIDENOTE)], 5, stdin_text=text)
            self.send_json({"ok": rc == 0, "msg": out or "Saved"})
            return

        if parsed.path == "/api/service":
            sid = (self.read_json().get("id") or "").strip()
            if sid and SERVICE_PANEL.exists():
                subprocess.Popen([str(SERVICE_PANEL), "toggle", sid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/bedside":
            act = self.read_json().get("action", "")
            if act == "lock":
                subprocess.Popen(["loginctl", "lock-sessions"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_json({"ok": True, "msg": "Locked screen"})
            elif act == "night":
                subprocess.Popen(["systemctl", "--user", "start", "nightlight-auto.service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_json({"ok": True, "msg": "Triggered nightlight"})
            elif act == "sleep":
                subprocess.Popen(["systemctl", "suspend"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_json({"ok": True, "msg": "Suspending..."})
            else:
                self.send_json({"ok": False, "msg": "Unknown action"}, 400)
            return

        if parsed.path == "/api/kimi":
            d = self.read_json()
            ok, msg = send_kimi(d.get("pane_id", ""), d.get("prompt", ""))
            self.send_json({"ok": ok, "msg": msg})
            return

        if parsed.path == "/api/say":
            text = (self.read_json().get("text") or "").strip()
            if text and SAY_SH.exists():
                subprocess.Popen([str(SAY_SH), text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/clipboard":
            text = self.read_json().get("text") or ""
            p = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert p.stdin is not None
            p.stdin.write(text.encode("utf-8"))
            p.stdin.close()
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/media":
            d = self.read_json()
            act = d.get("action", "")
            if act in ("play-pause", "next", "previous"):
                subprocess.Popen(["playerctl", act], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif act == "mute":
                subprocess.Popen(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif act == "volume":
                v = max(0, min(150, int(d.get("value", 50))))
                subprocess.Popen(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{v}%"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/upload":
            qs = urllib.parse.parse_qs(parsed.query)
            raw_name = os.path.basename(qs.get("name", ["upload.bin"])[0]) or "upload.bin"
            safe_name = re.sub(r"[^\w.\- ()]", "_", raw_name)
            n = int(self.headers.get("Content-Length", "0"))
            DOWNLOADS.mkdir(parents=True, exist_ok=True)
            dest = DOWNLOADS / safe_name
            with open(dest, "wb") as f:
                rem = n
                while rem > 0:
                    chunk = self.rfile.read(min(1 << 18, rem))
                    if not chunk:
                        break
                    f.write(chunk)
                    rem -= len(chunk)
            self.send_json({"ok": True, "name": safe_name})
            return

        if parsed.path == "/api/pixel":
            if not PIXEL_SSH:
                self.send_json({"ok": False, "msg": "PIXEL_TS_IP not configured"}, 400)
                return
            d = self.read_json()
            act = d.get("action", "")
            mode = "heat" if d.get("mode") == "heat" else "collatz"
            if act == "sync":
                subprocess.Popen(PIXEL_SSH + ["~/.shortcuts/Sync-Photos.sh"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_json({"ok": True, "msg": "Sync started on Pixel"})
            elif act == "warmer":
                rc, _ = run_cmd(PIXEL_SSH + [f"~/.shortcuts/Hand-Warmer.sh toggle {mode}"], 6)
                self.send_json({"ok": rc == 0, "msg": f"Toggled Hand Warmer ({mode})"})
            elif act == "warmer_mode":
                rc, _ = run_cmd(PIXEL_SSH + [f"~/.shortcuts/Hand-Warmer.sh mode {mode}"], 5)
                self.send_json({"ok": rc == 0, "mode": mode})
            else:
                self.send_json({"ok": False}, 400)
            return

        self.send_error(404)


if __name__ == "__main__":
    print(f"Pixel Pocket Hub listening on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
