"""Local rhythm cues computed from a small grid of grey-level cell signals.

``x`` is always time x rows x cols (float), one mean grey level per cell (8 px cells of
the analysis frame), over one analysis window.

lock        strongest LOCAL steady oscillator: for every cell, the share of the power
            (>= 1 Hz) in its 5x5 neighbourhood that sits within one spectral lobe of the
            neighbourhood's strongest frequency in the scratch band. High for one limb
            beating like a metronome, whatever else moves in the frame.
agreement   share of the oscillation energy in cells whose own strongest frequency is
            within 0.5 Hz of the frame's common frequency. High when everything that
            moves follows one rate.
regions     how many separate areas carry comparable oscillation energy.

``lock`` is the reference implementation (zero-padded FFT); ``lock_fast`` computes the
same quantity from a handful of DFT bins (matrix product, Parseval for the total), which
is what a Raspberry Pi would run.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

SCRATCH_BAND = (2.8, 5.5)
AGREE_BAND = (1.2, 6.5)


def prepare(x: np.ndarray, valid: np.ndarray | None = None) -> np.ndarray:
    """Remove the frame median, a quadratic trend per cell, and apply a Hann window."""
    n = x.shape[0]
    flat = x.reshape(n, -1).astype(np.float64)
    if valid is not None:
        v = valid.reshape(-1)
        flat = flat * v
        med = np.median(flat[:, v], axis=1, keepdims=True) if v.any() else 0.0
        flat = (flat - med) * v
    else:
        flat = flat - np.median(flat, axis=1, keepdims=True)
    t = np.linspace(-1.0, 1.0, n)
    design = np.stack([np.ones(n), t, t * t], axis=1)
    coef, *_ = np.linalg.lstsq(design, flat, rcond=None)
    flat = (flat - design @ coef) * np.hanning(n)[:, None]
    return flat.reshape(x.shape)


def _box(p: np.ndarray, k: int) -> np.ndarray:
    """k x k box sum over the last two axes (zero border)."""
    r = k // 2
    pad = np.pad(p, ((0, 0), (r + 1, r), (r + 1, r)))
    c = pad.cumsum(axis=1).cumsum(axis=2)
    return c[:, k:, k:] - c[:, :-k, k:] - c[:, k:, :-k] + c[:, :-k, :-k]


@dataclass(frozen=True)
class Lock:
    lock: float  # 0..1
    hz: float  # frequency of the locked oscillator
    row: int
    col: int
    energy: float  # total power >= 1 Hz (grey levels squared, arbitrary scale)


def lock(
    x: np.ndarray,
    fs: float,
    band: tuple[float, float] = SCRATCH_BAND,
    box: int = 5,
    min_energy: float = 0.05,
    fmin: float = 1.0,
    nfft: int = 256,
    valid: np.ndarray | None = None,
) -> Lock:
    n = x.shape[0]
    if n < 16 or fs <= 0:
        return Lock(0.0, 0.0, 0, 0, 0.0)
    xp = prepare(x, valid)
    freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
    keep = freqs >= fmin
    p = np.abs(np.fft.rfft(xp, nfft, axis=0)[keep]) ** 2
    f = freqs[keep]
    return _lock_from_power(p, f, 2.0 * fs / n, band, box, min_energy)


def _lock_from_power(
    p: np.ndarray, f: np.ndarray, half_lobe: float, band: tuple[float, float], box: int,
    min_energy: float, tot_cells: np.ndarray | None = None,
) -> Lock:  # fmt: skip
    s = _box(p, box)
    tot = s.sum(axis=0) if tot_cells is None else tot_cells
    e = float(tot.sum()) / (box * box) if tot_cells is not None else float(p.sum())
    if e <= 0:
        return Lock(0.0, 0.0, 0, 0, 0.0)
    idx = np.flatnonzero((f >= band[0]) & (f <= band[1]))
    star = idx[np.argmax(s[idx], axis=0)]  # rows x cols
    fstar = f[star]
    near = np.abs(f[:, None, None] - fstar[None]) <= half_lobe + 1e-9
    num = (s * near).sum(axis=0)
    ok = tot >= min_energy * e
    if not ok.any():
        return Lock(0.0, 0.0, 0, 0, e)
    ratio = np.where(ok, num / np.maximum(tot, 1e-30), 0.0)
    r, c = np.unravel_index(int(np.argmax(ratio)), ratio.shape)
    return Lock(float(min(1.0, ratio[r, c])), float(fstar[r, c]), int(r), int(c), e)


class FastLock:
    """``lock`` from natural-resolution DFT bins only (no zero padding).

    Bins: those below ``fmin`` (to subtract from the Parseval total) and the scratch
    band plus two bins each side. One float32 matrix product per window; cells that
    barely change are skipped. Values differ slightly from ``lock`` because the peak is
    located on a 1/window-length grid.
    """

    def __init__(self, n: int, fs: float, band: tuple[float, float] = SCRATCH_BAND,
                 box: int = 5, min_energy: float = 0.05, fmin: float = 1.0) -> None:  # fmt: skip
        self.n, self.fs, self.band, self.box, self.min_energy = n, fs, band, box, min_energy
        df = fs / n
        k = np.arange(n // 2 + 1)
        f = k * df
        self.low = k[(f < fmin) & (k > 0)]
        lo = max(int(np.ceil(band[0] / df)) - 2, int(self.low.max(initial=0)) + 1)
        hi = min(int(np.floor(band[1] / df)) + 2, n // 2)
        self.mid = np.arange(lo, hi + 1)
        self.f_mid = self.mid * df
        t = np.arange(n)
        bins = np.concatenate([self.low, self.mid])
        ang = 2.0 * np.pi * np.outer(bins, t) / n
        self.basis = np.concatenate([np.cos(ang), np.sin(ang)]).astype(np.float32)
        tt = np.linspace(-1.0, 1.0, n)
        design = np.stack([np.ones(n), tt, tt * tt], axis=1)
        # Residual maker for the quadratic detrend, with the Hann window folded in.
        resid = np.eye(n) - design @ np.linalg.pinv(design)
        self.pre = (np.hanning(n)[:, None] * resid).astype(np.float32)

    def __call__(self, x: np.ndarray) -> Lock:
        n, rows, cols = x.shape
        assert n == self.n
        flat = x.reshape(n, -1).astype(np.float32)
        flat = flat - np.median(flat, axis=1, keepdims=True)
        xp = self.pre @ flat
        var = np.einsum("ij,ij->j", xp, xp)  # Parseval: sum over all bins of |X|^2 / n
        live = var > 0.01 * float(var.max(initial=0.0))
        if not live.any():
            return Lock(0.0, 0.0, 0, 0, 0.0)
        spec = self.basis @ xp[:, live]
        nb = len(self.low) + len(self.mid)
        power = spec[:nb] ** 2 + spec[nb:] ** 2  # |X_k|^2 for the chosen bins
        # One-sided total over bins >= fmin: (n * sum x^2 - |X_0|^2) / 2 - low bins.
        dc = xp[:, live].sum(axis=0) ** 2
        tot_live = (n * var[live] - dc) / 2.0 - power[: len(self.low)].sum(axis=0)
        p = np.zeros((len(self.mid), rows * cols), np.float64)
        p[:, live] = power[len(self.low) :]
        tot = np.zeros(rows * cols)
        tot[live] = np.maximum(tot_live, 0.0)
        tot_box = _box(tot.reshape(1, rows, cols), self.box)[0]
        return _lock_from_power(p.reshape(-1, rows, cols), self.f_mid, 2.0 * self.fs / n,
                                self.band, self.box, self.min_energy, tot_box)  # fmt: skip


@dataclass(frozen=True)
class Agreement:
    agreement: float  # 0..1 energy share of cells at the common frequency
    hz: float  # the common frequency
    cells: int  # cells that carry the energy
    low_share: float  # share of all power (0.15-7 Hz) below 1 Hz
    regions: int  # separate areas with comparable energy
    top_share: float  # share of the oscillation energy in the strongest area


def agreement(
    x: np.ndarray,
    fs: float,
    band: tuple[float, float] = AGREE_BAND,
    tol_hz: float = 0.5,
    min_cell: float = 0.02,
    region_level: float = 0.25,
    nfft: int = 256,
    prepared: bool = False,
) -> Agreement:
    """Cell agreement and region count. ``x`` may also be a moving-fraction grid."""
    n = x.shape[0]
    if n < 16 or fs <= 0:
        return Agreement(0.0, 0.0, 0, 0.0, 0, 0.0)
    xp = x if prepared else prepare(x)
    rows, cols = xp.shape[1:]
    freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
    p = np.abs(np.fft.rfft(xp.reshape(n, -1), nfft, axis=0)) ** 2
    idx = np.flatnonzero((freqs >= band[0]) & (freqs <= band[1]))
    e = p[idx].sum(axis=0)
    wide = (freqs >= 0.15) & (freqs <= 7.0)
    all_power = float(p[wide].sum())
    low = float(p[(freqs >= 0.15) & (freqs < 1.0)].sum()) / all_power if all_power > 0 else 0.0
    emax = float(e.max(initial=0.0))
    if emax <= 0:
        return Agreement(0.0, 0.0, 0, low, 0, 0.0)
    use = e >= min_cell * emax
    f_cell = freqs[idx[np.argmax(p[idx][:, use], axis=0)]]
    common = float(freqs[idx[int(np.argmax(p[idx][:, use].sum(axis=1)))]])
    agree = float(e[use][np.abs(f_cell - common) <= tol_hz + 1e-9].sum() / e[use].sum())
    emap = e.reshape(rows, cols).astype(np.float32)
    emap = cv2.blur(emap, (3, 3), borderType=cv2.BORDER_CONSTANT)
    hot = (emap >= region_level * float(emap.max())).astype(np.uint8)
    n_lab, lab = cv2.connectedComponents(hot, connectivity=8)
    sums = np.bincount(lab.reshape(-1), weights=e, minlength=n_lab)[1:]
    top = float(sums.max() / e.sum()) if sums.size else 0.0
    return Agreement(agree, common, int(use.sum()), low, int(n_lab - 1), top)
