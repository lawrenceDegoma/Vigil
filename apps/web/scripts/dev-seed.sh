#!/usr/bin/env bash
# Seed the LOCAL Supabase stack with a fake household for the portal (see dev-seed.ts).
set -euo pipefail
cd "$(dirname "$0")/../../.."
npx supabase status >/dev/null 2>&1 || npx supabase start
eval "$(npx supabase status -o env 2>/dev/null | grep -E '^(API_URL|SERVICE_ROLE_KEY|ANON_KEY|PUBLISHABLE_KEY|DB_URL)=' | sed 's/^/export /')"
npx deno run --config supabase/functions/deno.json --allow-net --allow-env --allow-read --allow-write \
  --allow-run=ffmpeg apps/web/scripts/dev-seed.ts "$@"
