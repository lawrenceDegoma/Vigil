"""Round-2 frame stage (kept in its own module so that the feature cache key only
changes when this code changes).

The production motion stage (optionally with another difference threshold) plus
  * lagged differences against the frame 2..5 frames back (0.13..0.33 s at 15 fps),
    thresholded and cleaned exactly like production's masks: ``lag2``..``lag5``;
  * the 32x16 cell grid of the 4-frame lagged mask: ``lagcells``;
  * the grey-level cell signal: mean grey per 8 px cell (``cellsig``). Handheld clips
    store the frame shrunk to 0.45x and the frame-to-frame camera transform instead;
    the window stage registers the window's frames onto its middle frame first.
"""

from __future__ import annotations

from collections import deque
from typing import Any

import cv2
import numpy as np

from vigil_edge.motion import MotionFeatureExtractor

from .baseline import NAN2, NAN4, SCALARS
from .proto import ClipContext, FrameFn, FrameOut

LAGS = (2, 3, 4, 5)
CELL = 8
HAND_SHRINK = 0.45


def cell_grid(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape
    rows, cols = h // CELL, w // CELL
    return cv2.resize(gray[: rows * CELL, : cols * CELL], (cols, rows),
                      interpolation=cv2.INTER_AREA).astype(np.float32)  # fmt: skip


def make_frame_fn(ctx: ClipContext, mcfg: Any) -> FrameFn:
    """Streaming frame function: production motion stage, lagged masks, cell signal."""
    w, h = ctx.size
    ext = MotionFeatureExtractor(mcfg, np.full((h, w), 255, np.uint8), ctx.fps)
    hist: deque[tuple[np.ndarray, float]] = deque(maxlen=max(LAGS) + 1)
    hand = bool(mcfg.stabilize)
    gx, gy = mcfg.grid
    small = (round(w * HAND_SHRINK), round(h * HAND_SHRINK))
    index = 0

    def fn(gray: np.ndarray, t: float) -> FrameOut | None:
        nonlocal index
        f = ext.process(gray, t, index)
        index += 1
        hist.append((gray, float(cv2.mean(gray)[0]) / 255.0))
        if f is None:
            return None
        out: FrameOut = {k: getattr(f, k) for k in SCALARS}
        out["centroid"] = np.array(f.centroid or NAN2)
        out["region"] = np.array(f.region or NAN4)
        out["cells"] = f.cells
        lagcells = np.zeros((gy, gx), np.float32)
        for k in LAGS:
            frac = f.motion_fraction
            if not hand and len(hist) > k:
                ref, ref_b = hist[-1 - k]
                mask = ext._diff_mask(gray, ref, hist[-1][1], ref_b, ext._roi_bool)
                count = int(np.count_nonzero(mask))
                frac = count / float(w * h)
                if k == 4 and count:
                    s = cv2.resize(mask, (gx * 4, gy * 4), interpolation=cv2.INTER_NEAREST)
                    lagcells = s.reshape(gy, 4, gx, 4).mean(axis=(1, 3), dtype=np.float32)
                    lagcells /= 255.0
            out[f"lag{k}"] = frac
        out["lagcells"] = f.cells if hand else lagcells
        if hand:
            out["small"] = cv2.resize(gray, small, interpolation=cv2.INTER_AREA)
            tf = ext.last_debug.transform if ext.last_debug is not None else None
            out["tf"] = (np.array([[1, 0, 0], [0, 1, 0]], np.float32) if tf is None
                         else tf.astype(np.float32))  # fmt: skip
        else:
            out["cellsig"] = cell_grid(gray)
        return out

    return fn
