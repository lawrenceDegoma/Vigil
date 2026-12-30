# Seizure-detection research tools

Offline experiment platform for the detection investigation. Nothing here is imported by
the edge service, and nothing here changes production code: it only imports `vigil_edge`.
All footage, caches, results and clip names live under gitignored `data/private/research/`.
Results from these tools are exploratory measurements on a very small data set, not
accuracy claims.

Run everything with `uv run --project services/edge python scripts/experiments/seizure_research/<script>`.

## Layout

| File | Purpose |
|---|---|
| `build_cache.py` | Replays clips through the real pipeline once and caches the analysis frames (`gray.npy`, pre-blur `raw.npy`), timestamps, production frame/window features and the production result. |
| `evaluate.py` | Runs prototypes on all development clips in parallel: detection and latency for many start offsets, false alerts per negative clip, near-miss margin, perturbation ensemble; prints a table and writes a CSV. `--verify` checks the baseline against the cached production replay. |
| `gates.py` | For a clip or time span, which production gate fails (activity floor, persistence, intensity, rhythm, suppressions) and the alert latency. |
| `bridge.py` | Domain bridging. `stab`: stabilise a handheld video on the scene or on the subject. `transplant`: paste the stabilised subject at a chosen size onto real fixed-camera background footage (plus frozen controls). `shake`: the reverse, a fixed-camera clip seen through a measured handheld camera path. |
| `bench_proto.py` | ms/frame and ms/window here, plus a Raspberry Pi 3 B+ **estimate** and peak extra memory. |
| `srlib/data.py` | Clip registry, labels, sealed-set guard. |
| `srlib/proto.py` | Prototype interface: causal per-frame function -> per-window features -> decision logic -> alert times; a mirror of the production onset logic with a "closeness" margin. |
| `srlib/baseline.py` | The deployed rules (`adr025`) and the previous ones (`adr023`) as prototypes, using the real detector and incident state machine. |
| `srlib/perturb.py` | Small resize, noise, brightness, JPEG/H.264 recompression, time shift. |
| `srlib/primitives.py` | Posture-independent feature primitives: per-cell spectra, phase and coherence, grouping of rhythmic cells into parts, autocorrelation and cycle regularity, spectral entropy, frequency drift, low-frequency share, bouts and pauses, background-model silhouette, flow-direction coherence. |
| `srlib/stabilise.py`, `srlib/bench.py`, `srlib/runner.py` | Stabilisation, benchmarking, evaluation plumbing. |
| `tests/` | Unit tests on synthetic signals (`uv run --project services/edge pytest scripts/experiments/seizure_research/tests`). |

## Sealed clips

`data/private/research/sealed.txt` lists held-out clips. Every loader refuses them (and
anything derived from them) and fails closed if the list is missing. They are only opened
with an explicit `--unseal`, which must be a deliberate, one-off decision by the lead.

## Typical use

```bash
S=scripts/experiments/seizure_research
uv run --project services/edge python $S/build_cache.py                 # development clips only
uv run --project services/edge python $S/evaluate.py --verify           # baseline == production replay
uv run --project services/edge python $S/evaluate.py                    # adr025 + adr023 tables
uv run --project services/edge python $S/evaluate.py --proto "cfg:onset12:detectors.convulsion.onset_seconds=12"
uv run --project services/edge python $S/evaluate.py --proto my_proto.py:make --no-perturb
uv run --project services/edge python $S/bridge.py transplant --sizes 70,98,140 --controls
uv run --project services/edge python $S/bridge.py shake
uv run --project services/edge python $S/gates.py --clips <name>
uv run --project services/edge python $S/bench_proto.py --proto adr025
```

A prototype is a subclass of `srlib.proto.Prototype`; `--proto file.py:factory` loads one.
`cfg:<name>:<key=value;key=value>` is the production pipeline with config overrides.
Frame features are cached per prototype version, clip and perturbation.

## Scoring rules

- A positive interval counts as detected if an alert arrives by its end plus 5 s. Latency
  is measured from the first frame the prototype sees (start offsets cut the beginning
  off, as if monitoring started mid-episode).
- A negative clip counts once if it raises any alert. "Closeness" is the largest fraction
  of the required onset that any candidate reached (1.0 = alerted).
