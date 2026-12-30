"""Run many decision rules over cached window features (round-2 experiments).

A job is one view of one clip: (clip, difference threshold, perturbation, window-grid
shift in frames, visible interval or None). Window features are computed once per job
and cached on disk; every rule is then replayed over them, which is cheap.
"""

from __future__ import annotations

import os
import pickle
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Any

import numpy as np

from .data import RESEARCH, get_clip
from .proto import FrameTable, compute_windows
from .rules import Rule, decide
from .runner import context, frame_table
from .v2 import V2, visible_only

WINCACHE = RESEARCH / "wincache"


@dataclass(frozen=True)
class Job:
    clip: str
    thr: int = 14
    pert: str = "base"
    shift: int = 0
    cell: tuple[float, float] | None = None  # visible interval (clip time)
    proto: str = "v2"  # v2 | v3 | v3l | v4 | v4l (feature set)

    @property
    def key(self) -> str:
        cell = f"__v{self.cell[0]:.1f}-{self.cell[1]:.1f}" if self.cell else ""
        return f"{self.clip}__{self.pert}__s{self.shift}{cell}"


def make_proto(job: Job) -> V2:
    if job.proto == "v2":
        return V2(job.thr)
    from .v3 import V3, V3L
    from .v4 import V4, V4L

    return {"v3": V3, "v3l": V3L, "v4": V4, "v4l": V4L}[job.proto](job.thr)


def windows(job: Job, unseal: bool = False) -> tuple[list[dict[str, Any]], Any]:
    """Window features for a job (disk cached) and the clip's configuration."""
    clip = get_clip(job.clip, unseal=unseal)
    ctx = context(clip)
    proto = make_proto(job)
    st = (clip.path / "gray.npy").stat()
    stamp = f"{st.st_mtime_ns}:{st.st_size}"
    path = WINCACHE / proto.window_key(ctx) / f"{job.key}.pkl"
    if path.is_file():
        try:
            with path.open("rb") as fh:
                got = pickle.load(fh)
            if got["stamp"] == stamp:
                return got["windows"], ctx.config
        except (OSError, EOFError, KeyError, pickle.UnpicklingError):
            pass
    tb = frame_table(proto, clip, ctx, job.pert)
    if job.cell is not None:
        held = visible_only(tb.t, tb.f, *job.cell)
        lo = int(np.searchsorted(tb.t, job.cell[0]))
        hi = min(max(int(np.searchsorted(tb.t, job.cell[1], side="right")), lo + 1), tb.t.size)
        for k in held:
            if k.startswith("cellsig") and k != "cellsig":
                held[k][:lo] = held[k][lo]
                held[k][hi:] = held[k][hi - 1]
        tb = FrameTable(tb.t, held)
    if job.shift:
        tb = tb.slice(job.shift, len(tb))
    tb.f.update(proto.prepare(tb.t, tb.f))
    wins = compute_windows(proto, ctx, tb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("wb") as fh:
        pickle.dump({"stamp": stamp, "windows": wins}, fh)
    os.replace(tmp, path)
    return wins, ctx.config


def _run(args: tuple[Job, Sequence[Rule], bool, bool, bool]) -> dict[str, Any]:
    import cv2

    cv2.setNumThreads(1)
    job, rules, unseal, keep, light = args
    wins, cfg = windows(job, unseal)
    out: dict[str, Any] = {"job": job, "rules": {},
                           "t_end": np.array([w["t_end"] for w in wins])}  # fmt: skip
    for r in rules:
        if r.thr != job.thr:
            continue
        alerts, close, kept = decide(r, cfg, wins)
        res: dict[str, Any] = {
            "alerts": [(a.t, a.onset) for a in alerts],
            "closeness": close,
            "n_active": sum(int(w["active"] > 0) for w in kept),
        }
        if not light:
            res.update(
                active=np.array([w["active"] > 0 for w in kept], bool),
                strong=np.array([w["strong"] > 0 for w in kept], bool),
                sup=[w["suppressed"] for w in kept],
                score=np.array([w["score"] for w in kept], np.float32),
            )
        if keep:
            res["windows"] = kept
        out["rules"][r.name] = res
    return out


def run(jobs: Sequence[Job], rules: Sequence[Rule], *, unseal: bool = False,
        keep_windows: bool = False, light: bool = False,
        procs: int = 4) -> list[dict[str, Any]]:  # fmt: skip
    """Every rule on every job with a matching threshold. Order follows ``jobs``."""
    args = [(j, rules, unseal, keep_windows, light) for j in jobs]
    if procs <= 1:
        return [_run(a) for a in args]
    with ProcessPoolExecutor(procs) as pool:
        return list(pool.map(_run, args, chunksize=2))
