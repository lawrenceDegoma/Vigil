"""``lock`` with the same result as ``lock.lock`` at a fraction of the cost.

The reference computes a zero-padded spectrum for every cell. Only cells whose 5x5
neighbourhood holds at least ``min_energy`` of the frame's oscillation energy can win,
and that energy is known without a spectrum (Parseval, minus the few bins below
``fmin``). So: per-cell energy first (one small matrix product), then full spectra only
for the cells in the neighbourhoods of the eligible cells. Same arithmetic afterwards,
so the value equals the reference up to floating-point rounding. The detrend and
window are one precomputed matrix, and the frame median can be removed once per frame
when the frame arrives (``centered=True``) instead of once per window.
"""

from __future__ import annotations

import numpy as np

from .lock import SCRATCH_BAND, Lock, _box, prepare


class ExactLock:
    def __init__(self, n: int, fs: float, band: tuple[float, float] = SCRATCH_BAND,
                 box: int = 5, min_energy: float = 0.05, fmin: float = 1.0,
                 nfft: int = 256) -> None:  # fmt: skip
        self.n, self.fs, self.band, self.box = n, fs, band, box
        self.min_energy, self.nfft = min_energy, nfft
        freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
        self.keep = freqs >= fmin
        self.f = freqs[self.keep]
        low = np.flatnonzero(~self.keep)
        bins = np.concatenate([low, [nfft // 2]]) if nfft // 2 not in low else low
        self.n_low = low.size
        self.has_zero = bool(low.size and low[0] == 0)
        ang = -2.0 * np.pi * np.outer(bins, np.arange(n)) / nfft
        self.basis = np.exp(1j * ang)  # bins x n
        self.idx = np.flatnonzero((self.f >= band[0]) & (self.f <= band[1]))
        self.half_lobe = 2.0 * fs / n
        # Quadratic detrend and Hann window as one n x n matrix (same least-squares fit).
        t = np.linspace(-1.0, 1.0, n)
        design = np.stack([np.ones(n), t, t * t], axis=1)
        self.proj = np.hanning(n)[:, None] * (np.eye(n) - design @ np.linalg.pinv(design))

    def __call__(self, x: np.ndarray, valid: np.ndarray | None = None,
                 centered: bool = False) -> Lock:  # fmt: skip
        """``centered``: the frame median was already removed (done once per frame, live)."""
        n, rows, cols = x.shape
        if n != self.n:
            raise ValueError("window length changed")
        if valid is None:
            flat = x.reshape(n, -1).astype(np.float64)
            if not centered:
                flat = flat - np.median(flat, axis=1, keepdims=True)
            xp = self.proj @ flat
        else:
            xp = prepare(x, valid).reshape(n, -1)
        few = np.abs(self.basis @ xp) ** 2  # (low bins + Nyquist) x cells
        zero = few[0] if self.has_zero else 0.0
        nyq = few[-1]
        half = 0.5 * (self.nfft * np.einsum("ij,ij->j", xp, xp) + zero + nyq)
        cell_tot = np.maximum(half - few[: self.n_low].sum(axis=0), 0.0).reshape(1, rows, cols)
        e = float(cell_tot.sum())
        if e <= 0:
            return Lock(0.0, 0.0, 0, 0, 0.0)
        tot = _box(cell_tot, self.box)[0]
        ok = tot >= self.min_energy * e
        if not ok.any():
            return Lock(0.0, 0.0, 0, 0, e)
        # Cells whose spectra are needed: every cell inside an eligible cell's box.
        need = _box(ok[None].astype(np.float64)[:, ::-1, ::-1], self.box)[0][::-1, ::-1] > 0.5
        cols_needed = np.flatnonzero(need.reshape(-1))
        spec = np.fft.rfft(np.ascontiguousarray(xp[:, cols_needed].T), self.nfft, axis=1)
        p = np.zeros((self.f.size, rows * cols))
        p[:, cols_needed] = (np.abs(spec) ** 2).T[self.keep]
        s = _box(p.reshape(-1, rows, cols), self.box)
        rr, cc = np.nonzero(ok)
        so = s[:, rr, cc]  # freqs x eligible cells
        star = self.idx[np.argmax(so[self.idx], axis=0)]
        fstar = self.f[star]
        near = np.abs(self.f[:, None] - fstar[None]) <= self.half_lobe + 1e-9
        ratio = (so * near).sum(axis=0) / np.maximum(tot[rr, cc], 1e-30)
        k = int(np.argmax(ratio))
        return Lock(float(min(1.0, ratio[k])), float(fstar[k]), int(rr[k]), int(cc[k]), e)
