"""Evaluate prototypes on clips: start offsets, false alerts, near misses, perturbations.

Scoring rules (kept deliberately simple and stated in every report):

* Positive clip, start offset ``t0``: the detector is given only the frames from
  ``interval start + t0`` on ("the camera first sees the subject t0 seconds into the
  episode"). It counts as detected when an alert is raised no later than
  ``interval end + grace`` (grace 5 s = one analysis window). Latency is measured from
  ``interval start + t0``, i.e. from the first moment the detector could see it.
* Negative clip: every alert is a false alert. ``closeness`` (0..1) is the prototype's
  own measure of how near it came (for onset rules: longest run / required duration).
* Ensemble: the same clip under each perturbation, and at each window-grid phase
  (``phases``: the first k frames after the cut are dropped, k = 1..phases-1, which moves
  the 0.5 s window grid relative to the movement). Report fractions, not a yes/no: the
  phase on the device depends on when the service started.

Frame features are cached on disk per (frame extractor, clip, perturbation); the frame
function runs only the first time. Start offsets slice the cached features, which is
exact for extractors with at most about a second of memory.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .baseline import RULESETS, Baseline
from .data import FEATCACHE, Clip, get_clip
from .perturb import PERTURBATIONS, perturbed
from .proto import (
    ClipContext,
    FrameTable,
    Prototype,
    compute_windows,
    extract_frames,
    run_decisions,
)

GRACE = 5.0


def make_prototype(spec: str) -> Prototype:
    """``adr025`` / ``adr023``, ``cfg:<name>:<overrides>``, or ``file.py:factory``."""
    if spec in RULESETS:
        return Baseline(spec)
    if spec.startswith("cfg:"):  # cfg:<name>:<key=value>;<key=value>... on top of adr025
        _, name, sets = spec.split(":", 2)
        return Baseline(name, tuple(x for x in sets.split(";") if x))
    target, _, attr = spec.partition(":")
    if target.endswith(".py"):
        path = Path(target).resolve()
        mod_spec = importlib.util.spec_from_file_location(path.stem, path)
        assert mod_spec is not None and mod_spec.loader is not None
        module = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(module)
    else:
        module = importlib.import_module(target)
    proto = getattr(module, attr or "make")()
    assert isinstance(proto, Prototype), f"{spec} did not return a Prototype"
    return proto


def context(clip: Clip) -> ClipContext:
    cfg = clip.config()
    h, w = clip.gray.shape[1:]
    return ClipContext(clip.name, clip.kind, (w, h), float(cfg.source.target_fps), cfg)


def frame_table(
    proto: Prototype, clip: Clip, ctx: ClipContext, pert: str = "base", *, cache: bool = True
) -> FrameTable:
    """Per-frame features of ``clip`` under ``pert`` (disk cached)."""
    st = (clip.path / "gray.npy").stat()
    stamp = f"{st.st_mtime_ns}:{st.st_size}"
    path = FEATCACHE / proto.frame_key(ctx) / f"{clip.name}__{pert}.npz"
    if cache:
        hit = FrameTable.load(path, stamp)
        if hit is not None:
            return hit
    k = int(ctx.config.preprocess.blur_kernel)
    frames, ts = perturbed(pert, clip.gray, clip.raw if clip.has_raw else None, clip.ts, k)
    table = extract_frames(proto.frame_extractor(ctx), frames, ts)
    table.f = {k_: v for k_, v in table.f.items() if not k_.startswith("_")}
    if cache:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp.npz")
        table.save(tmp, stamp)
        os.replace(tmp, path)
    return table


@dataclass
class Row:
    proto: str
    clip: str
    domain: str
    group: str
    label: str  # positive | negative
    pert: str
    offset: float  # seconds into the positive interval (-1: whole clip)
    visible: float  # seconds of the episode left to see from the offset (-1: n/a)
    detected: int
    latency: float  # nan when not detected / not applicable
    n_alerts: int
    closeness: float
    alert_times: str


def _fmt(alerts: Sequence[Any]) -> str:
    return " ".join(f"{a.t:.1f}" for a in alerts)


def evaluate_clip(
    specs: Sequence[str],
    name: str,
    perts: Sequence[str],
    offset_step: float,
    unseal: bool = False,
    grace: float = GRACE,
    phases: int = 1,
) -> tuple[list[Row], dict[str, float]]:
    """All rows for one clip (run inside a worker process)."""
    import cv2

    cv2.setNumThreads(1)
    clip = get_clip(name, unseal=unseal)
    ctx = context(clip)
    rows: list[Row] = []
    timing = {"frames_s": 0.0, "windows_s": 0.0, "decide_s": 0.0}
    tables: dict[tuple[str, str], FrameTable] = {}
    wins: dict[tuple[str, str, float], list[dict[str, Any]]] = {}

    def table_for(proto: Prototype, pert: str) -> FrameTable:
        key = (proto.frame_key(ctx), pert)
        if key not in tables:
            t0 = time.perf_counter()
            tb = frame_table(proto, clip, ctx, pert)
            tb.f.update(proto.prepare(tb.t, tb.f))
            tables[key] = tb
            timing["frames_s"] += time.perf_counter() - t0
        return tables[key]

    def windows_for(proto: Prototype, pert: str, start: float, stop: float | None,
                    phase: int = 0) -> list[Any]:  # fmt: skip
        wk = proto.window_key(ctx)
        key = (wk or f"{proto.name}-{proto.frame_key(ctx)}", pert, start, phase)
        if key not in wins:
            t0 = time.perf_counter()
            tb = table_for(proto, pert)
            if start > -1:
                tb = tb.since(start)
            if phase:  # move the window grid: drop frames AFTER the cut
                tb = tb.slice(phase, len(tb))
            wins[key] = compute_windows(proto, ctx, tb, stop_after=stop)
            timing["windows_s"] += time.perf_counter() - t0
        return wins[key]

    label = "positive" if clip.positive else "negative"
    for spec in specs:
        proto = make_prototype(spec)

        def add(pert: str, offset: float, visible: float, det: int, lat: float, res: Any) -> None:
            name = proto.name  # noqa: B023
            row = Row(name, clip.name, clip.domain, clip.group, label, pert, offset, visible,
                      det, lat, len(res.alerts), res.closeness, _fmt(res.alerts))  # fmt: skip
            rows.append(row)

        members = [("base", "base", 0), *((p, p, 0) for p in perts),
                   *((f"phase{k}", "base", k) for k in range(1, phases))]  # fmt: skip
        for label_, pert, phase in members:
            t0 = time.perf_counter()
            res = run_decisions(proto, ctx, windows_for(proto, pert, -1.0, None, phase))
            timing["decide_s"] += time.perf_counter() - t0
            if not clip.positive:
                add(label_, -1.0, -1.0, int(bool(res.alerts)), float("nan"), res)
                continue
            for a, b in clip.positives:
                offsets = [0.0]
                if label_ == "base":
                    offsets = list(np.arange(0.0, b - a - 1.0, offset_step))
                for off in offsets:
                    start = a + off
                    if off == 0.0 and a <= clip.ts[0] + 1e-6:
                        w = windows_for(proto, pert, -1.0, None, phase)  # same frames
                    else:
                        w = windows_for(proto, pert, start, b + grace, phase)
                    t0 = time.perf_counter()
                    r = run_decisions(proto, ctx, w, stop_after=b + grace)
                    timing["decide_s"] += time.perf_counter() - t0
                    hit = [x for x in r.alerts if x.t <= b + grace]
                    lat = hit[0].t - start if hit else float("nan")
                    add(label_, float(off), b - start, int(bool(hit)), lat, r)
    return rows, timing


def rows_to_dicts(rows: Sequence[Row]) -> list[dict[str, Any]]:
    return [asdict(r) for r in rows]


def default_perturbations() -> list[str]:
    from .perturb import EXTRA

    return [p for p in PERTURBATIONS if p not in EXTRA]
