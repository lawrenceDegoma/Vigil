"""Micro-benchmark for prototypes: ms per frame, ms per window, peak extra memory.

Times are measured on this machine with OpenCV limited to one thread. The Raspberry Pi
3 B+ figure is an ESTIMATE obtained by scaling with one calibration point: the
production motion stage costs about 0.9 ms/frame here and about 16 ms/frame on the Pi
at 384x187 (ratio ~18). NumPy-heavy and OpenCV-heavy code do not slow down by the same
factor, so treat the estimate as a rough guide and measure on the Pi before relying on
it. The reference stage is re-timed on every run, so the ratio follows this machine.
"""

from __future__ import annotations

import time
import tracemalloc
from typing import Any

import cv2
import numpy as np

from .proto import Block, ClipContext, Prototype, extract_frames, iter_windows

PI_MOTION_MS = 16.0  # production motion stage on the Pi 3 B+, 384x187 (benchmarks README)


def _synthetic_frames(n: int, size: tuple[int, int], seed: int = 0) -> np.ndarray:
    """Textured scene with a blob oscillating at 3 Hz (so every stage has work to do)."""
    w, h = size
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(60, 190, (h, w)).astype(np.uint8), (9, 9), 0)
    out = np.empty((n, h, w), np.uint8)
    for i in range(n):
        f = base.copy()
        x = int(w * 0.5 + w * 0.06 * np.sin(2 * np.pi * 3.0 * i / 15.0))
        cv2.ellipse(f, (x, h // 2), (w // 8, h // 6), 0, 0, 360, 230, -1)
        noise = rng.normal(0, 2, f.shape)
        out[i] = cv2.GaussianBlur(np.clip(f + noise, 0, 255).astype(np.uint8), (5, 5), 0)
    return out


def reference_motion_ms(frames: np.ndarray, ctx: ClipContext) -> float:
    from .baseline import motion_frame_fn

    fn = motion_frame_fn(ctx)
    t0 = time.perf_counter()
    for i, f in enumerate(frames):
        fn(f, i / ctx.fps)
    return 1000 * (time.perf_counter() - t0) / len(frames)


def benchmark(proto: Prototype, ctx: ClipContext, frames: np.ndarray | None = None,
              seconds: float = 40.0) -> dict[str, Any]:  # fmt: skip
    """Time ``proto`` on ``frames`` (default: synthetic frames of the clip's size)."""
    cv2.setNumThreads(1)
    if frames is None:
        frames = _synthetic_frames(round(seconds * ctx.fps), ctx.size)
    ts = np.arange(len(frames)) / ctx.fps
    ref = reference_motion_ms(frames, ctx)
    fn = proto.frame_extractor(ctx)
    for f, t in zip(frames[:5], ts[:5], strict=True):  # warm-up
        fn(f, float(t))
    tracemalloc.start()
    t0 = time.perf_counter()
    table = extract_frames(proto.frame_extractor(ctx), frames, ts)
    frame_ms = 1000 * (time.perf_counter() - t0) / len(frames)
    table.f.update(proto.prepare(table.t, table.f))
    spans = iter_windows(table.t, proto.window_seconds, proto.step_seconds)
    dec = proto.decider(ctx)
    per: list[float] = []
    for lo, hi in spans:
        t1 = time.perf_counter()
        w = proto.window_features(Block(table.t[lo:hi], {k: v[lo:hi] for k, v in table.f.items()}),
                                  ctx)  # fmt: skip
        dec.update(float(table.t[hi - 1]), {"t_start": float(table.t[lo]), **w,
                                            "t_end": float(table.t[hi - 1])})  # fmt: skip
        per.append(1000 * (time.perf_counter() - t1))
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ratio = PI_MOTION_MS / ref
    win = np.array(per) if per else np.zeros(1)
    return {
        "prototype": proto.name,
        "size": ctx.size,
        "frames": len(frames),
        "reference_motion_ms": ref,
        "frame_ms": frame_ms,
        "window_ms_median": float(np.median(win)),
        "window_ms_p95": float(np.percentile(win, 95)),
        "pi_ratio_estimate": ratio,
        "pi_frame_ms_ESTIMATE": frame_ms * ratio,
        "pi_window_ms_p95_ESTIMATE": float(np.percentile(win, 95)) * ratio,
        "peak_python_mb": peak / 1e6,  # NumPy buffers included; OpenCV internals are not
    }


def format_report(r: dict[str, Any]) -> str:
    return (
        f"{r['prototype']} at {r['size'][0]}x{r['size'][1]}, {r['frames']} frames\n"
        f"  this machine: {r['frame_ms']:.2f} ms/frame, window {r['window_ms_median']:.2f} ms "
        f"median / {r['window_ms_p95']:.2f} ms p95 (reference motion stage "
        f"{r['reference_motion_ms']:.2f} ms/frame)\n"
        f"  Pi 3 B+ ESTIMATE (x{r['pi_ratio_estimate']:.0f}, one calibration point): "
        f"{r['pi_frame_ms_ESTIMATE']:.0f} ms/frame, window p95 "
        f"{r['pi_window_ms_p95_ESTIMATE']:.0f} ms. Frame budget at 15 fps: 66 ms.\n"
        f"  peak extra Python/NumPy memory while running: {r['peak_python_mb']:.1f} MB"
    )
