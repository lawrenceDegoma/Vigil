#!/usr/bin/env bash
# Render scripts/opt-in-script-image.html to site/opt-in-script.png (the Twilio
# toll-free "opt-in image"). Needs Google Chrome. Refuses to render placeholders.
set -euo pipefail
cd "$(dirname "$0")/.."
src=scripts/opt-in-script-image.html
if grep -q PLACEHOLDER "$src"; then
  echo "error: $src still contains a PLACEHOLDER" >&2
  exit 1
fi
chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
"$chrome" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 \
  --window-size=860,630 --screenshot="$PWD/site/opt-in-script.png" "file://$PWD/$src" 2>/dev/null
echo "wrote site/opt-in-script.png"
