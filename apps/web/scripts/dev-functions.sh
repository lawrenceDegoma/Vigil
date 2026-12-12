#!/usr/bin/env bash
# Serve the Edge Functions locally for the portal (clip-url), mock SMS only.
set -euo pipefail
cd "$(dirname "$0")/../../.."
ENV_FILE=supabase/functions/.env.local
eval "$(npx supabase status -o env 2>/dev/null | grep -E '^API_URL=')"
{
  echo "VIGIL_PUBLIC_SUPABASE_URL=${API_URL}"
  echo "SMS_PROVIDER=mock"
  echo "VIGIL_DISPATCH_SECRET=$(openssl rand -hex 24)"
  echo "VIGIL_APP_URL=http://localhost:5173"
} > "$ENV_FILE"
exec npx supabase functions serve --env-file "$ENV_FILE"
