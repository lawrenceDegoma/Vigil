"""Cache analysis frames and baseline features for private clips (local only).

Writes to gitignored data/private/research/cache/<clip>/:
  gray.npy      uint8 T x H x W, exactly what the motion stage sees (cropped, resized, blurred)
  raw.npy       the same frames before the blur (input of the perturbation ensemble)
  ts.npy        frame timestamps (s)
  frames.npz    per-frame features (+ cells T x 16 x 32)
  windows.csv   deployed-rule window features, score, active, suppression, strong
  result.json   incidents / held-back candidates under the current rules

Usage:
  uv run --project services/edge python scripts/experiments/seizure_research/build_cache.py \
      [--unseal] [name ...]
Without names every development clip is rebuilt. Sealed test clips are refused unless
--unseal is given (only when the lead says so).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from srlib.data import CACHE, KIND_CONFIG, sealed_names, source_videos

from vigil_edge.cli import build_config
from vigil_edge.models import Frame, HeldDetection
from vigil_edge.pipeline import NullObserver, run_pipeline
from vigil_edge.preprocess import Preprocessor
from vigil_edge.sources.video_file import VideoFileSource


class Grab(NullObserver):
    def __init__(self, pre: Preprocessor) -> None:
        self.pre = pre
        self.gray: list[Any] = []
        self.raw: list[Any] = []
        self.ts: list[float] = []

    def on_frame(self, ctx: Any) -> None:
        self.gray.append(ctx.gray.copy())
        small = self.pre.resize(ctx.frame.image)
        self.raw.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small)
        self.ts.append(ctx.frame.timestamp)


class LoresSource:
    """A video seen through the camera's low-resolution stream (resized before the crop)."""

    def __init__(self, inner: VideoFileSource, size: tuple[int, int]) -> None:
        self.inner, self.size = inner, size

    @property
    def fps(self) -> float:
        return self.inner.fps

    @property
    def frame_size(self) -> tuple[int, int]:
        return self.size

    def frames(self) -> Any:
        for f in self.inner.frames():
            yield Frame(f.index, f.timestamp,
                        cv2.resize(f.image, self.size, interpolation=cv2.INTER_AREA))  # fmt: skip

    def close(self) -> None:
        self.inner.close()


def build_from_video(
    name: str,
    video: Path,
    kind: str,
    out: Path,
    meta: dict[str, Any] | None = None,
    lores: tuple[int, int] | None = None,
    keep_raw: bool = True,
) -> str:
    """Run the production pipeline on ``video`` and store the clip directory ``out``.

    ``lores`` first resizes every frame to that size, as the camera's lores stream does.
    """
    cv2.setNumThreads(1)
    files, sets = KIND_CONFIG[kind]
    cfg = build_config(files, sets)
    src: Any = VideoFileSource(video, target_fps=cfg.source.target_fps)
    if lores is not None:
        src = LoresSource(src, lores)
    grab = Grab(Preprocessor(cfg.preprocess, src.frame_size))
    res = run_pipeline(src, cfg, observers=[grab])
    out.mkdir(parents=True, exist_ok=True)
    # Other processes may have these files memory-mapped: replace them atomically.
    for stem, arr in (("gray", grab.gray), ("raw", grab.raw), ("ts", grab.ts)):
        if stem == "raw" and not keep_raw:
            continue
        tmp = out / f"{stem}.tmp.npy"
        np.save(tmp, np.stack(arr) if stem != "ts" else np.array(arr))
        os.replace(tmp, out / f"{stem}.npy")
    if meta is not None:
        (out / "meta.json").write_text(json.dumps(meta, indent=1))
    ff = res.frame_features
    keys = ["timestamp", "motion_fraction", "slow_motion_fraction", "flow_dx", "flow_dy",
            "flow_magnitude", "global_motion", "brightness", "region_area"]  # fmt: skip
    nan2, nan4 = (np.nan,) * 2, (np.nan,) * 4
    np.savez_compressed(
        out / "frames.tmp.npz",
        **{k: np.array([getattr(f, k) for f in ff]) for k in keys},
        centroid=np.array([f.centroid or nan2 for f in ff]),
        region=np.array([f.region or nan4 for f in ff]),
        cells=np.stack([f.cells for f in ff]),
    )
    os.replace(out / "frames.tmp.npz", out / "frames.npz")
    rows = []
    for w in res.windows:
        r = w.result("convulsion")
        assert r is not None
        rows.append({**w.features.as_dict(), "score": r.score, "active": int(r.active),
                     "strong": int(r.strong), "suppressed": "|".join(r.suppressed_by)})  # fmt: skip
    if rows:
        with (out / "windows.csv").open("w", newline="") as fh:
            wr = csv.DictWriter(fh, rows[0].keys())
            wr.writeheader()
            wr.writerows(rows)
    inc = [i for i in res.incidents if i.signal_type.value == "convulsion"]
    held = [o for o in res.outputs if isinstance(o, HeldDetection)]
    info = {
        "rule_version": cfg.rule_version,
        "frames": len(grab.ts),
        "incidents": [
            {
                "onset": i.started_at,
                "opened": i.opened_at,
                "ended": i.ended_at,
                "peak": i.peak_score,
            }
            for i in inc
        ],
        "held": [{"t": h.at, "onset": h.started_at, "strong_share": h.strong_share} for h in held],
    }
    (out / "result.json").write_text(json.dumps(info, indent=1))
    a = "; ".join(
        f"onset {i.started_at:.1f} opened {i.opened_at:.1f} (+{i.opened_at - i.started_at:.1f})"
        for i in inc
    )
    return f"{name:<28} {len(grab.ts):5d} fr  {a or 'no alert'}  held={len(held)}"


def build(name: str) -> str:
    video, kind = source_videos()[name]
    return build_from_video(name, video, kind, CACHE / name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*")
    ap.add_argument("--unseal", action="store_true", help="allow sealed test clips")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    sealed = sealed_names()
    names = args.names or [n for n in source_videos() if n not in sealed]
    blocked = [n for n in names if n in sealed and not args.unseal]
    if blocked:
        raise SystemExit(f"sealed test clips need --unseal: {', '.join(blocked)}")
    with ProcessPoolExecutor(args.jobs) as pool:
        for fut in as_completed([pool.submit(build, n) for n in names]):
            print(fut.result(), flush=True)


if __name__ == "__main__":
    main()
