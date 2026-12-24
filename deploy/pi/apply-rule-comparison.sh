#!/usr/bin/env bash
# Install the silent rule comparison on the Pi. Alerts stay ADR-025 (rules ae6f48a3).
# Run from an up-to-date checkout:   sudo deploy/pi/apply-rule-comparison.sh
# Undo (restores the previous code): sudo deploy/pi/apply-rule-comparison.sh --undo
#
# MONITORING IS PAUSED for about 8 minutes: have someone with the dog.
#   1. checks everything it can while the service still runs;
#   2. maintenance mode (so the pause sends no "offline" text), then stops the service;
#   3. runs the camera benchmark with the NEW code, not yet installed;
#   4. installs it only if the ADR-018 limits hold, then restarts and waits for a heartbeat.
# Whatever fails, monitoring restarts with the previous code. /etc/vigil/vigil.toml is never
# changed. BENCH_SECONDS=300 by default.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$REPO/services/edge/src"
CONF=/etc/vigil/vigil.toml
STATE=/etc/vigil/rule-comparison-undo
DATA=/var/lib/vigil
FLAG="$DATA/state/maintenance"
PY=/opt/vigil/venv/bin/python
SITE=$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
RULES=ae6f48a3
BENCH_SECONDS=${BENCH_SECONDS:-300}
SYNC_SECONDS=${SYNC_SECONDS:-20}

logs() { journalctl -u vigil-edge -o cat --no-pager "$@"; }

# rules [pythonpath]: the rule_version hash that code gives the Pi's own config.
rules() {
    env ${1:+PYTHONPATH="$1"} "$PY" - "$CONF" <<'EOF'
import sys
from vigil_edge.config import load_config
print(load_config(sys.argv[1]).rule_version.rsplit("+", 1)[-1])
EOF
}

# wait_log <seconds> <since> <pattern>: wait for a matching log line, then print it.
wait_log() {
    local line
    for _ in $(seq 1 $(($1 / 3))); do
        line=$(logs --since "$2" | grep -E "$3" | tail -1 || true)
        [[ -n "$line" ]] && { echo "    $line"; return 0; }
        sleep 3
    done
    return 1
}

restore_code() {
    rm -rf "$SITE"/vigil_edge "$SITE"/vigil_edge-*.dist-info
    cp -a "$STATE/site/." "$SITE/"
}

restart_healthy() {
    local since
    since=$(date '+%F %T')
    rm -f "$FLAG"
    systemctl restart vigil-edge
    wait_log 120 "$since" 'heartbeat: camera=True detector=True' && systemctl is-active --quiet vigil-edge
}

if [[ "${1:-}" == "--undo" ]]; then
    [[ -d "$STATE/site/vigil_edge" ]] || { echo "nothing to undo ($STATE missing)" >&2; exit 1; }
    echo "==> restoring the previous code (about 20 s without monitoring)"
    restore_code
    restart_healthy || { echo "!! no healthy heartbeat: check journalctl -u vigil-edge" >&2; exit 1; }
    echo "==> undone, rules $(rules)"
    exit 0
fi

echo "==> checks (service still running)"
systemctl is-active --quiet vigil-edge || { echo "!! vigil-edge is not running" >&2; exit 1; }
[[ -e "$FLAG" ]] && { echo "!! maintenance mode is already on: not touching it" >&2; exit 1; }
if diff -rq -x __pycache__ "$SRC/vigil_edge" "$SITE/vigil_edge" >/dev/null; then
    echo "already installed"
    exit 0
fi
[[ -f "$SRC/vigil_edge/comparison.py" ]] || { echo "!! checkout is too old: git pull" >&2; exit 1; }
for where in "" "$SRC"; do
    got=$(rules "$where")
    [[ "$got" == "$RULES" ]] || {
        echo "!! ${where:-installed code}: rules $got, expected $RULES; nothing changed" >&2
        exit 1
    }
done
state=$(logs --since "-15min" | grep -oE 'state [a-z_]+ -> [a-z_]+' | tail -1 || true)
if [[ -n "$state" && "$state" != *"-> monitoring" ]]; then
    echo "!! an event is in progress or just ended ($state): try again later" >&2
    exit 1
fi
echo "    rules stay $RULES"

