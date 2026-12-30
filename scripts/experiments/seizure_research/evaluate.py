"""Evaluate detector prototypes on the development clips (sealed clips need --unseal).

  uv run --project services/edge python scripts/experiments/seizure_research/evaluate.py \
      --proto adr025,adr023                      # baselines, all development clips
      --proto path/to/my_proto.py:make           # any Prototype factory
      --clips seizure1 bridge                    # name substrings
      --no-perturb / --perts noise,jpeg          # ensemble control
      --verify                                   # baseline == cached production replay?

Prints one table per prototype and writes every row to a CSV (private results folder).
See srlib/runner.py for the scoring rules.
"""

from __future__ import annotations

import argparse
import csv
import math
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
from srlib.data import RESEARCH, Clip, load_clips
from srlib.runner import (
    GRACE,
    Row,
    context,
    default_perturbations,
    evaluate_clip,
    frame_table,
    make_prototype,
    rows_to_dicts,
)

RESULTS = RESEARCH / "agents" / "dev" / "results"


def select(clips: list[Clip], pats: list[str]) -> list[Clip]:
    if not pats:
        return clips
    return [c for c in clips if any(p in c.name or p == c.domain for p in pats)]


def _rng(vals: list[float]) -> str:
    vals = [v for v in vals if not math.isnan(v)]
    if not vals:
        return "-"
    lo, hi = min(vals), max(vals)
    return f"{lo:.1f}" if hi - lo < 0.05 else f"{lo:.1f}-{hi:.1f}"


def print_tables(rows: list[Row], perts: list[str]) -> None:
    by: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r.proto][r.clip].append(r)
    for proto, clips in by.items():
        print(f"\n=== {proto} ===")
        pos = {c: rs for c, rs in clips.items() if rs[0].label == "positive"}
        neg = {c: rs for c, rs in clips.items() if rs[0].label == "negative"}
        if pos:
            print("POSITIVE clips (latency from the first visible frame; "
                  f"alert must come by episode end + {GRACE:g} s)")  # fmt: skip
            print(f"{'clip':<30} {'domain':<12} {'lat@0':>6} {'offsets':>8} {'min-vis-hit':>11} "
                  f"{'max-vis-miss':>12} {'ens.det':>8} {'ens.lat':>10}  missed-in")  # fmt: skip
            for c, rs in sorted(pos.items(), key=lambda kv: (kv[1][0].domain, kv[0])):
                base = [r for r in rs if r.pert == "base"]
                ens = [r for r in rs if r.offset == 0.0]  # base, perturbations, phases
                r0 = next(r for r in base if r.offset == 0.0)
                hit = [r for r in base if r.detected]
                miss = [r for r in base if not r.detected]
                lat0 = f"{r0.latency:.1f}" if r0.detected else "MISS"
                mvh = f"{min(r.visible for r in hit):.0f}" if hit else "-"
                mvm = f"{max(r.visible for r in miss):.0f}" if miss else "-"
                ed = f"{sum(r.detected for r in ens)}/{len(ens)}" if ens else "-"
                missed = ",".join(r.pert for r in ens if not r.detected)
                print(f"{c:<30} {rs[0].domain:<12} {lat0:>6} {len(hit):>3}/{len(base):<4} "
                      f"{mvh:>11} {mvm:>12} {ed:>8} {_rng([r.latency for r in ens]):>10}  "
                      f"{missed}")  # fmt: skip
        if neg:
            print("NEGATIVE clips (every alert is a false alert; closeness 1 = alerted)")
            print(f"{'clip':<30} {'domain':<12} {'alerts':>6} {'close':>6} {'ens.alerting':>12} "
                  f"{'ens.close':>10}  alerted-in")  # fmt: skip
            for c, rs in sorted(neg.items(), key=lambda kv: (kv[1][0].domain, kv[0])):
                r0 = next(r for r in rs if r.pert == "base")
                ens = list(rs)  # base, perturbations and window phases alike
                ea = f"{sum(r.detected for r in ens)}/{len(ens)}" if ens else "-"
                ec = f"{max(r.closeness for r in ens):.2f}" if ens else "-"
                alerted = ",".join(r.pert for r in ens if r.detected)
                print(f"{c:<30} {rs[0].domain:<12} {r0.n_alerts:>6} {r0.closeness:>6.2f} "
                      f"{ea:>12} {ec:>10}  {alerted}")  # fmt: skip
        print("summary by domain:")
        doms = sorted({rs[0].domain for rs in clips.values()})
        for d in doms:
            p0 = [next(r for r in rs if r.pert == "base" and r.offset == 0.0)
                  for rs in pos.values() if rs[0].domain == d]  # fmt: skip
            n0 = [next(r for r in rs if r.pert == "base")
                  for rs in neg.values() if rs[0].domain == d]  # fmt: skip
            parts = []
            if p0:
                parts.append(f"positives detected {sum(r.detected for r in p0)}/{len(p0)}"
                             f" (latency {_rng([r.latency for r in p0])} s)")  # fmt: skip
            if n0:
                fr = [float(np.mean([r.detected for r in rs]))
                      for rs in neg.values() if rs[0].domain == d]  # fmt: skip
                parts.append(f"negative clips alerting at phase 0: "
                             f"{sum(r.detected for r in n0)}/{len(n0)}; mean alert fraction over "
                             f"phases and perturbations {np.mean(fr):.3f}")  # fmt: skip
            print(f"  {d:<12} " + "; ".join(parts))
    print(f"\nensemble = base, {', '.join(perts)}, plus the other window-grid phases")


