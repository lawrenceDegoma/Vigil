"""Review one round of alert clips: score them with the frozen rules and show why each fired.

Local only. A round is a private list file in ``data/private/research/clips-new/`` with one
``<YYYY-MM-DD-HHMM> <clip id> <sha256>`` line per clip (``fetch_round.py`` copies them). Steps:

  verify   checksums match and every clip has a result for every step below
  render   the analysis frames, on the direct path and on the camera's 640x360 path
  score    the frozen rules at 8 window phases on both paths
  explain  per clip: movement, cues, and which windows counted as scratch-like

New clips are scored with the frozen rules BEFORE anyone designs on them; the result file is
written once per round and never overwritten. Results are exploratory measurements on very
few clips that the live rule selected itself, not accuracy claims.

  uv run --project services/edge python scripts/experiments/seizure_research/review_round.py \
      data/private/research/clips-new/list-<date>.txt
"""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from build_cache import build_from_video
from srlib.both import Both
from srlib.data import BRIDGE, CACHE, RESEARCH, source_videos
from srlib.r2 import Job, run, windows
from srlib.rules import Rule, decide

FEATURES = "v4"
PHASES = 8
ADR023 = Rule("fixed25", onset=25.0, long_onset=25.0, slow_rhythm_hz=1.8)
ADR025 = Rule("alerting")
LOCK = Rule("lock", selector="lock", sel_cut=0.7, lock_key="lock15", slow_cut=0.3,
            recent=15.0, recent_share=0.5)  # fmt: skip
FROZEN = [ADR025, LOCK, Both(), ADR023]  # "both" joined after the first look at round 2026-12-29


def read_round(path: Path) -> list[tuple[str, str]]:
    rows = [ln.split() for ln in path.read_text().splitlines() if ln.strip()]
    return [(f"pi-{r[0]}", r[2]) for r in rows]


def verify(rows: list[tuple[str, str]]) -> None:
    videos = source_videos()
    for name, sha in rows:
        if name not in videos:
            raise SystemExit(f"{name}: clip not found next to the list")
        if hashlib.sha256(videos[name][0].read_bytes()).hexdigest() != sha:
            raise SystemExit(f"{name}: checksum differs from the cloud record")


def render(arg: tuple[str, str]) -> str:
    name, path = arg
    video, kind = source_videos()[name]
    if path == "p1":
        return build_from_video(name, video, kind, CACHE / name)
    meta = {"kind": kind, "domain": "pi-p2", "group": name, "positives": [], "path": "p2"}
    return build_from_video(f"{name}-p2", video, kind, BRIDGE / f"{name}-p2", meta,
                            lores=(640, 360))  # fmt: skip


def score(names: list[str], rules: list[Rule], procs: int) -> dict[str, Any]:
    jobs = [Job(n + p, shift=s, proto=FEATURES)
            for n in names for p in ("", "-p2") for s in range(PHASES)]  # fmt: skip
    out: dict[str, Any] = {r.name: {n: {"p1": 0, "p2": 0, "waits": []} for n in names}
                           for r in rules}  # fmt: skip
    for job, res in zip(jobs, run(jobs, rules, unseal=True, light=True, procs=procs), strict=True):
        path = "p2" if job.clip.endswith("-p2") else "p1"
        for rule, r in res["rules"].items():
            cell = out[rule][job.clip.removesuffix("-p2")]
            cell[path] += bool(r["alerts"])
            cell["waits"] += [round(t - on, 1) for t, on in r["alerts"][:1]]
    return out


def explain(name: str) -> dict[str, Any]:
    """Medians over the windows of the first candidate that the live rule alerted on."""
    wins, cfg = windows(Job(name + "-p2", proto=FEATURES), unseal=True)
    alerts, _, kept = decide(ADR025, cfg, wins)
    _, _, lock = decide(LOCK, cfg, wins)
    onset, at = (alerts[0].onset, alerts[0].t) if alerts else (15.0, 31.0)
    pick = [(a, b) for a, b in zip(kept, lock, strict=True)
            if a["active"] and onset <= a["t_end"] <= at + 0.1]  # fmt: skip
    if not pick:
        return {"onset": onset, "alert": None}
    med = {k: round(float(np.median([a[k] for a, _ in pick])), 3)
           for k in ("dominant_hz", "periodicity", "lock15", "lock15_hz", "low_flow", "act_fast",
                     "travel", "rhythmic_extent", "region_area")}  # fmt: skip
    return {"onset": round(onset, 1), "alert": round(at, 1) if alerts else None,
            "windows": len(pick), **med,
            "uneven_share": round(float(np.mean([a["periodicity"] < 0.65 for a, _ in pick])), 2),
            "locked_share": round(float(np.mean([a["lock15"] >= 0.7 for a, _ in pick])), 2),
            "slow_share_windows": round(float(np.mean([a["low_flow"] >= 0.3 for a, _ in pick])), 2),
            "seizure_like_share": round(float(np.mean([b["strong"] for _, b in pick])), 2),
            }  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("round", type=Path)
    ap.add_argument("--procs", type=int, default=6)
    args = ap.parse_args()
    rows = read_round(args.round)
    verify(rows)
    names = [n for n, _ in rows]
    todo = [(n, "p1") for n in names if not (CACHE / n / "raw.npy").is_file()]
    todo += [(n, "p2") for n in names if not (BRIDGE / f"{n}-p2" / "gray.npy").is_file()]
    with ProcessPoolExecutor(args.procs) as pool:
        for line in pool.map(render, todo):
            print("rendered", line, flush=True)
    result = {"round": args.round.stem, "phases": PHASES,
              "scores": score(names, FROZEN, args.procs),
              "explain": {n: explain(n) for n in names}}  # fmt: skip
    out = RESEARCH / "rounds" / f"{args.round.stem.removeprefix('list-')}.json"
    if out.is_file():
        print(f"{out.name} exists: first-look result kept, showing this run only")
    else:
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(result, indent=1))
    print(
        f"\n{'clip':<20}" + "".join(f"{r.name:>16}" for r in FROZEN) + "   (phases alerting p1, p2)"
    )
    for n in names:
        cells = [result["scores"][r.name][n] for r in FROZEN]
        print(f"{n[3:]:<20}" + "".join(f"{c['p1']:>12}, {c['p2']}" for c in cells))
    print()
    for n in names:
        print(n[3:], json.dumps(result["explain"][n]))


if __name__ == "__main__":
    main()
