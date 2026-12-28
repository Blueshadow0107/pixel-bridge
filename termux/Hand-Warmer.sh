#!/data/data/com.termux/files/usr/bin/bash
# Thermostat-controlled Hand Warmer for Pixel 8a — modes: collatz | heat (2D Heat Equation).
# Target: 40.5-42.0C | Hard cutoff: >=44C or battery <=20%.
set -euo pipefail

PIDFILE="$HOME/.cache/hand-warmer.pid"
MODEFILE="$HOME/.cache/hand-warmer.mode"
RECFILE="$HOME/.cache/hand-warmer-collatz.json"
HEATFILE="$HOME/.cache/hand-warmer-heat.json"
mkdir -p "$HOME/.cache"

stop_warmer() {
  if [ -f "$PIDFILE" ]; then
    PGID=$(cat "$PIDFILE" 2>/dev/null || true)
    if [ -n "$PGID" ]; then
      kill -TERM -- "-$PGID" 2>/dev/null || kill -TERM "$PGID" 2>/dev/null || true
    fi
    rm -f "$PIDFILE"
  fi
  termux-notification-remove handwarmer 2>/dev/null || true
}

if [ "${1:-}" = "stop" ]; then
  stop_warmer
  termux-toast -g top "Hand Warmer OFF" 2>/dev/null || true
  exit 0
fi

if [ "${1:-}" = "status" ]; then
  BATT=$(termux-battery-status 2>/dev/null || echo '{}')
  RUNNING=false
  if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE" 2>/dev/null || echo 0)" 2>/dev/null; then
    RUNNING=true
  fi
  CUR_MODE=$(cat "$MODEFILE" 2>/dev/null || echo "collatz")
  python3 -c '
import sys, json, pathlib
b = json.loads(sys.argv[1])
rec = {}
p = pathlib.Path(sys.argv[3])
if p.exists():
    try: rec = json.loads(p.read_text())
    except Exception: pass
print(json.dumps({
    "running": sys.argv[2] == "true",
    "mode": sys.argv[4],
    "temp": b.get("temperature", 0),
    "battery": b.get("percentage", 0),
    "collatz_best_steps": rec.get("best_steps", 0),
    "collatz_tested": rec.get("tested", 0),
}))
' "$BATT" "$RUNNING" "$RECFILE" "$CUR_MODE"
  exit 0
fi

MODE="${2:-$(cat "$MODEFILE" 2>/dev/null || echo collatz)}"
[ "$MODE" = "heat" ] || MODE="collatz"
echo "$MODE" > "$MODEFILE"

if [ "${1:-}" = "mode" ]; then
  echo "$MODE"
  exit 0
fi

