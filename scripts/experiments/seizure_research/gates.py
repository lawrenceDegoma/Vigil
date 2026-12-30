"""Why does (or doesn't) the deployed rule fire? Gate-by-gate report for labelled intervals.

For every positive interval of the selected clips (or --span START END on any clip):
  frames>floor   share of frames whose motion_fraction exceeds window.activity_floor
  win active     share of analysis windows that are active (score >= threshold, unsuppressed)
  persist/intens/rhythm   median of the three score factors (each 0..1; score = product)
  blocker        which factor is the smallest most often among inactive windows, or the
                 suppression that blocked them
  alert          latency from the start of the interval, or MISS

  uv run --project services/edge python scripts/experiments/seizure_research/gates.py T-seizure2
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from srlib.data import RESEARCH, Clip, load_clips
from srlib.proto import compute_windows, run_decisions
from srlib.runner import context, frame_table, make_prototype


def gate_report(clip: Clip, a: float, b: float, proto_name: str = "adr025") -> dict[str, Any]:
    proto = make_prototype(proto_name)
    ctx = context(clip)
    tb = frame_table(proto, clip, ctx)
    tb.f.update(proto.prepare(tb.t, tb.f))
    cfg = ctx.config
    inside = (tb.t >= a) & (tb.t <= b)
    mf = tb.f["motion_fraction"][inside]
    res = run_decisions(proto, ctx, compute_windows(proto, ctx, tb))
    wins = [w for w in res.windows if a + cfg.window.seconds * 0.9 <= w["t_end"] <= b]
    blockers: Counter[str] = Counter()
    for w in wins:
        if w["active"]:
            continue
        if w["suppressed"]:
            blockers[w["suppressed"].split("|")[0]] += 1
            continue
        rt = cfg.detectors.convulsion.rhythm_floor
        rt += (1 - rt) * w["c_rhythm"]
        fac = {"persistence": w["c_persistence"], "intensity": w["c_intensity"], "rhythm": rt}
        blockers[min(fac, key=fac.get)] += 1  # type: ignore[arg-type]
    hits = [x for x in res.alerts if a <= x.t <= b + 5.0]

    def med(key: str) -> float:
        return float(np.median([w[key] for w in wins])) if wins else float("nan")

    return {
        "clip": clip.name,
        "span": f"{a:.0f}-{b:.0f}",
        "frames_over_floor": float(np.mean(mf > cfg.window.activity_floor)) if mf.size else 0.0,
        "motion_fraction_median": float(np.median(mf)) if mf.size else 0.0,
        "windows": len(wins),
        "windows_active": float(np.mean([w["active"] for w in wins])) if wins else 0.0,
        "persistence": med("c_persistence"),
        "intensity": med("c_intensity"),
        "rhythm": med("c_rhythm"),
        "periodicity": med("periodicity"),
        "score": med("score"),
        "blocker": ", ".join(f"{k} {v}" for k, v in blockers.most_common(3)) or "-",
        "alert_latency": hits[0].t - a if hits else float("nan"),
        "closeness": res.closeness,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("clips", nargs="*", help="name substrings")
    ap.add_argument("--span", nargs=2, type=float, default=None)
    ap.add_argument("--proto", default="adr025")
    default_out = RESEARCH / "agents" / "dev" / "results" / "gates.csv"
    ap.add_argument("--out", type=Path, default=default_out)
    args = ap.parse_args()
    rows = []
    for clip in load_clips():
        if args.clips and not any(p in clip.name for p in args.clips):
            continue
        spans = [tuple(args.span)] if args.span else clip.positives
        for a, b in spans:
            rows.append(gate_report(clip, a, b, args.proto))
    print(f"{'clip':<32} {'span':>7} {'fr>floor':>8} {'win act':>8} {'pers':>5} {'inten':>5} "
          f"{'rhyth':>5} {'score':>5} {'alert':>6}  blocker (inactive windows)")  # fmt: skip
    for r in rows:
        lat = "MISS" if np.isnan(r["alert_latency"]) else f"{r['alert_latency']:.1f}"
        print(f"{r['clip']:<32} {r['span']:>7} {r['frames_over_floor']:>8.2f} "
              f"{r['windows_active']:>8.2f} {r['persistence']:>5.2f} {r['intensity']:>5.2f} "
              f"{r['rhythm']:>5.2f} {r['score']:>5.2f} {lat:>6}  {r['blocker']}")  # fmt: skip
    if rows:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", newline="") as fh:
            wr = csv.DictWriter(fh, rows[0].keys())
            wr.writeheader()
            wr.writerows(rows)


if __name__ == "__main__":
    main()
