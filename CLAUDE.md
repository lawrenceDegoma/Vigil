# CLAUDE.md — Vigil

## Mission
Implement [`docs/DESIGN.md`](docs/DESIGN.md) as a privacy-first, experimental **monitoring aid**. The first deployment watches one dog for possible seizures and possible vomiting; the core is subject-agnostic so it could later watch other subjects (e.g. an elderly relative, DESIGN §1.1). Vigil is not a medical device or a substitute for veterinary or medical guidance. Read `docs/DESIGN.md` and [`docs/DECISIONS.md`](docs/DECISIONS.md) before changing code. Never infer that a detected event is a confirmed seizure, or that vomiting reliably predicts one.

## Current stage
- Design accepted by the owner on 2026-11-14 (implementation authorized).
- **Phase 0 — foundation: done.** Repo layout, contracts, config, core interfaces.
- **Phase 1 — offline detection prototype: done** (validated on synthetic footage only — see `docs/DETECTION.md` §5 and ADR-011).
- **Phase 2 — Pi integration: on hardware; gate partly met.** Picamera2 dual-stream source + hardware-encoder circular clip backend, software ring recorder, clip manager, SQLite store/outbox, retention, health/heartbeats, systemd unit + watchdog, maintenance mode, `vigil run|bench|clips|health|maintenance`, installer (`deploy/pi/`), `docs/PI_SETUP.md`. First Pi 3 B+ run 2026-11-16 (Pi OS Trixie, Python 3.13, OpenCV 4.10): camera, install and benchmarks work. Results and gate table: `docs/benchmarks/README.md`. Passed: 14.84 fps, 0.8 % drops, p95 22 ms, 164 MB. Missed: process CPU 66 % (target 60 %; owner decision), throttle flag 0x80000 (heatsink advised). Clip remux played at 2×: fixed (input `-r`) and confirmed on the Pi. Clip finalization stalled capture by 1.5–2.5 s; moved to a worker thread. 300 s re-bench: 14.97 fps, 0 drops, but scene-dependent cost (p95 47 ms, CPU 78 %) and the throttle flag set again; the Phase 2 benchmark gate passes under the owner-accepted ADR-018 criteria; 40 ms / 60 % / throttle are soak warnings. SD card replaced and Pi re-flashed 2026-11-19. Camera mounted in its final position; dog measured at ~54 px uncropped, so deployment uses the analysis crop (ADR-017 note: 640x360 lores, 384 px, dog ~98 px). Crop bench passes ADR-018 (p95 29.5 ms, 0 drops) but the Pi sits about 63 °C soft-throttled with heatsinks and no fan, so airflow is needed before a pilot. Remaining: fan/airflow, measure the dog on the tiled spot, PI_SETUP §5–6 service run, 24 h soak and fault checklist.
- **Phase 3 — backend: in progress.** Hosted Supabase project (Free plan) has migrations 0100–0500 and all four functions deployed, with **mock SMS only**, and the cron job is calling dispatch (2026-11-20). The project ref lives only in gitignored `supabase/.temp/`. Owner decisions 2026-11-20: ADR-010 (b) event-only clip upload; ADR-019 no live phone view; US numbers. Done: Supabase schema/RLS/engine (`supabase/`), Edge Functions `device-ingest` + `dispatch`, mock SMS (Twilio gated by `SMS_LIVE_APPROVED`), edge `sync.py` + `[cloud]` config (off by default), ADR-020. Gate evidence: 63 pgTAP + 50 Deno unit tests; `make sms-dry-run` passes end to end, including the real Python pipeline through local functions. Clip upload/view done (ADR-010 implementation note; `clip_upload.py`, `clip-upload`/`clip-url`; 83 pgTAP, 57 Deno unit, e2e 15 steps). Remaining: device provisioning, hosted deploy + Twilio/toll-free verification (need owner approval and accounts), enable sync on the Pi after the soak.
- **Phase 4 — portal: live (owner confirmed 2026-12-12) at https://lawrencedegoma.github.io/Vigil/app/.** `apps/web` (React + Vite, "Moonlight" design since 2026-12-12, ADR-026): Google sign-in only, alerts list/detail, tap-to-play clips via `clip-url`, acknowledge / false alarm / notes, monitor status; admin-only keep and download. Hosted on GitHub Pages at `/Vigil/app/` (repo variables set, Google sign-in configured). Texts never carry links; with `VIGIL_PORTAL_TEXT=yes`, members who have signed in with Google get "Details and clip in the Vigil portal." (migration `…1100_portal_users`; pushed to hosted 2026-12-11 with `dispatch`/`device-ingest` redeployed and `VIGIL_APP_URL=https://lawrencedegoma.github.io` set for CORS; texts unchanged until `VIGIL_PORTAL_TEXT=yes`). Local work uses fake data only (`npm run dev:seed`). Owner step left, if not yet done: turn on the portal line (`VIGIL_PORTAL_TEXT=yes`). The text-only family member (Yahoo) skips the portal.
- **Soak 1** (benchmarks README): 23 h 21 min, ended early by the owner. Hard gate held (0 drops, ≥14.94 fps, 0 restarts or errors). Warnings: soft-throttled at about 60–66 °C most of the day, CPU 51–70 %, small memory rise (+2 %). 0 convulsion incidents; 79 vomiting shadow detections producing about 415 MB/day of shadow clips.
- **Pi connected to the cloud 2026-11-20 23:19 PST:** device `pi-livingroom` registered (token hash only; token in the Pi's vigil.env, 0640 root:vigil), `[cloud]` enabled, status **online** in Supabase. SMS is still the mock provider; Twilio toll-free verification (sole proprietor) was rejected 2026-11-22 (30445, business info not verifiable); the public program site `site/` went live 2026-11-24 at lawrencedegoma.github.io/Vigil (GitHub Pages, project contact address); the owner resubmitted the verification 2026-11-24 (Account Notifications use case). A Twilio rep asked for changes; addressed 2026-11-30: enrollment confirmation SMS on number add (migrations 0800/0900, mock only), verbal-consent script page + `site/opt-in-script.png` (opt-in image), operator city/state, repo link removed. The owner redid the full toll-free registration and submitted it 2026-11-30 (verbal opt-in, Account Notifications, no opt-in keywords). **Rejected again** (owner reported 2026-12-11: 30445 business info not verifiable, 30489 website not established). That rejection is for one of two toll-free numbers: the owner reports the **other number is approved** (submitted 2026-12-01), so use that one; A2P 10DLC is not needed. **Real SMS is live since 2026-12-11** (owner go-ahead; Twilio secrets in Supabase; test text received). First live alert 2026-12-11 08:51 PST: both contacts texted, with two reminders. Pending: the other contact's consent, then sign-up confirmations to both. **Acknowledge by text (ADR-024)** deployed 2026-12-11: reply 1 = checking, 2 = false alarm (`sms-reply` function, migration 1211001000). Live since 2026-12-11 09:18 PST: Twilio webhook set by the owner, a real reply tested, `SMS_REPLIES_ENABLED=yes`. At go-live, with owner approval: set the submitted HELP text as Twilio's HELP auto-reply, send the confirmation SMS to the existing enabled contacts, then one test alert.
- **First deployed false alert** (DETECTION §5.4): 2026-11-20 23:36, the owner doing push-ups in the box raised an urgent convulsion incident (mock SMS only), now marked false_positive. Push-ups had about 1.5 Hz rhythm against about 3.25 Hz in the real seizure; ADR-021 adopts `slow_rhythm_hz = 1.8`, evaluated on all labelled footage. Rules version: deployed crop config `b0826d99`, **running on the Pi since 2026-11-21 00:12 PST** (owner-run restart). Also added: `vigil test-alert` / `send_test_alert()` (ADR-020 semantics).
- **Second deployed false alert** (DETECTION §5.5): 2026-11-21 13:30, the dog scratching with a hind leg (marked false_positive). Fixed by **ADR-022**: multi-limb evidence (rhythm's spatial spread) keeps the 10 s onset; one-spot rhythm needs 20 s. Evaluated: real seizure still 10.5 s; 0 deployed false alerts; synthetic 5/5. Rules: crop config `334bf782`, **running on the Pi since 2026-11-21 23:54 PST**; camera benchmark run 6 passes (p95 24.8 ms, 0 drops).
- **Soak 2** (benchmarks README): 23 h 35 min with the cloud connected, stopped by the owner to deploy ADR-022. Hard gate held (0 drops, ≥ 14.95 fps, 0 restarts or errors); same thermal and CPU warnings. One false urgent alert (the scratching, above). Still 25 min short of a strict 24 h.
- **Soak 3** (benchmarks README): **≥ 24 h requirement met** (2026-11-21 23:54 PST onward, still running at 61 h; 0 drops, 0 restarts, healthy in every heartbeat; soft-throttled, peak 67.7 °C). But **6 false urgent alerts in 61 h** under ADR-022 (DETECTION §5.7: sitting scratches close to the camera, one belly rub, one lying scratch). **ADR-023: onset 25 s** (both tiers), removes all 6 in replay; real seizure latency 25.4 s. **Running on the Pi since 2026-11-24 13:05 PST** (rules `d200d123`; config backup `vigil.toml.bak-2026-11-24-onset10`).
- All 11 deployed convulsion incidents (2026-11-20 to 2026-12-11) are owner-confirmed false positives and marked `false_positive` in Supabase. Under ADR-023 so far: 3 false alerts in about 17 days (2026-11-25 06:16 and 2026-12-09 23:51, both sitting scratches of about 30 s, DETECTION §5.8–5.9; 2026-12-11 08:51, another scratch of about 34 s, §5.10); owner kept the 25 s onset on 2026-11-26 and again on 2026-12-11.
- **ADR-025 (2026-12-11), running on the Pi since 2026-12-12 12:17 PST** (rules `ae6f48a3`, confirmed on the Pi and in the cloud heartbeat; undo state in `/etc/vigil/adr025-undo`, config backup `vigil.toml.bak-2026-12-12-adr023`): a second real seizure (the owner's shortest, ~30 s; `data/private/SeizureSample2.MP4`) raised no alert under ADR-023 (DETECTION §5.11). New rules: uneven motion alerts at 15 s, steady motion (scratching) at 40 s, slow-rhythm limit 1.0 Hz, held-back candidates logged. Revert with `sudo deploy/pi/apply-adr025.sh --undo`. Known weakness: a steady seizure under ~40 s is missed.
- **ADR-027: silent rule comparison, running on the Pi since 2026-12-24 11:05 PST** (camera benchmark run 7 passed: p95 25.2 ms, 0 drops; undo state in `/etc/vigil/rule-comparison-undo`). ADR-025 alerts as before (same rules `ae6f48a3`); two other rules are only logged (`rule comparison (log only)`). Revert with `sudo deploy/pi/apply-rule-comparison.sh --undo` (about 20 s without monitoring).
- **Camera focus fixed at 0.6 dioptres (about 1.7 m) on the Pi since 2026-12-30 00:28 PST** (`autofocus = "manual"`; backup `vigil.toml.bak-2026-12-30-autofocus`): startup autofocus failed twice in the dark and left the lens at about 11 cm. Image sharpness not yet confirmed by eye.
- **ADR-028, on the Pi since 2026-12-30 (trial counts from 00:28 PST; benchmark run 8):** a third silent rule, `both` (short onset only when the periodicity and `lock` cues agree the motion is unsteady). First 5.5 days of ADR-027: 8 false alerts, `lock` 3 (on pace to fail its limit of 6 in 28 days), DETECTION §5.12. Repeatable process: `docs/REVIEW_LOOP.md`.
- **Next:** watch for false alerts and held-back logs under ADR-025, and the §6 fault checklist; add a fan; shadow clips **turned off on the Pi 2026-11-24** (`recording.record_shadow = false`; detections still logged) until the vomiting detector is improved; the 200 existing shadow clips (1.69 GB) were deleted on the owner's request 2026-11-24 (8 incident clips kept); enable Twilio after approval and the owner's go-ahead; evaluate owner's fixed-vantage negative footage (ADR-013 work); then Phase 3.
- The Pi (`vigil-pi`) is set up with the camera; Vigil is installed but the service hasn't been run for real yet. The owner's ~3 min handheld recording of a real episode is in gitignored `data/private/` with a provisional label file (0–68 s convulsion, visual estimate, awaiting owner confirmation). Three short negative behavior clips (petting/belly rub, chest scratch, chewing) are also there. Findings: `docs/DETECTION.md` §5.1–5.2. Key open problem: per-window motion features can't separate chewing/petting/scratch-reflex from the episode; only duration does. Owner domain knowledge (ADR-013): family steps back during an episode (human contact ⇒ evidence against), and episode paddling is multi-limb vs the one-leg scratch reflex. Fixed-vantage negatives (IMG_3052/3053: resting, petting, walk-through) analyzed in DETECTION §5.3: no convulsion false alerts; but at the wide framing the subject is only ~60 px and episode detection would be marginal → ADR-017 (≥100–120 px on subject; `preprocess.crop`). Scale experiments: `scripts/experiments/scale_transfer.py`. Never commit, upload, or describe identifying details of this footage.

## Phases (owner's numbering — ADR-002)
| Phase | Scope | Gate |
|---|---|---|
| 0 | Repo, contracts, config, interfaces, dev workflow | checks pass |
| 1 | Offline CV pipeline on video/synthetic input, incident FSM, CLI, evaluation harness | reproducible replay + baseline metrics, known failure cases |
| 2 | Picamera2 capture, circular buffer + event clips, systemd, health, Pi 3 benchmark | stable capture, bounded disk, measured FPS/CPU/temp |
| 3 | Supabase auth/RLS/migrations, device ingestion, SMS fan-out + reminders (mock first) | permission tests + SMS dry run pass |
| 4 | React dashboard: health, incidents, clips, acknowledgment, admin settings | responsive, auth-enforced |
| 5 | Fault injection, security tests, validation metrics, pilot | documented limitations, owner go/no-go |

## Fixed requirements — do not silently change
- Continuous 24/7 monitoring with automatic reboot recovery and visible maintenance mode.
- Arducam Camera Module 3 + Raspberry Pi 3 B+ as initial target; do not assume a Pi 3 can run a heavy model. Code must also run on a Pi 5 / mini PC without rewrites.
- Local-first video analysis; no continuous indoor video uploads.
- Independent possible-vomiting early warning and suspected-convulsion urgent alert. Seizure detection must never depend on vomiting detection.
- All authorized family members receive event alerts concurrently.
- One or two SMS reminder rounds for unacknowledged urgent incidents; no automatic calls.
- **Only the administrator** receives monitoring-offline notifications; no daily status messages.
- Family can view authorized clips, acknowledge, respond, resolve; **only admin** can edit settings, download, or preserve clips.
- Event-only recording with pre/post buffers; retention expiry plus disk quota; admin-preserved clips exempt from ordinary expiry.
- Dashboard shows honest `online/degraded/offline/maintenance/unknown` status from fresh heartbeats.
- Mobile-friendly React website for MVP, not native apps. Ring integration stays out of the critical path.

## Repository layout
```text
CLAUDE.md                  # this file
Makefile                   # make setup / check / test / demo
config/                    # example TOML configs (no secrets)
docs/                      # DESIGN.md, DECISIONS.md (ADRs), DETECTION.md
packages/contracts/        # versioned JSON Schemas (incident-event.v1, heartbeat.v1)
services/edge/             # Python edge service (uv project, src layout)
  src/vigil_edge/
    models.py              # immutable in-process data model + enums
    config.py              # strict TOML → dataclass config, rule_version hash
    profiles.py            # subject profiles: severity map + alert wording
    clock.py               # injectable clocks (System/Fake)
    sources/               # FrameSource: video_file, synthetic, live (webcam/paced/looping), picamera2_source (+ hardware clip backend)
    preprocess.py          # resize/grey/blur/ROI mask
    motion.py              # per-frame features: camera motion, diff masks (fast + lagged), region, flow
    windowing.py           # sliding-window features: persistence, spectral rhythm, travel
    detectors/             # Detector base + convulsion (alert) + vomiting (experimental, shadow)
    incidents.py           # incident state machine (persistence, dedup, escalation, recovery)
    pipeline.py            # orchestration, observers, per-stage timing
    outputs.py overlay.py plotting.py   # CSV/JSONL/summary, debug video, timeline PNG
    evaluation.py          # labels + event-level metrics (recall, false alerts, latency)
    contracts.py           # IncidentEvent → incident-event.v1 message
    recording.py           # clip backends (software ring) + ClipManager (pre/post buffer, split, hash)
    store.py               # SQLite: clip index + durable outbox (idempotent, bounded)
    sync.py                # CloudSync: outbox -> device-ingest (at-least-once, backoff, parking; ADR-020)
    clip_upload.py         # ClipUploader: alerted-incident clips -> storage, split into parts (ADR-010)
    retention.py           # pure retention planner (expiry, quota, free-space reserve) + executor
    health.py system.py systemd.py   # heartbeats, host metrics, sd_notify/watchdog
    service.py             # `vigil run`: sessions, reconnect backoff, housekeeping thread, maintenance
    bench.py               # offline + live-camera benchmarks
    cli.py                 # `vigil analyze | evaluate | synth | config | run | bench | clips | health | maintenance`
  tests/                   # unit + integration (synthetic end-to-end); helpers.py builders
supabase/                  # Phase 3 backend (local stack via pinned CLI in package.json; Docker)
  migrations/              # schema, RLS/grants + RPCs, private.* ingestion/notification engine
  functions/               # Deno Edge Functions: device-ingest, dispatch, sms-reply, clip-*; _shared/ logic + unit tests
  tests/database/          # pgTAP: permissions + engine; tests/e2e/: SMS dry run
apps/web/                  # Phase 4 portal: React + Vite, Google sign-in (ADR-026); scripts/dev-seed.ts fake data
site/                      # public Vigil Alerts program pages (SMS terms/privacy/opt-in) -> GitHub Pages
deploy/pi/                 # install.sh, vigil-edge.service (Type=notify, watchdog, hardened), journald limits
scripts/                   # reproducible dev scripts
```

## Commands
```bash
make setup      # uv sync (Python 3.11) incl. plot extra
make check      # ruff + mypy --strict + pytest (~40 s)
make test-fast  # skip slow end-to-end tests
make demo       # synthetic day → analyze (plot+overlay) → synthetic evaluation
make analyze VIDEO=path ARGS="--plot --overlay"   # any video; handheld: -c config/handheld.toml
uv run --project services/edge vigil evaluate --synthetic   # regression baseline
make check-footage   # private labelled clips (data/private/footage.toml): both real seizures must alert
uv run --project services/edge vigil config --set key=value # effective config + rule_version
make simulate   # live service on looping synthetic input (data/edge-sim)
make bench      # offline analysis benchmark (on the Pi: see docs/PI_SETUP.md)
make pi-compat  # full tests on Debian Bookworm arm64 + apt OpenCV 4.6/NumPy 1.24 (Docker) — run before Pi deploys
make backend-setup   # npm ci (pinned supabase CLI 2.122.1 + deno 2.9.6) + local Supabase stack
make backend-check   # deno fmt/lint/check + unit tests + pgTAP database tests
make sms-dry-run     # Phase 3 gate: end-to-end alerts/reminders/offline with the MOCK provider
make web-check       # portal: typecheck + unit tests + build (apps/web; `npm run e2e` needs the local stack)
```

## Conventions
- Python ≥ 3.11 (Pi OS Bookworm). `uv` with committed `uv.lock`. Runtime deps: numpy, opencv-python-headless only; keep it that way unless justified in an ADR.
- `ruff` (lint + format, line length 100) and `mypy --strict` must pass.
- Pipeline stages are separate, independently testable components behind small interfaces; no stage imports a Pi-only module at import time (lazy-import Picamera2).
- Analysis time = stream offsets (seconds); UTC only at contract boundaries (ADR-008).
- Config: TOML, unknown keys rejected, every threshold documented as an experimental default (ADR-004). Detection-relevant settings feed `rule_version`.
- Detectors run in `off`/`shadow`/`alert` mode (ADR-005). Vomiting defaults to `shadow`.
- Generic vocabulary in core code: subject, profile, signal type, detector, severity. Dog-specific text lives in `profiles.py`/config.
- Detectors are stateless window scorers; all temporal logic (persistence, dedup, escalation) lives in `incidents.py`. A candidate confirms only on an *active* window.
- Features are resolution-independent (fractions of frame, frame-widths/s) so thresholds survive resolution/fps changes.
- When changing detection defaults: update `config/vigil.example.toml` (a test enforces it matches defaults), re-run `vigil evaluate --synthetic` and `make check-footage` (every real seizure must still alert), and record the change + data used in an ADR. Synthetic results are regression baselines, never accuracy claims.
- Synthetic scenario tests guard behaviour (no incidents on normal activity; one incident per episode; repeat episodes linked). Don't "fix" a failing scenario test by loosening it without understanding the behaviour change.
- Record non-obvious decisions as ADRs in `docs/DECISIONS.md`.
- Commit each completed phase separately; push to `origin` (github.com/lawrenceDegoma/Vigil).
- Pi runtime deps come from apt (picamera2, OpenCV, NumPy); never let pip replace them (ADR-014). Keep code compatible with NumPy ≥ 1.24 / OpenCV ≥ 4.6.
- Picamera2/libcamera are imported lazily and only in `sources/picamera2_source.py`; test it with fakes. Never hot-plug the CSI camera.
- Service invariants (ADR-015): camera failure ends the session and closes incidents (`stream_end`); watchdog fed only on capture progress or deliberate backoff; maintenance exports nothing; outbox never drops incident events.

## Safety and privacy rules
- Never upload raw living-room video, sample footage, phone numbers, or secrets to third-party services without explicit approval.
- Never commit credentials, `.env`, private clips, or raw recordings (`data/`, `runs/`, video extensions are gitignored). `.env.example` holds placeholders only.
- Least-privilege RLS and server-side authorization; frontend role checks are UX only.
- Family viewing restrictions cannot stop screen recording; do not claim otherwise.
- TLS, short-lived signed access, audit logging, per-device credentials, rate limiting, bounded local queues. No public inbound Pi ports.
- A Pi heartbeat alone does not prove camera/detector health.
- Alerts say **possible vomiting** or **possible seizure-like movement**, never a diagnosis. No automatic treatment advice; emergency guidance must be vet-approved.
- Do not send real SMS or deploy paid cloud services without owner approval. Never fabricate test results, accuracy, or benchmarks.

## Required tests (cumulative)
- Unit: motion features, FSM transitions, cooldown/dedup, retention expiry, disk quota, authorization policies, reminder scheduler, stale heartbeat logic.
- Integration: offline queue replay, device API auth, role enforcement, SMS dry-run fan-out, incident sync, secure clip retrieval.
- Fault injection: power/network loss, camera disconnect, low disk, duplicate/reordered events, delayed SMS provider, Pi restart.
- Evaluation: false alerts per day, detection latency, event-level recall on labeled footage; report dataset size and limitations.
- Soak: ≥ 24 h capture/analysis before any unattended pilot.

## Agent response format
For each implementation task report: **scope**, **design decisions**, **files changed**, **tests run and results**, **security/privacy impact**, **known limitations**, **next gate**. Ask a focused question when a requirement is ambiguous and the answer materially changes scope, security, cost, or functionality.