if [ "${1:-}" = "toggle" ] && [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE" 2>/dev/null || echo 0)" 2>/dev/null; then
  stop_warmer
  termux-toast -g top "Hand Warmer OFF" 2>/dev/null || true
  exit 0
fi

stop_warmer

setsid bash -c '
  echo $$ > "'"$PIDFILE"'"
  MODE="'"$MODE"'"
  RECFILE="'"$RECFILE"'"
  HEATFILE="'"$HEATFILE"'"
  WORKERS=()
  start_burn() {
    if [ ${#WORKERS[@]} -gt 0 ]; then return; fi
    if [ "$MODE" = "heat" ]; then
      for wid in 0 1 2 3; do
        python3 -c "
import json, pathlib, time
hf = pathlib.Path(\"$HEATFILE\")
N = 48
u = [[0.0]*N for _ in range(N)]
for i in range(N):
    u[i][0] = 42.0
    u[0][i] = 42.0
iters = 0
last = time.time()
while True:
    v = [row[:] for row in u]
    mx = 0.0
    for i in range(1, N-1):
        ui, up, um, vi = u[i], u[i+1], u[i-1], v[i]
        for j in range(1, N-1):
            nv = 0.25 * (up[j] + um[j] + ui[j+1] + ui[j-1])
            d = abs(nv - ui[j])
            if d > mx: mx = d
            vi[j] = nv
    u = v
    iters += 1
    if $wid == 0 and time.time() - last >= 4.0:
        try: hf.write_text(json.dumps({\"iters\": iters, \"res\": mx}))
        except Exception: pass
        last = time.time()
" &
        WORKERS+=($!)
      done
    else
      for wid in 0 1 2 3; do
        python3 -c "
import json, pathlib, random, time
rec_path = pathlib.Path(\"$RECFILE\")
best_steps, best_n = 0, 0
if rec_path.exists():
    try:
        d = json.loads(rec_path.read_text())
        best_steps, best_n = d.get(\"best_steps\", 0), d.get(\"best_n\", 0)
    except Exception: pass
n = random.randint(10**12, 10**14) | 1
local_tested = 0
last_save = time.time()
while True:
    x, steps = n, 0
    while x > 1:
        if x & 1:
            x = (3 * x + 1) >> 1
            steps += 2
        else:
            x >>= 1
            steps += 1
    local_tested += 1
    if steps > best_steps:
        best_steps, best_n = steps, n
    n += 2
    if time.time() - last_save >= 4.0:
        try:
            cur = json.loads(rec_path.read_text()) if rec_path.exists() else {}
            if best_steps >= cur.get(\"best_steps\", 0):
                cur[\"best_steps\"] = best_steps
                cur[\"best_n\"] = best_n
            cur[\"tested\"] = cur.get(\"tested\", 0) + local_tested
            rec_path.write_text(json.dumps(cur))
            local_tested = 0
        except Exception: pass
        last_save = time.time()
" &
        WORKERS+=($!)
      done
    fi
  }
  stop_burn() {
    for p in "${WORKERS[@]}"; do kill "$p" 2>/dev/null || true; done
    WORKERS=()
  }
  trap "stop_burn; termux-notification-remove handwarmer 2>/dev/null || true; rm -f '"$PIDFILE"'; exit 0" TERM INT EXIT

  while true; do
    BATT=$(termux-battery-status 2>/dev/null || echo "{}")
    TEMP=$(echo "$BATT" | python3 -c "import sys,json; print(json.load(sys.stdin).get(\"temperature\", 0))")
    PCT=$(echo "$BATT" | python3 -c "import sys,json; print(json.load(sys.stdin).get(\"percentage\", 0))")
    if python3 -c "import sys; sys.exit(0 if (float(sys.argv[1]) >= 44.0 or int(sys.argv[2]) <= 20) else 1)" "$TEMP" "$PCT"; then
      stop_burn
      termux-toast -g top "Hand Warmer auto-stopped (${TEMP}C / ${PCT}%)" 2>/dev/null || true
      exit 0
    fi
    if python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) < 40.5 else 1)" "$TEMP"; then
      start_burn
      STATE="Heating"
    elif python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) >= 42.0 else 1)" "$TEMP"; then
      stop_burn
      STATE="Holding"
    else
      STATE=$([ ${#WORKERS[@]} -gt 0 ] && echo "Heating" || echo "Holding")
    fi
    if [ "$MODE" = "heat" ]; then
      INFO=$(python3 -c "
import json, pathlib
p = pathlib.Path(\"$HEATFILE\")
if p.exists():
    d = json.loads(p.read_text())
    print(f\"2D Heat Eq: {d.get('\''iters'\'',0)} iters · ΔT={d.get('\''res'\'',0):.2e}\")
else:
    print(\"Solving 2D Heat Eq (48x48)...\")
" 2>/dev/null || echo "2D Heat Eq...")
    else
      INFO=$(python3 -c "
import json, pathlib
p = pathlib.Path(\"$RECFILE\")
if p.exists():
    d = json.loads(p.read_text())
    print(f\"Collatz best: {d.get('\''best_steps'\'',0)} steps · {d.get('\''tested'\'',0):,} tested\")
else:
    print(\"Hunting Collatz records...\")
" 2>/dev/null || echo "Collatz...")
    fi
    termux-notification --id handwarmer --ongoing --title "Hand Warmer · ${TEMP}°C (${STATE})" --content "${INFO} · Batt ${PCT}%" --button1 "Stop" --button1-action "$HOME/.shortcuts/Hand-Warmer.sh stop" 2>/dev/null || true
    sleep 4
  done
' >/dev/null 2>&1 &
termux-toast -g top "Hand Warmer ON (${MODE} mode)" 2>/dev/null || true
