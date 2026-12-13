# apps/web — Vigil portal (Phase 4)

Mobile-first React + TypeScript + Vite site for household members: open and past alerts,
clip playback, acknowledging, notes, and monitor status. Design: "Moonlight" (cool slate at
night, amber only for things that need attention; a grey-paper variant follows the phone's
light mode), Newsreader headings with Hanken Grotesk text, each alert shown as a timeline,
answers in a bar at the bottom of the phone screen. Decisions: ADR-026; research notes in
`docs/design/portal-design-research.md`.

- **Sign-in:** Google only, through Supabase Auth. Sign-ups are off: a Google account works
  only if its verified address matches a member Supabase already knows (Supabase links the
  Google identity to that user). Anyone else sees "This Google account isn't on the list".
- **Authorization** is enforced by Supabase (RLS, the `incident_action` / `set_clip_preserved`
  RPCs, the `clip-url` function). Hidden buttons are convenience only. Family members get no
  text-delivery records; only admins can download or keep clips.
- **Clips** load only when someone taps "Watch the clip"; links last 5 minutes. Nobody can be
  stopped from recording their screen.
- **Hosting:** GitHub Pages under `/Vigil/app/` (`.github/workflows/pages.yml`). Routes live
  in the URL hash, so the static host needs no rewrites.

## Local development (fake data only)

Needs the local Supabase stack (`make backend-setup`) and ffmpeg.

```bash
cd apps/web
npm ci
npm run dev:seed        # fake household: Alex (admin), Sam (family), Kim (no household);
                        # writes .env.development.local (gitignored) with a throwaway password
npm run dev:functions   # local Edge Functions (clip links); mock SMS
npm run dev             # http://localhost:5173 — "Local test stack only" sign-in buttons
```

`npm run dev:seed -- --quiet` (nothing open) and `-- --offline` (monitor stopped checking in)
show the other home screens. The test sign-in exists only on the dev server: Vite drops it
from builds, `vite.config.ts` refuses to build with `VITE_DEV_LOGIN` set, and the Pages
workflow fails if it finds it in the output.

## Checks

```bash
npm run typecheck && npm test   # unit: time/wording/route helpers
npm run e2e                     # Playwright (system Chrome) against the local stack:
                                # screens per role + server-side refusals
```

## Production build

The Pages workflow builds with two repository **variables** (not secrets; both are public in
the browser by design): `VIGIL_SUPABASE_URL` and `VIGIL_SUPABASE_PUBLISHABLE_KEY`. Without
them it publishes `site/` only.

Hosted Supabase settings the portal needs (dashboard, done by the owner):
- Authentication → Sign In / Providers → **Google** on, with the client ID and secret from a
  Google Cloud OAuth client (redirect URI `https://<ref>.supabase.co/auth/v1/callback`).
- **Allow new users to sign up: off.** Email provider may be turned off once Google works.
- URL Configuration → Site URL and Redirect URLs: `https://lawrencedegoma.github.io/Vigil/app/`.
- Edge Function secret `VIGIL_APP_URL=https://lawrencedegoma.github.io` (CORS for `clip-url`).
- `VIGIL_PORTAL_TEXT=yes` once the portal works: alert texts to members who have signed in
  with Google end with "Details and clip in the Vigil portal." (never a link).