def verify(clips: list[Clip]) -> int:
    """Does the adr025 baseline reproduce the cached production replay exactly?"""
    from srlib.perturb import blur
    from srlib.proto import compute_windows, run_decisions

    bad = 0
    proto = make_prototype("adr025")
    for clip in clips:
        if not (clip.path / "result.json").is_file():
            continue
        ctx = context(clip)
        tb = frame_table(proto, clip, ctx, cache=False)
        tb.f.update(proto.prepare(tb.t, tb.f))
        ref = clip.frames()
        dmax = max(
            float(np.nanmax(np.abs(tb.f[k] - ref[k]))) if tb.f[k].size else 0.0
            for k in ("motion_fraction", "flow_magnitude", "global_motion", "cells", "centroid")
        )
        res = run_decisions(proto, ctx, compute_windows(proto, ctx, tb))
        dec = proto.decider(ctx)
        for w in res.windows:
            dec.update(w["t_end"], dict(w))
        want = [(i["onset"], i["opened"]) for i in clip.result().get("incidents", [])]
        got = [(a.onset, a.t) for a in res.alerts]
        mirror = [(a.onset, a.t) for a in dec.mirror_alerts]
        refw = clip.windows()
        wmax = float(np.max(np.abs(np.array([w["score"] for w in res.windows]) - refw["score"])))
        raw_ok = "-"
        if clip.has_raw:
            k = int(ctx.config.preprocess.blur_kernel)
            idx = np.linspace(0, len(clip.ts) - 1, 12).astype(int)
            raw_ok = str(all(np.array_equal(blur(np.asarray(clip.raw[i]), k), clip.gray[i])
                             for i in idx))  # fmt: skip
        ok = np.allclose(want, got) and np.allclose(mirror, got) and dmax < 1e-9 and wmax < 1e-9
        ok = ok and len(want) == len(got) == len(mirror)
        bad += not ok
        print(f"{'OK  ' if ok else 'DIFF'} {clip.name:<24} alerts {len(got)} (cache {len(want)}, "
              f"mirror FSM {len(mirror)})  max frame-feature diff {dmax:.1e}  "
              f"max window-score diff {wmax:.1e}  blur(raw)==gray {raw_ok}")  # fmt: skip
    print(f"{'all clips reproduce' if not bad else f'{bad} clips differ'}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--proto", default="adr025,adr023")
    ap.add_argument("--clips", nargs="*", default=[], help="name substrings or a domain")
    ap.add_argument("--perts", default=None, help="comma list (default: all)")
    ap.add_argument("--no-perturb", action="store_true")
    ap.add_argument("--offset-step", type=float, default=2.0)
    ap.add_argument("--phases", type=int, default=8, help="window-grid phases (1 = off)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--unseal", action="store_true", help="include the sealed test set")
    ap.add_argument("--only-sealed", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    clips = select(load_clips(unseal=args.unseal, only_sealed=args.only_sealed), args.clips)
    if args.verify:
        return verify([c for c in clips if c.domain not in ("bridge-fixed", "bridge-hand")])
    specs = args.proto.split(",")
    perts = [] if args.no_perturb else (
        args.perts.split(",") if args.perts else default_perturbations()
    )  # fmt: skip
    no_raw = [c.name for c in clips if perts and not c.has_raw]
    if no_raw:
        print(f"no raw.npy, ensemble skipped for: {', '.join(no_raw)}")
    t0 = time.perf_counter()
    rows: list[Row] = []
    timing: dict[str, float] = defaultdict(float)
    with ProcessPoolExecutor(args.jobs) as pool:
        futs = {
            pool.submit(evaluate_clip, specs, c.name, perts if c.has_raw else [],
                        args.offset_step, args.unseal, GRACE, args.phases): c.name
            for c in sorted(clips, key=lambda c: -len(c.ts))
        }  # fmt: skip
        for fut in as_completed(futs):
            r, tm = fut.result()
            rows.extend(r)
            for k, v in tm.items():
                timing[k] += v
    print_tables(rows, perts)
    out = args.out or RESULTS / ("_".join(Path(s.split(":")[0]).stem for s in specs) + ".csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    dicts: list[dict[str, Any]] = rows_to_dicts(rows)
    with out.open("w", newline="") as fh:
        wr = csv.DictWriter(fh, dicts[0].keys())
        wr.writeheader()
        wr.writerows(dicts)
    cpu = ", ".join(f"{k} {v:.0f}" for k, v in timing.items())
    print(f"\n{len(clips)} clips, {len(rows)} rows -> {out}")
    print(f"wall {time.perf_counter() - t0:.0f} s (cpu: {cpu})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
