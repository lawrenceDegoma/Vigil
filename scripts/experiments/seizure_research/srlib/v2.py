"""Round-2 research prototype: one feature set, many decision rules.

Frame stage: ``v2_frames.py``.

Window stage (``V2.window_features``): production window features, activity statistics
of every channel at several floors, and the local cues from ``lock.py``.

Decisions live in ``rules.py``.
"""

from __future__ import annotations

import dataclasses
import hashlib
from typing import Any

import cv2
import numpy as np

from vigil_edge.windowing import (
    WindowAnalyzer,
    principal_axis_projection,
    spectral_concentration,
)

from . import lock as lk
from .baseline import to_frame_features
from .primitives import interior_peak
from .proto import Block, ClipContext, FrameFn, Prototype, code_hash
from .v2_frames import CELL, HAND_SHRINK, LAGS, cell_grid, make_frame_fn

FRAME_CODE = ("v2_frames.py", "baseline.py", "perturb.py")
WINDOW_CODE = (*FRAME_CODE, "v2.py", "lock.py", "primitives.py", "proto.py")

# The last four floors are +/-15 % of the first and of the fifth (robustness checks).
FLOORS = (0.004, 0.002, 0.001, 0.0005, 0.00032, 0.0034, 0.0046, 0.000272, 0.000368)
CHANNELS = ("fast", *(f"l{k}" for k in LAGS), *(f"m{k}" for k in LAGS))
VERSION = "3"
QUIET_KEYS = (
    "ip_conc", "ip_hz", "ip_conc_m", "ip_hz_m", "low_flow", "low_lag", "conc_lag", "hz_lag",
    "lock", "lock_hz", "lock_energy", "agree", "agree_hz", "agree_cells", "low_gray", "regions",
    "top_share", "agree_mask", "agree_mask_hz", "agree_lagm", "agree_lagm_hz",
)  # fmt: skip


