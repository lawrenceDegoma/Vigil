#!/usr/bin/env bash
# Phase 3 gate: end-to-end SMS dry run on the LOCAL Supabase stack with the
# mock SMS provider. Never sends real messages (SMS_PROVIDER is forced to mock).
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE=supabase/functions/.env.local
LOG=$(mktemp -t vigil-functions)
SECRET_FILE=$(mktemp -t vigil-secret)

npx supabase status >/dev/null 2>&1 || npx supabase start

# Throwaway secret for this run; the env file is gitignored.
openssl rand -hex 24 > "$SECRET_FILE"
# Local stack keys (well-known local development values, not secrets).
eval "$(npx supabase status -o env 2>/dev/null | grep -E '^(ANON_KEY|SERVICE_ROLE_KEY|API_URL)=')"
{
  echo "VIGIL_PUBLIC_SUPABASE_URL=${API_URL}"
  echo "SMS_PROVIDER=mock"
  echo "SMS_REPLIES_ENABLED=yes"
  echo "TWILIO_AUTH_TOKEN=local-test-token"  # fake: signs test replies only
  echo "TWILIO_REPLY_URL=${API_URL}/functions/v1/sms-reply"
  echo "VIGIL_DISPATCH_SECRET=$(cat "$SECRET_FILE")"
  echo "VIGIL_APP_URL=http://localhost:5173"
} > "$ENV_FILE"

npx supabase functions serve --env-file "$ENV_FILE" > "$LOG" 2>&1 &
SERVE_PID=$!
cleanup() {
  kill "$SERVE_PID" 2>/dev/null || true
  wait "$SERVE_PID" 2>/dev/null || true
  rm -f "$SECRET_FILE"
}
trap cleanup EXIT

echo "waiting for edge functions..."
# Every function boots lazily; wait until each answers (401 = up and refusing us).
for fn in dispatch device-ingest clip-upload clip-url sms-reply; do
  for _ in $(seq 1 60); do
    code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:54321/functions/v1/$fn" || true)
    if [ "$code" = "401" ]; then break; fi
    sleep 1
  done
done

VIGIL_DISPATCH_SECRET=$(cat "$SECRET_FILE") E2E_API_URL="$API_URL" E2E_ANON_KEY="$ANON_KEY" \
  E2E_SERVICE_KEY="$SERVICE_ROLE_KEY" npx deno test \
  --config supabase/functions/deno.json --allow-net --allow-env --allow-read --allow-write \
  --allow-run=uv,ffmpeg \
  supabase/tests/e2e/

# Privacy check: logs may contain masked numbers (+1555***0901), never full ones.
if grep -Eq '\+1555555[0-9]{4}|\+15555550[0-9]{3}' "$LOG"; then
  echo "FAIL: full phone number found in function logs" >&2
  exit 1
fi
echo "OK: no full phone numbers in function logs ($(grep -c 'mock sms' "$LOG" || true) mock sends logged)"
