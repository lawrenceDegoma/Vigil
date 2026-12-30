"""Round-3 additions on top of ``v2`` (own module so that v2's caches stay valid).

``V3``  same frame stage as V2 (shares its frame cache). Extra window features:
          travel_rel   net travel of the moving region divided by the region's own size
                       (median bounding-box diagonal in the window): a subject paddling
                       in place moves its motion centroid by less than its own size,
                       whatever its size in the frame;
          ar_fast_ad   active ratio against a noise-adaptive floor: the larger of the
                       lowered floor and four times the median motion of the 30 s that
                       ended 10 s ago (pre-existing, stationary flicker raises it; an
                       event does not raise its own floor before it can alert).
``V3L`` adds 7 px and 9 px cell signals and ``lock`` with one constant moved +/-15 %
        at a time (robustness check of the cue's internal constants).
"""

from __future__ import annotations

import hashlib
from typing import Any

import cv2
import numpy as np

from . import lock as lk
from .proto import Block, ClipContext, FrameFn, FrameOut, code_hash
from .v2 import V2, WINDOW_CODE
from .v2_frames import HAND_SHRINK

AD_FLOOR = 0.00032
AD_FACTOR = 4.0
AD_SPAN = (40.0, 10.0)  # seconds before now: from, to

# name -> (lock keyword changes, cell size, window length in frames relative to 75)
LOCK_VARIANTS: dict[str, dict[str, Any]] = {
    "box-": {"box": 4},
    "box+": {"box": 6},
    "en-": {"min_energy": 0.0425},
    "en+": {"min_energy": 0.0575},
    "lo-": {"band": (2.38, 5.5)},
    "lo+": {"band": (3.22, 5.5)},
    "hi-": {"band": (2.8, 4.675)},
    "hi+": {"band": (2.8, 6.325)},
    "len-": {"frames": 0.85},
    "len+": {"frames": 1.15},
    "cell-": {"cell": 7},
    "cell+": {"cell": 9},
}


def _grid(gray: np.ndarray, cell: int) -> np.ndarray:
    h, w = gray.shape
    rows, cols = h // cell, w // cell
    return cv2.resize(gray[: rows * cell, : cols * cell], (cols, rows),
                      interpolation=cv2.INTER_AREA).astype(np.float32)  # fmt: skip


def registered(small: np.ndarray, tf: np.ndarray, cell: int) -> tuple[np.ndarray, np.ndarray]:
    """``v2.registered_cells`` with the cell size as a parameter."""
    n, h, w = small.shape
    mid = n // 2
    mats = np.zeros((n, 3, 3))
    step = np.zeros((n, 3, 3))
    for i in range(n):
        m = np.eye(3)
        m[:2] = tf[i]
        m[:2, 2] *= HAND_SHRINK
        step[i] = m
    mats[mid] = np.eye(3)
    for i in range(mid + 1, n):
        mats[i] = mats[i - 1] @ np.linalg.inv(step[i])
    for i in range(mid - 1, -1, -1):
        mats[i] = mats[i + 1] @ step[i + 1]
    rows, cols = h // cell, w // cell
    out = np.zeros((n, rows, cols), np.float32)
    valid = np.ones((rows, cols), bool)
    ones = np.full((h, w), 255, np.uint8)
    for i in range(n):
        warp = cv2.warpAffine(small[i], mats[i][:2], (w, h), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_REPLICATE)  # fmt: skip
        cover = cv2.warpAffine(ones, mats[i][:2], (w, h), flags=cv2.INTER_NEAREST)
        out[i] = _grid(warp, cell)
        valid &= _grid(cover, cell) >= 254.5
    return out, valid


class V3(V2):
    name = "v3"
    extra_code: tuple[str, ...] = ("v3.py",)

    def window_key(self, ctx: ClipContext) -> str:
        sig = f"{ctx.config.window!r}|{code_hash(WINDOW_CODE)}|{code_hash(self.extra_code)}"
        return f"{self.frame_key(ctx)}-{self.name}{hashlib.sha256(sig.encode()).hexdigest()[:8]}"

    def prepare(self, t: np.ndarray, f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        out = super().prepare(t, f)
        m = f["motion_fraction"]
        floor = np.full(t.size, AD_FLOOR)
        for i in range(t.size):
            lo = np.searchsorted(t, t[i] - AD_SPAN[0])
            hi = np.searchsorted(t, t[i] - AD_SPAN[1])
            if hi - lo >= 30:
                floor[i] = max(AD_FLOOR, AD_FACTOR * float(np.median(m[lo:hi])))
        out["_afloor"] = floor
        out["_idx"] = np.arange(t.size)
        self._table = f
        return out

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        out = super().window_features(block, ctx)
        f = block.f
        out["ar_fast_ad"] = float(np.mean(f["motion_fraction"] > f["_afloor"]))
        out["ad_floor"] = float(f["_afloor"].max())
        reg = f["region"]
        ok = ~np.isnan(reg[:, 0])
        size = float(np.median(np.hypot(reg[ok, 2], reg[ok, 3]))) if ok.sum() >= 6 else 0.0
        out["region_size"] = size
        out["travel_rel"] = float(out["travel"] / size) if size > 0 else 0.0
        return out


class V3L(V3):
    name = "v3l"

    def frame_key(self, ctx: ClipContext) -> str:
        return super().frame_key(ctx) + "-c79"

    def frame_extractor(self, ctx: ClipContext) -> FrameFn:
        base = super().frame_extractor(ctx)
        hand = bool(self.motion_cfg(ctx).stabilize)

        def fn(gray: np.ndarray, t: float) -> FrameOut | None:
            out = base(gray, t)
            if out is not None and not hand:
                out["cellsig7"] = _grid(gray, 7)
                out["cellsig9"] = _grid(gray, 9)
            return out

        return fn

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        out = super().window_features(block, ctx)
        f = block.f
        t = block.t
        fs = (len(t) - 1) / float(t[-1] - t[0]) if len(t) > 1 else 0.0
        moving = out["act_fast"] > 0 or out["lock"] > 0
        n = len(f["_idx"])
        for name, var in LOCK_VARIANTS.items():
            if not moving:
                out[f"lock_{name}"] = 0.0
                continue
            cell = var.get("cell", 8)
            hi = int(f["_idx"][-1]) + 1
            lo = max(0, hi - round(n * var.get("frames", 1.0)))
            tab = self._table
            if "small" in tab:
                x, valid = registered(tab["small"][lo:hi], tab["tf"][lo:hi], cell)
            else:
                x, valid = tab["cellsig" if cell == 8 else f"cellsig{cell}"][lo:hi], None
            kw = {k: v for k, v in var.items() if k in ("box", "min_energy", "band")}
            out[f"lock_{name}"] = lk.lock(x, fs, valid=valid, **kw).lock
        return out
