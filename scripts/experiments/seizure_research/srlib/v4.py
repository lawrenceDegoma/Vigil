"""Round-4 features on top of ``v3`` (own module so that earlier caches stay valid).

``V4``  ``lock`` with a higher minimum energy share for the locked spot (0.15 and
        +/-15 % of it): a small steady spot beside a larger irregular movement no
        longer makes the window scratch-like. Also ``lock2``: the best lock among
        spots that do not overlap the locked spot and sit at a clearly different
        rate (a scratch is one limb; two separate steady spots at different rates
        are not one scratch).
``V4L`` adds ``lock15`` with one other internal constant moved +/-15 % at a time.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import lock as lk
from .proto import Block, ClipContext, FrameFn, FrameOut
from .v2 import registered_cells
from .v3 import LOCK_VARIANTS, V3, _grid, registered

ENERGY = {"": 0.15, "-": 0.1275, "+": 0.1725}
PAIR_DF = {"a": 0.5, "b": 0.3}  # Hz between the two rates


def profile(x: np.ndarray, fs: float, valid: np.ndarray | None = None,
            band: tuple[float, float] = lk.SCRATCH_BAND, box: int = 5, fmin: float = 1.0,
            nfft: int = 256) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:  # fmt: skip
    """Per cell: lock ratio, its rate, and the cell's share of the oscillation energy.

    The same arithmetic as ``lock.lock``; the maximum of the ratio over cells with a
    share of at least ``min_energy`` is that function's value (tested).
    """
    n = x.shape[0]
    if n < 16 or fs <= 0:
        return None
    xp = lk.prepare(x, valid)
    freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
    keep = freqs >= fmin
    p = np.abs(np.fft.rfft(xp, nfft, axis=0)[keep]) ** 2
    f = freqs[keep]
    e = float(p.sum())
    if e <= 0:
        return None
    s = lk._box(p, box)
    tot = s.sum(axis=0)
    idx = np.flatnonzero((f >= band[0]) & (f <= band[1]))
    fstar = f[idx[np.argmax(s[idx], axis=0)]]
    near = np.abs(f[:, None, None] - fstar[None]) <= 2.0 * fs / n + 1e-9
    ratio = np.minimum(1.0, (s * near).sum(axis=0) / np.maximum(tot, 1e-30))
    return ratio, fstar, tot / e


def pick(prof: tuple[np.ndarray, np.ndarray, np.ndarray] | None, min_energy: float,
         df: float = 0.0, box: int = 5) -> tuple[float, float, float]:  # fmt: skip
    """(lock, its rate, lock2) at one energy share. ``lock2`` is 0 when ``df`` is 0."""
    if prof is None:
        return 0.0, 0.0, 0.0
    ratio, fstar, share = prof
    ok = share >= min_energy
    if not ok.any():
        return 0.0, 0.0, 0.0
    r1 = np.where(ok, ratio, 0.0)
    a, b = np.unravel_index(int(np.argmax(r1)), r1.shape)
    best, hz = float(r1[a, b]), float(fstar[a, b])
    if df <= 0:
        return best, hz, 0.0
    rows, cols = np.indices(ratio.shape)
    apart = np.maximum(np.abs(rows - a), np.abs(cols - b)) >= box
    other = ok & apart & (np.abs(fstar - hz) >= df)
    return best, hz, float(ratio[other].max()) if other.any() else 0.0


class V4(V3):
    name = "v4"
    extra_code: tuple[str, ...] = ("v3.py", "v4.py")

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        out = super().window_features(block, ctx)
        f, t = block.f, block.t
        fs = (len(t) - 1) / float(t[-1] - t[0]) if len(t) > 1 else 0.0
        prof = None
        if out["act_fast"] > 0 or out["lock"] > 0:
            if "cellsig" in f:
                x, valid = f["cellsig"], None
            else:
                x, valid = registered_cells(f["small"], f["tf"])
            prof = profile(x, fs, valid)
        for tag, m in ENERGY.items():
            for name, df in PAIR_DF.items():
                best, _hz, second = pick(prof, m, df)
                out[f"lock2{name}{tag}"] = second
            out[f"lock15{tag}"] = best
        out["lock15_hz"] = pick(prof, ENERGY[""])[1]
        return out


class V4L(V4):
    name = "v4l"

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
        f, t = block.f, block.t
        fs = (len(t) - 1) / float(t[-1] - t[0]) if len(t) > 1 else 0.0
        moving = out["act_fast"] > 0 or out["lock"] > 0
        n = len(f["_idx"])
        for name, var in LOCK_VARIANTS.items():
            if name.startswith("en"):
                continue
            if not moving:
                out[f"lock15_{name}"] = 0.0
                continue
            cell = var.get("cell", 8)
            hi = int(f["_idx"][-1]) + 1
            lo = max(0, hi - round(n * var.get("frames", 1.0)))
            tab = self._table
            if "small" in tab:
                x, valid = registered(tab["small"][lo:hi], tab["tf"][lo:hi], cell)
            else:
                x, valid = tab["cellsig" if cell == 8 else f"cellsig{cell}"][lo:hi], None
            kw = {k: v for k, v in var.items() if k in ("box", "band")}
            out[f"lock15_{name}"] = lk.lock(x, fs, valid=valid, min_energy=ENERGY[""], **kw).lock
        return out