STAGE=$(mktemp -d /opt/vigil/stage.XXXXXX)
WORK=$(mktemp -d "$DATA/bench-rule-comparison.XXXXXX")
PAUSED=0
finish() { # always runs: monitoring must come back, whatever happened
    local code=$?
    trap - EXIT
    if [[ $PAUSED -eq 1 ]]; then
        echo "==> bringing monitoring back with the previous code" >&2
        restore_code || true
        restart_healthy || echo "!! NOT HEALTHY: check journalctl -u vigil-edge NOW" >&2
    fi
    rm -f "$WORK"/data/bench/bench-clip.* # test clip of the room
    rm -rf "$STAGE"
    exit "$code"
}
trap finish EXIT
trap 'exit 130' INT TERM HUP
cp -r "$SRC/vigil_edge" "$STAGE/"
chmod -R a+rX "$STAGE"
chown vigil:vigil "$WORK"

echo "==> saving the current code for --undo"
rm -rf "$STATE"
mkdir -p "$STATE/site"
cp -a "$SITE"/vigil_edge "$SITE"/vigil_edge-*.dist-info "$STATE/site/"

echo "==> maintenance mode, then stop (MONITORING PAUSED from here)"
PAUSED=1
install -o vigil -g vigil -m 0640 /dev/null "$FLAG"
for i in $(seq 1 31); do
    grep -q '"maintenance": *true' "$DATA/state/heartbeat.json" && break
    [[ $i -lt 31 ]] || { echo "!! maintenance mode was not confirmed" >&2; exit 1; }
    sleep 3
done
sleep "$SYNC_SECONDS" # let that heartbeat reach the cloud, or the pause looks like an outage
systemctl stop vigil-edge

echo "==> camera benchmark with the new code (${BENCH_SECONDS} s; walk through the picture if you can)"
(
    cd "$WORK"
    timeout $((BENCH_SECONDS + 120)) runuser -u vigil -- env PYTHONPATH="$STAGE" \
        "$PY" -m vigil_edge bench -c "$CONF" --camera --seconds "$BENCH_SECONDS" \
        --json-out "$WORK/report.json" >"$WORK/bench.log" 2>&1
) || { tail -15 "$WORK/bench.log" >&2; echo "!! benchmark failed" >&2; exit 1; }

"$PY" - "$WORK/report.json" <<'EOF' || { echo "!! ADR-018 limits not met: not installing" >&2; exit 1; }
import json
import sys

r = json.load(open(sys.argv[1]))
seen = r["frames_analysed"] + r["dropped_frames"]
dropped = 100 * r["dropped_frames"] / max(seen, 1)
p95 = r["ms_per_frame"]["p95"]
checks = [
    ("frames per second", r["delivered_fps"], ">= 14.5", r["delivered_fps"] >= 14.5),
    ("dropped frames %", round(dropped, 2), "< 1", dropped < 1),
    ("p95 ms per frame", p95, "< 66.7", p95 < 66.7),
    ("peak memory MB", r["peak_rss_mb"], "< 250", r["peak_rss_mb"] < 250),
    ("test clip bytes", r["test_clip"]["bytes"], "> 0", bool(r["test_clip"]["bytes"])),
]
for name, value, limit, ok in checks:
    print(f"    {'ok  ' if ok else 'FAIL'} {name}: {value} ({limit})")
print(f"    info: mean {r['ms_per_frame']['mean']} ms, max {r['ms_per_frame']['max']} ms, "
      f"CPU {r['cpu_percent'].get('mean')} %, {r['temperature_c']}, throttled {r['throttled']}")
sys.exit(0 if all(ok for *_, ok in checks) else 1)
EOF

echo "==> installing"
/opt/vigil/venv/bin/pip install --quiet --no-deps --upgrade "$REPO/services/edge"
diff -rq -x __pycache__ "$SRC/vigil_edge" "$SITE/vigil_edge"
[[ "$(rules)" == "$RULES" ]]
restart_healthy || { echo "!! no healthy heartbeat with the new code" >&2; exit 1; }
PAUSED=0
echo "==> done: monitoring is back, rules $(rules). Report: $WORK/report.json"
echo "    undo with: sudo $0 --undo"