class V2(Prototype):
    name = "v2"

    def __init__(self, diff_threshold: int = 14) -> None:
        self.thr = diff_threshold

    def motion_cfg(self, ctx: ClipContext) -> Any:
        return dataclasses.replace(ctx.config.motion, diff_threshold=self.thr)

    def frame_key(self, ctx: ClipContext) -> str:
        sig = f"{self.motion_cfg(ctx)!r}|{ctx.config.preprocess!r}|{code_hash(FRAME_CODE)}"
        return f"v2-{VERSION}-thr{self.thr}-{hashlib.sha256(sig.encode()).hexdigest()[:10]}"

    def window_key(self, ctx: ClipContext) -> str:
        sig = f"{ctx.config.window!r}|{code_hash(WINDOW_CODE)}"
        return f"{self.frame_key(ctx)}-w{hashlib.sha256(sig.encode()).hexdigest()[:8]}"

    def frame_extractor(self, ctx: ClipContext) -> FrameFn:
        return make_frame_fn(ctx, self.motion_cfg(ctx))

    def prepare(self, t: np.ndarray, f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        return {"_ff": to_frame_features(t, f)}

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        f = block.f
        wf = WindowAnalyzer(ctx.config.window).compute(list(f["_ff"]))
        out: dict[str, Any] = wf.as_dict()
        fs = wf.sample_rate
        fast = f["motion_fraction"]
        for ch in CHANNELS:
            if ch == "fast":
                s = fast
            elif ch[0] == "l":
                s = f[f"lag{ch[1:]}"]
            else:
                s = np.maximum(fast, f[f"lag{ch[1:]}"])
            out[f"act_{ch}"] = float(s.mean())
            for i, floor in enumerate(FLOORS):
                out[f"ar_{ch}_{i}"] = float(np.mean(s > floor))
        bd = np.sort(f["brightness_delta"])
        out["light_2nd"] = float(bd[-2]) if bd.size > 1 else 0.0
        if max(out[f"act_{ch}"] for ch in CHANNELS) == 0.0:
            # Nothing crossed the difference threshold in the whole window: no rule can
            # call it active, so the local cues are not needed.
            out.update(dict.fromkeys(QUIET_KEYS, 0.0))
            return out
        # Rhythm measured with a real local peak, from 0.5 Hz (4f).
        axis = principal_axis_projection(f["flow_dx"], f["flow_dy"])
        out["ip_conc"], out["ip_hz"] = interior_peak(axis, fs, (0.5, 6.0))
        out["ip_conc_m"], out["ip_hz_m"] = interior_peak(f["lag4"], fs, (0.5, 6.0))
        out["low_flow"] = _low_share(axis, fs)
        out["low_lag"] = _low_share(f["lag4"], fs)
        out["conc_lag"], out["hz_lag"] = spectral_concentration(
            f["lag4"].astype(np.float64), fs, ctx.config.window.band_hz
        )
        # Local cues from the grey cell signal.
        if "cellsig" in f:
            x, valid = f["cellsig"], None
        else:
            x, valid = registered_cells(f["small"], f["tf"])
        res = lk.lock(x, fs, valid=valid)
        out.update(lock=res.lock, lock_hz=res.hz, lock_energy=res.energy)
        xp = lk.prepare(x, valid)
        ag = lk.agreement(xp, fs, prepared=True)
        out.update(agree=ag.agreement, agree_hz=ag.hz, agree_cells=ag.cells, low_gray=ag.low_share,
                   regions=ag.regions, top_share=ag.top_share)  # fmt: skip
        for key, grid in (("mask", f["cells"]), ("lagm", f["lagcells"])):
            am = lk.agreement(grid.astype(np.float64), fs)
            out[f"agree_{key}"], out[f"agree_{key}_hz"] = am.agreement, am.hz
        return out


def _low_share(x: np.ndarray, fs: float) -> float:
    n = x.size
    if n < 16 or fs <= 0:
        return 0.0
    t = np.arange(n)
    y = (x - np.polyval(np.polyfit(t, x, 1), t)) * np.hanning(n)
    p = np.abs(np.fft.rfft(y, 256)) ** 2
    fr = np.fft.rfftfreq(256, 1.0 / fs)
    tot = float(p[(fr >= 0.15) & (fr <= 7.0)].sum())
    return float(p[(fr >= 0.15) & (fr < 1.0)].sum()) / tot if tot > 0 else 0.0


def registered_cells(small: np.ndarray, tf: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Handheld window: warp every frame onto the middle one, then take cell means.

    ``tf[i]`` maps frame i-1 to frame i at analysis resolution. Returns the cell stack
    and the mask of cells that are inside every warped frame.
    """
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
    for i in range(mid + 1, n):  # frame i -> mid: undo steps mid+1..i
        mats[i] = mats[i - 1] @ np.linalg.inv(step[i])
    for i in range(mid - 1, -1, -1):  # frame i -> mid: apply steps i+1..mid
        mats[i] = mats[i + 1] @ step[i + 1]
    rows, cols = h // CELL, w // CELL
    out = np.zeros((n, rows, cols), np.float32)
    valid = np.ones((rows, cols), bool)
    ones = np.full((h, w), 255, np.uint8)
    for i in range(n):
        warp = cv2.warpAffine(small[i], mats[i][:2], (w, h), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_REPLICATE)  # fmt: skip
        cover = cv2.warpAffine(ones, mats[i][:2], (w, h), flags=cv2.INTER_NEAREST)
        out[i] = cell_grid(warp)
        valid &= cell_grid(cover) >= 254.5
    return out, valid


# ------------------------------------------------------------- table utilities


def visible_only(t: np.ndarray, f: dict[str, np.ndarray], a: float, b: float) -> dict[str, Any]:
    """The clip as if the subject moved only during [a, b] and was frozen otherwise.

    Valid for transplants on a quiet background, where frames outside the movement show
    no motion at all: motion features are zeroed and the cell signal is held.
    """
    out = {k: v.copy() for k, v in f.items() if not k.startswith("_")}
    lo, hi = int(np.searchsorted(t, a)), int(np.searchsorted(t, b, side="right"))
    hi = min(max(hi, lo + 1), t.size)
    outside = np.ones(t.size, bool)
    outside[lo:hi] = False
    for k in ("motion_fraction", "slow_motion_fraction", "flow_dx", "flow_dy", "flow_magnitude",
              "global_motion", "brightness_delta", "region_area", "cells", "lagcells",
              *(f"lag{j}" for j in LAGS)):  # fmt: skip
        out[k][outside] = 0
    out["centroid"][outside] = np.nan
    out["region"][outside] = np.nan
    if "cellsig" in out:
        out["cellsig"][:lo] = out["cellsig"][lo]
        out["cellsig"][hi:] = out["cellsig"][hi - 1]
    return out