- The ensemble column is the number of perturbed copies that alert. A result that flips
  under these perturbations is not a stable result.

## Round-2 additions

- `srlib/v2_frames.py`, `srlib/v2.py`: one feature set for many rules. Per frame: the
  production motion features, lagged-difference fractions at 2-5 frames, and 8 px grey
  cell means. Per window: the production window features, active ratios for several
  channels and floors, the local "lock" cue, cell agreement, slow-motion share and an
  interior-peak rhythm measure. `srlib/lock.py` holds the cue code (`lock`, `FastLock`,
  `agreement`).
- `srlib/rules.py`: `Rule` is the deployed convulsion score and onset logic with its
  knobs exposed; the defaults reproduce the deployed rules exactly (tested). A selector
  only chooses between the short and the long onset and never suppresses a window.
- `srlib/r2.py`: `Job` (clip, difference threshold, perturbation, window phase, visible
  interval) and `run(jobs, rules)`; window features are cached per job on disk.
- Window phase: dropping the first k frames (k = 0..7) after any cut moves the 0.5 s
  window grid. `evaluate.py --phases 8` and `Job(shift=k)` do this; results are reported
  as fractions over phases. The `shift` perturbation does not move the grid after a cut.
- Cache keys contain the constructor parameters, the preprocess and motion settings and
  a hash of the feature code, so a code or parameter change never reuses old features.
  `preprocess.`/`source.` overrides are refused for cached clips (render a new clip).
- The sealed list must exist, be non-empty and match its `#expect N` line, otherwise
  loading fails. Opening a sealed clip on purpose is written to a private log.
- `bridge.py`: extra analysis widths, partial views (rectangles in subject lengths),
  contrast gain, and null controls (dog-free ground, re-filmed still picture, frozen
  subject). Region and ground positions live in the private pose file.

## Round 3 additions

- `srlib/rules.py`: `Rule(recent=N, recent_share=s)` uses `RecentFSM`: the short onset
  also opens when at least `s * N` seconds of strong active windows ended within the
  last `N` seconds, whatever the candidate held before. It can only make an alert
  earlier. `lock_key`, `ar_key` and `travel_key` choose which window feature a rule
  reads, so one cached feature set serves many variants.
- `srlib/v3.py`: `V3` adds a noise-adaptive activity floor and travel relative to the
  size of the moving region; `V3L` adds the lock cue with one internal constant changed
  at a time (box, energy floor, band edges, window length, cell size). Select with
  `Job(proto="v3")` or `Job(proto="v3l")`.
- `srlib/lockfast.py`: `ExactLock` returns the reference lock value (differences at
  rounding level, tested) at about half the cost: spectra only for cells that can win,
  detrend and window as one matrix, frame median removed once per frame.
- Splices: joining two clips at the feature level (cell signal offset so it is
  continuous, motion region moved onto the same place) avoids the appear/disappear
  artefact of joining pictures, which ends the candidate and hides the effect studied.

## Round 4 additions

- `srlib/v4.py`: `V4` adds `lock15` (lock with the locked spot holding at least 0.15 of
  the oscillation energy; `lock15-`/`lock15+` at -/+15 %) and `lock2*` (the best lock of
  a second, non-overlapping spot at another rate; tried once, not adopted). `V4L` adds
  `lock15` with one other internal constant changed. `Job(proto="v4")`.
- `Rule(lock2_key=..., lock2_cut=...)`: optional "two separate steady spots are not one
  scratch" test (off by default).
- Permanent suite cells (rendered by a private script): a steady bar beside a real
  episode, and synthetic paddling with limbs in unison, in pairs, in mixed phase and
  each at its own rate.

## Review rounds

`docs/REVIEW_LOOP.md` describes the loop. `fetch_round.py` copies new alert clips,
`label_round.py` is a local labelling page, `review_round.py` scores a round with the
frozen rules. `srlib/both.py` is the agreement rule (ADR-028).

## Known limits

- Transplanted clips keep the subject's own lighting and softness, and stabilisation
  leaves some residual motion; frozen-subject controls measure the floor.
- The reverse bridge upsamples a small picture, so it is softer than a real close-up.
- The Pi estimate in the benchmark uses a single calibration point.
