# Vigil

Vigil is an experimental, local-first camera monitor that watches a dog for **possible seizure-like movement**. A Raspberry Pi 3 B+ analyzes video from an Arducam Camera Module 3 and saves a short clip when sustained rhythmic movement triggers an incident. A separate detector logs **possible vomiting** for evaluation. The two detectors work independently.

<img src="public/Vigil.webp" alt="The Vigil monitoring unit with its Raspberry Pi and camera" width="560">

Vigil can miss episodes and raise false alarms. It has no medical validation. Use it alongside human supervision and a veterinarian-approved response plan.

## Project status

The latest deployment notes are dated November 30, 2026.

| Phase | Progress |
| --- | --- |
| 0–1 · Foundation and offline detection | Complete. The analyzer, incident rules, and replay tools run locally. Synthetic scenarios provide a regression baseline. |
| 2 · Raspberry Pi integration | The deployed unit passed its camera benchmark and 24-hour soak. Over 61 hours it sustained at least 14.94 fps with zero dropped frames or service restarts. It reached 67.7 °C and soft-throttled. Improved airflow and the hardware fault checklist are still pending. |
| 3 · Backend and notifications | The Pi syncs incidents and health reports to hosted Supabase. Event clip upload, authorized viewing, family notification fan-out, reminders, and admin-only offline notices are implemented. SMS uses a mock provider. Twilio toll-free verification was resubmitted November 30. Live texts require verification and owner approval. |
| 4 · Family dashboard | Planned. The public [Vigil Alerts site](https://lawrencedegoma.github.io/Vigil/) explains SMS enrollment and privacy. The private React dashboard for incident review is still to come. |
| 5 · Validation and pilot | Planned. The unattended pilot awaits further false-alert evaluation, fault testing, and owner review. |

The deployed rule requires 25 seconds of sustained movement. On replay it flagged the one recorded episode after 25.4 seconds. In about 56 hours of observation with that rule, a long scratching bout also triggered an urgent incident. Shorter episodes can be missed, and a single recorded episode cannot establish detection accuracy. The possible-vomiting detector runs in shadow mode on the Pi, logging detections with both alerts and shadow clip recording disabled. [Detection results and limitations](docs/DETECTION.md) · [Pi benchmarks and soak logs](docs/benchmarks/README.md)

## What leaves the Pi

Continuous footage stays on the device. A rolling buffer captures the lead-in to an incident, and local detection continues during network outages. The Pi queues incident events for delivery when connectivity returns.

With clip upload enabled, only clips from alerted incidents go to private Supabase Storage. The backend checks household membership before issuing a five-minute viewing link. Only administrators can request a download link or preserve a clip beyond normal retention. [Backend and clip access](supabase/README.md)

## Run locally

From the repository root, use `uv` and Make to try the detector on synthetic input. On macOS, install `uv` with `brew install uv`.

```bash
make setup     # Install Python 3.11 and the edge development dependencies
make check     # Run Ruff, strict mypy, and pytest
make demo      # Generate a synthetic scenario, analyze it, and run evaluation
```

Replay a local recording, run the synthetic evaluation, or simulate the long-running service with these commands.

```bash
make analyze VIDEO=data/private/clip.mp4 ARGS="--plot --overlay"
make analyze VIDEO=data/private/phone.mov ARGS="-c config/handheld.toml --plot --overlay"
make evaluate  # Run the synthetic regression scenarios
make simulate  # Run the service on looping synthetic input until Ctrl-C
```

The analyzer writes a summary, event log, and window scores under `runs/`. The optional overlay contains the original footage. Keep recordings, overlays, phone numbers, and credentials private. The repository ignores `data/`, `runs/`, and `.env`.

The local backend checks require npm and a running Docker engine.

```bash
make backend-setup   # Install pinned tools and start local Supabase
make backend-check   # Check Edge Functions and run Deno and database tests
make sms-dry-run     # Exercise alerts, reminders, and clip delivery with mock SMS
```

## Documentation

- [Design specification](docs/DESIGN.md) and [decision log](docs/DECISIONS.md) cover the architecture, privacy boundaries, and detector settings.
- [Detection notes](docs/DETECTION.md) explain the motion rules, false alerts, and how to label and replay footage.
- [Raspberry Pi setup](docs/PI_SETUP.md) covers installation, service operation, and fault checks. [Benchmark results](docs/benchmarks/README.md) record measurements from the deployed unit.
- [Supabase backend](supabase/README.md) documents device ingestion, clip permissions, and notification dispatch.
