#!/usr/bin/env bash
# Install ADR-025 (steady vs uneven motion) on the Pi and move /etc/vigil/vigil.toml
# to its settings. Run from an up-to-date checkout:   sudo deploy/pi/apply-adr025.sh
# Undo (restores the previous code and config):      sudo deploy/pi/apply-adr025.sh --undo
#
# The service keeps running until the new code and config have both been checked,
# then restarts once (about 20 s without monitoring). Only these settings change:
#   [detectors.convulsion] onset_seconds 25 -> 15, slow_rhythm_hz 1.8 -> 1.0,
#   multi_region_extent / multi_region_min_share / single_region_onset_seconds removed,
#   steady_rhythm = 0.65, uneven_min_share = 0.5, steady_onset_seconds = 40 added.
# Settings the file leaves at their defaults are added. Anything else in the file (camera
# crop, recording, cloud) is left as it is. Refuses unless the Pi runs exactly rules d200d123
# and the result is exactly ae6f48a3.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CONF=/etc/vigil/vigil.toml
STATE=/etc/vigil/adr025-undo
VENV=/opt/vigil/venv
SITE=$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')

# effective <python> <config> [pythonpath]: the convulsion rules that code would run.
effective() {
    env ${3:+PYTHONPATH="$3"} "$1" - "$2" <<'PY'
import sys
from vigil_edge.config import load_config
c = load_config(sys.argv[1])
d = c.detectors.convulsion
steady = getattr(d, "steady_onset_seconds", None)
print(f"    rules {c.rule_version}: uneven {d.onset_seconds:g} s"
      + (f", steady {steady:g} s, slow rhythm below {d.slow_rhythm_hz:g} Hz" if steady else ""))
PY
}

# rules <python> <config> [pythonpath]: just the rule_version hash.
rules() {
    env ${3:+PYTHONPATH="$3"} "$1" - "$2" <<'PY'
import sys
from vigil_edge.config import load_config
print(load_config(sys.argv[1]).rule_version.rsplit("+", 1)[-1])
PY
}

# The rule_version hash covers every detection setting, so these two pin the change exactly:
# only a Pi running the ADR-023 rules is touched, and only into the ADR-025 rules.
FROM_RULES=d200d123
TO_RULES=ae6f48a3

wait_healthy() {
    echo "==> waiting for a healthy heartbeat (up to 90 s)"
    local since
    since=$(date '+%F %T')
    for _ in $(seq 1 30); do
        sleep 3
        if systemctl is-active --quiet vigil-edge \
            && journalctl -u vigil-edge --since "$since" -o cat \
                | grep -q "heartbeat: camera=True detector=True"; then
            journalctl -u vigil-edge --since "$since" -o cat | grep "heartbeat" | tail -1
            echo "==> healthy"
            return 0
        fi
    done
    echo "!! no healthy heartbeat within 90 s" >&2
    systemctl status vigil-edge --no-pager -l | tail -15 >&2
    return 1
}

if [[ "${1:-}" == "--undo" ]]; then
    [[ -d "$STATE/site" ]] || { echo "nothing to undo ($STATE missing)" >&2; exit 1; }
    echo "==> restoring the previous code and config"
    rm -rf "$SITE"/vigil_edge "$SITE"/vigil_edge-*.dist-info
    cp -a "$STATE/site/." "$SITE/"
    install -o root -g vigil -m 0640 "$STATE/vigil.toml" "$CONF"
    effective "$VENV/bin/python" "$CONF"
    systemctl restart vigil-edge
    wait_healthy
    exit 0
fi

if grep -q '^steady_onset_seconds' "$CONF"; then
    echo "already applied (steady_onset_seconds is in $CONF)"
    exit 0
fi

echo "==> currently running"
effective "$VENV/bin/python" "$CONF"
current=$(rules "$VENV/bin/python" "$CONF")
if [[ "$current" != "$FROM_RULES" ]]; then
    echo "!! running rules are $current, expected $FROM_RULES: not changing a hand-edited config" >&2
    exit 1
fi

echo "==> writing the new settings to a temporary copy"
new=$(mktemp)
trap 'rm -f "$new"' EXIT
python3 - "$CONF" "$new" <<'PY'
import re
import sys

src, dst = sys.argv[1], sys.argv[2]
expect = {"onset_seconds": 25.0, "slow_rhythm_hz": 1.8}
replace = {
    "onset_seconds": "onset_seconds = 15.0       # uneven motion (ADR-025)\n",
    "slow_rhythm_hz": "slow_rhythm_hz = 1.0          # ADR-021, lowered by ADR-025\n",
    "single_region_onset_seconds": (
        "steady_rhythm = 0.65          # a window this periodic is steady, like scratching (ADR-025)\n"
        "uneven_min_share = 0.5        # share of uneven windows needed to alert at onset_seconds\n"
        "steady_onset_seconds = 40.0   # otherwise wait this long\n"
    ),
    "multi_region_extent": "",
    "multi_region_min_share": "",
}
out, section, seen, end = [], None, set(), None
for line in open(src):
    header = re.match(r"\s*\[([^\]]+)\]", line)
    if header:
        if section == "detectors.convulsion":
            end = len(out)
        section = header.group(1).strip()
    key = re.match(r"\s*([A-Za-z_]+)\s*=\s*([^#\s]+)", line)
    if section == "detectors.convulsion" and key and key.group(1) in replace:
        k, v = key.groups()
        if k in expect and float(v) != expect[k]:
            sys.exit(f"!! {k} is {v}, expected {expect[k]}: not changing a hand-edited config")
        seen.add(k)
        line = replace[k]
    out.append(line)
if section == "detectors.convulsion":
    end = len(out)
if end is None:
    out.append("\n[detectors.convulsion]\n")
    end = len(out)
# Settings the file left at their defaults: add the new values at the end of the section.
while end > 0 and not out[end - 1].strip():
    end -= 1
added = [replace[k] for k in ("onset_seconds", "slow_rhythm_hz", "single_region_onset_seconds")
         if k not in seen]
out[end:end] = added
open(dst, "w").write("".join(out))
PY
diff -u "$CONF" "$new" || true

echo "==> checking the new settings with the new code (service still running)"
effective python3 "$new" "$REPO/services/edge/src"
target=$(rules python3 "$new" "$REPO/services/edge/src")
if [[ "$target" != "$TO_RULES" ]]; then
    echo "!! new rules would be $target, expected $TO_RULES: nothing changed" >&2
    exit 1
fi

echo "==> saving the current code and config for --undo"
rm -rf "$STATE"
mkdir -p "$STATE/site"
cp -a "$SITE"/vigil_edge "$SITE"/vigil_edge-*.dist-info "$STATE/site/"
cp -p "$CONF" "$STATE/vigil.toml"
cp -p "$CONF" "/etc/vigil/vigil.toml.bak-$(date +%F)-adr023"

echo "==> installing the new code and config"
"$VENV/bin/pip" install --quiet --no-deps --upgrade "$REPO/services/edge"
install -o root -g vigil -m 0640 "$new" "$CONF"
effective "$VENV/bin/python" "$CONF"

echo "==> restarting"
systemctl restart vigil-edge
if ! wait_healthy; then
    echo "!! undo with: sudo $0 --undo" >&2
    exit 1
fi
