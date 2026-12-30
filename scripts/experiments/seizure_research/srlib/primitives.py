"""Posture-independent feature primitives (pure NumPy/OpenCV; no production imports).

Window functions take a time x signals array ``x`` (for instance the 16 x 32 cell grid
flattened to T x 512) and the sample rate. Streaming classes keep their own state and are
meant to be called once per frame from a prototype's frame function.

Contents
  cell_spectra          per-signal spectrum summary: peak Hz, concentration, band power
  bin_amplitude         complex amplitude of every signal at one frequency (one-bin DFT)
  phase_coherence       do the signals at that frequency move in step? (0..1)
  msc                   magnitude-squared coherence of two signals (Welch)
  cluster_parts         rhythmic cells -> separately moving parts (frequency + phase + adjacency)
  autocorr_regularity   height/lag of the first autocorrelation peak, and how it decays
  cycle_cv              variation of cycle lengths (band-passed peak picking)
  spectral_entropy      0 (one line) .. 1 (flat) inside a band
  frequency_track       ridge frequency over sub-windows: drift (Hz/s) and spread
  low_frequency_share   share of signal power below a cut-off
  interior_peak         strongest in-band spectral peak that is a true local maximum
  bouts                 bout / pause structure of an activity series
  Silhouette            running background model -> subject mask, shape, moving share
  flow_coherence        do the moving pixels move the same way (or along one axis)?
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

DC_HZ = 0.2


def _detrend(x: np.ndarray) -> np.ndarray:
    n = x.shape[0]
    t = np.arange(n, dtype=np.float64)
    design = np.stack([t, np.ones(n)], axis=1)
    coef, *_ = np.linalg.lstsq(design, x, rcond=None)
    return x - design @ coef


def _spectrum(x: np.ndarray, fs: float, oversample: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Hann-windowed power spectrum of every column: (freqs, power F x C)."""
    x = np.atleast_2d(x.T).T.astype(np.float64)
    n = x.shape[0]
    r = _detrend(x) * np.hanning(n)[:, None]
    n_fft = 1 << int(np.ceil(np.log2(max(n * oversample, 8))))
    power = np.abs(np.fft.rfft(r, n_fft, axis=0)) ** 2
    return np.fft.rfftfreq(n_fft, d=1.0 / fs), power


def cell_spectra(
    x: np.ndarray, fs: float, band: tuple[float, float] = (1.0, 6.0), oversample: int = 4
) -> dict[str, np.ndarray]:
    """Peak frequency, concentration (as production defines it) and power per signal."""
    freqs, power = _spectrum(x, fs, oversample)
    n = x.shape[0]
    above = freqs >= DC_HZ
    total = power[above].sum(axis=0)
    idx = np.flatnonzero((freqs >= band[0]) & (freqs <= band[1]))
    peak = idx[np.argmax(power[idx], axis=0)]
    peak_hz = freqs[peak]
    half = 2.0 * fs / n
    lobe = (np.abs(freqs[:, None] - peak_hz[None, :]) <= half) & above[:, None]
    lobe_power = (power * lobe).sum(axis=0)
    live = total > 1e-18
    return {
        "freqs": freqs,
        "power": power,
        "peak_hz": np.where(live, peak_hz, 0.0),
        "concentration": np.where(live, lobe_power / np.maximum(total, 1e-30), 0.0),
        "band_power": power[idx].sum(axis=0),
        "total_power": total,
        "lobe_power": lobe_power,
    }


def bin_amplitude(x: np.ndarray, fs: float, hz: float | np.ndarray) -> np.ndarray:
    """Complex amplitude of every column at ``hz`` (scalar or one per column)."""
    x = np.atleast_2d(x.T).T.astype(np.float64)
    n = x.shape[0]
    r = _detrend(x) * np.hanning(n)[:, None]
    t = np.arange(n)[:, None] / fs
    basis = np.exp(-2j * np.pi * np.asarray(hz, dtype=np.float64) * t)
    out: np.ndarray = (r * basis).sum(axis=0) * (2.0 / np.hanning(n).sum())
    return out


def phase_coherence(amp: np.ndarray) -> float:
    """|sum of complex amplitudes| / sum of magnitudes: 1 = all in phase, ~0 = scattered."""
    mag = np.abs(amp).sum()
    return float(np.abs(amp.sum()) / mag) if mag > 0 else 0.0


def msc(
    x: np.ndarray, y: np.ndarray, fs: float, nperseg: int = 32
) -> tuple[np.ndarray, np.ndarray]:
    """Magnitude-squared coherence (Welch, 50 % overlap, Hann): (freqs, 0..1)."""
    step = nperseg // 2
    win = np.hanning(nperseg)
    sxx = syy = 0.0
    sxy = 0.0j
    for i in range(0, len(x) - nperseg + 1, step):
        a = np.fft.rfft((x[i : i + nperseg] - x[i : i + nperseg].mean()) * win)
        b = np.fft.rfft((y[i : i + nperseg] - y[i : i + nperseg].mean()) * win)
        sxx, syy, sxy = sxx + np.abs(a) ** 2, syy + np.abs(b) ** 2, sxy + a * np.conj(b)
    freqs = np.fft.rfftfreq(nperseg, 1.0 / fs)
    den = np.maximum(np.asarray(sxx) * np.asarray(syy), 1e-30)
    return freqs, np.abs(sxy) ** 2 / den


@dataclass
class Part:
    cells: np.ndarray  # flat cell indices
    centroid: tuple[float, float]  # (x, y) in grid units
    hz: float
    phase: float
    energy: float


def cluster_parts(
    rhythmic: np.ndarray,
    hz: np.ndarray,
    amp: np.ndarray,
    grid: tuple[int, int],
    hz_tol: float = 0.5,
    phase_tol: float = np.pi / 3,
) -> list[Part]:
    """Group rhythmic cells into parts: 8-neighbours with similar frequency and phase.

    ``rhythmic`` (bool), ``hz`` and complex ``amp`` are per cell (flat, rows x cols).
    Two limbs paddling out of phase, or at different rates, come out as separate parts
    even when they touch; one scratching leg and the body it shakes share phase.
    Parts are returned strongest first.
    """
    rows, cols = grid
    label = -np.ones(rows * cols, int)
    parts: list[Part] = []
    phase = np.angle(amp)
    for seed in np.flatnonzero(rhythmic):
        if label[seed] >= 0:
            continue
        label[seed] = len(parts)
        stack, members = [int(seed)], []
        while stack:
            c = stack.pop()
            members.append(c)
            r0, c0 = divmod(c, cols)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    r1, c1 = r0 + dr, c0 + dc
                    if not (0 <= r1 < rows and 0 <= c1 < cols):
                        continue
                    j = r1 * cols + c1
                    if not rhythmic[j] or label[j] >= 0:
                        continue
                    dphi = np.abs(np.angle(np.exp(1j * (phase[j] - phase[c]))))
                    if abs(hz[j] - hz[c]) <= hz_tol and dphi <= phase_tol:
                        label[j] = len(parts)
                        stack.append(j)
        m = np.array(members)
        e = np.abs(amp[m]) ** 2
        w = e / max(e.sum(), 1e-30)
        parts.append(
            Part(
                m,
                (float((m % cols) @ w), float((m // cols) @ w)),
                float(hz[m] @ w),
                float(np.angle((amp[m] * w).sum())),
                float(e.sum()),
            )
        )
    return sorted(parts, key=lambda p: -p.energy)


def autocorr_regularity(
    x: np.ndarray, fs: float, band: tuple[float, float] = (1.0, 6.0)
) -> dict[str, float]:
    """First autocorrelation peak inside the band's lag range.

    r1 near 1 = each cycle repeats the last (mechanical); ``decay`` = r at twice the lag
    divided by r1 (stays near 1 for a steady rhythm, falls when the rate wanders).
    """
    x = _detrend(np.asarray(x, dtype=np.float64)[:, None])[:, 0]
    n = x.size
    var = float(x @ x)
    if n < 8 or var < 1e-18:
        return {"r1": 0.0, "hz": 0.0, "decay": 0.0}
    full = np.correlate(x, x, mode="full")[n - 1 :]
    ac = full / (var * (1.0 - np.arange(n) / n).clip(0.2))  # unbiased-ish
    lo, hi = max(1, int(np.floor(fs / band[1]))), min(n - 2, int(np.ceil(fs / band[0])))
    if hi <= lo:
        return {"r1": 0.0, "hz": 0.0, "decay": 0.0}
    seg = ac[lo : hi + 1]
    peaks = [i for i in range(1, seg.size - 1) if seg[i] >= seg[i - 1] and seg[i] > seg[i + 1]]
    if not peaks:
        return {"r1": 0.0, "hz": 0.0, "decay": 0.0}
    k = max(peaks, key=lambda i: seg[i]) + lo
    r1 = float(ac[k])
    r2 = float(ac[2 * k]) if 2 * k < n else 0.0
    return {"r1": r1, "hz": fs / k, "decay": r2 / r1 if r1 > 1e-9 else 0.0}


def bandpass(x: np.ndarray, fs: float, band: tuple[float, float]) -> np.ndarray:
    """Zero-phase FFT band-pass of a 1-D signal (window analysis only; not causal)."""
    x = np.asarray(x, dtype=np.float64)
    spec = np.fft.rfft(x - x.mean())
    f = np.fft.rfftfreq(x.size, 1.0 / fs)
    spec[(f < band[0]) | (f > band[1])] = 0.0
    return np.fft.irfft(spec, x.size)


def cycle_cv(x: np.ndarray, fs: float, band: tuple[float, float] = (1.0, 6.0)) -> dict[str, float]:
    """Coefficient of variation of cycle lengths (peaks of the band-passed signal)."""
    y = bandpass(x, fs, band)
    thr = 0.3 * float(np.std(y))
    pk = np.flatnonzero((y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:]) & (y[1:-1] > thr)) + 1
    if pk.size < 4:
        return {"cv": float("nan"), "hz": 0.0, "cycles": float(pk.size)}
    # Parabolic refinement of each peak position.
    den = y[pk - 1] - 2 * y[pk] + y[pk + 1]
    pos = pk + np.where(np.abs(den) > 1e-12, 0.5 * (y[pk - 1] - y[pk + 1]) / den, 0.0)
    d = np.diff(pos) / fs
    return {"cv": float(np.std(d) / np.mean(d)), "hz": float(1.0 / np.mean(d)),
            "cycles": float(pk.size)}  # fmt: skip


def spectral_entropy(x: np.ndarray, fs: float, band: tuple[float, float] = (1.0, 6.0)) -> float:
    """Normalised Shannon entropy of the in-band spectrum: 0 = one line, 1 = flat."""
    freqs, power = _spectrum(np.asarray(x)[:, None], fs, oversample=1)
    p = power[(freqs >= band[0]) & (freqs <= band[1]), 0]
    s = p.sum()
    if p.size < 2 or s <= 0:
        return 1.0
    p = p / s
    return float(-(p * np.log(p + 1e-30)).sum() / np.log(p.size))


def frequency_track(
    x: np.ndarray,
    fs: float,
    band: tuple[float, float] = (1.0, 6.0),
    win_s: float = 2.0,
    step_s: float = 0.5,
) -> dict[str, Any]:
    """Peak frequency in short sub-windows: drift slope (Hz/s), spread and jump size."""
    n, step = round(win_s * fs), max(1, round(step_s * fs))
    hz, tt = [], []
    for i in range(0, len(x) - n + 1, step):
        sp = cell_spectra(np.asarray(x[i : i + n])[:, None], fs, band, oversample=8)
        if sp["total_power"][0] > 1e-18:
            hz.append(float(sp["peak_hz"][0]))
            tt.append((i + n / 2) / fs)
    if len(hz) < 3:
        return {"slope": 0.0, "std": 0.0, "max_jump": 0.0, "hz": np.array(hz), "t": np.array(tt)}
    h, t = np.array(hz), np.array(tt)
    return {
        "slope": float(np.polyfit(t, h, 1)[0]),
        "std": float(h.std()),
        "max_jump": float(np.abs(np.diff(h)).max()),
        "hz": h,
        "t": t,
    }


def low_frequency_share(x: np.ndarray, fs: float, cut_hz: float = 1.0) -> np.ndarray:
    """Share of each signal's power (above near-DC) that lies below ``cut_hz``."""
    freqs, power = _spectrum(x, fs, oversample=2)
    above = freqs >= DC_HZ
    total = power[above].sum(axis=0)
    low = power[above & (freqs < cut_hz)].sum(axis=0)
    return np.where(total > 1e-18, low / np.maximum(total, 1e-30), 0.0)


def interior_peak(
    x: np.ndarray, fs: float, band: tuple[float, float] = (1.0, 6.0)
) -> tuple[float, float]:
    """(concentration, Hz) of the strongest *local maximum* inside the band.

    Production takes the largest in-band bin, so a spectrum that simply falls from DC
    (drift) reads as a rhythm at the band's lower edge. Here a bin only counts when it
    is higher than both neighbours; with no such bin the result is (0, 0).
    """
    sp = cell_spectra(np.asarray(x)[:, None], fs, band)
    freqs, p = sp["freqs"], sp["power"][:, 0]
    idx = np.flatnonzero((freqs >= band[0]) & (freqs <= band[1]))
    idx = idx[(idx > 0) & (idx < p.size - 1)]
    loc = idx[(p[idx] > p[idx - 1]) & (p[idx] >= p[idx + 1])]
    if loc.size == 0 or sp["total_power"][0] <= 1e-18:
        return 0.0, 0.0
    k = int(loc[np.argmax(p[loc])])
    half = 2.0 * fs / x.shape[0]
    lobe = (np.abs(freqs - freqs[k]) <= half) & (freqs >= DC_HZ)
    return float(p[lobe].sum() / sp["total_power"][0]), float(freqs[k])


def bouts(
    active: np.ndarray, t: np.ndarray, min_gap: float = 0.3, min_len: float = 0.0
) -> dict[str, Any]:
    """Bout / pause structure of a boolean activity series sampled at times ``t``.

    Gaps shorter than ``min_gap`` are bridged; bouts shorter than ``min_len`` dropped.
    """
    active = np.asarray(active, bool)
    edges = np.flatnonzero(np.diff(np.r_[False, active, False].astype(int)))
    runs = [(float(t[a]), float(t[b - 1])) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    merged: list[tuple[float, float]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] < min_gap:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    merged = [(a, b) for a, b in merged if b - a >= min_len]
    lens = np.array([b - a for a, b in merged])
    gaps = np.array([merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)])
    span = float(t[-1] - t[0]) if t.size > 1 else 0.0
    return {
        "bouts": merged,
        "n": len(merged),
        "duty": float(lens.sum() / span) if span > 0 else 0.0,
        "mean_bout": float(lens.mean()) if lens.size else 0.0,
        "longest_bout": float(lens.max()) if lens.size else 0.0,
        "mean_pause": float(gaps.mean()) if gaps.size else 0.0,
        "pauses": int(gaps.size),
    }


class Silhouette:
    """Running background model giving a subject mask (streaming, causal).

    Background pixels follow the scene with time constant ``tau_bg`` seconds; pixels that
    currently differ from it (the subject) are absorbed much more slowly (``tau_fg``), so
    a subject that lies still stays visible for minutes rather than seconds. Not object
    recognition: whatever differs from the remembered empty scene is "the subject".
    """

    def __init__(self, fps: float, thr: float = 12.0, tau_bg: float = 4.0, tau_fg: float = 240.0,
                 scale: float = 0.5) -> None:  # fmt: skip
        self.thr, self.scale = thr, scale
        self.a_bg, self.a_fg = 1.0 / (tau_bg * fps), 1.0 / (tau_fg * fps)
        self.bg: np.ndarray | None = None
        self.mask: np.ndarray | None = None
        self._kernel = np.ones((3, 3), np.uint8)

    def update(self, gray: np.ndarray, motion_mask: np.ndarray | None = None) -> dict[str, float]:
        g = gray
        if self.scale != 1.0:
            g = cv2.resize(gray, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_AREA)
        gf = g.astype(np.float32)
        if self.bg is None:
            self.bg = gf.copy()
        fg = np.abs(gf - self.bg) > self.thr
        fg8 = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_OPEN, self._kernel)
        rate = np.where(fg8 > 0, self.a_fg, self.a_bg).astype(np.float32)
        self.bg += rate * (gf - self.bg)
        self.mask = fg8
        out = {"sil_area": 0.0, "sil_aspect": 0.0, "sil_angle": 0.0, "sil_height": 0.0,
               "sil_moving": 0.0}  # fmt: skip
        n, lab, stats, _ = cv2.connectedComponentsWithStats(fg8, connectivity=8)
        if n <= 1:
            return out
        j = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        _x, _y, w, h, area = (int(v) for v in stats[j])
        blob = (lab == j).astype(np.uint8)
        mo = cv2.moments(blob, binaryImage=True)
        ang = 0.5 * np.arctan2(2 * mo["mu11"], mo["mu20"] - mo["mu02"])
        out.update(sil_area=area / fg8.size, sil_aspect=w / max(h, 1), sil_angle=float(ang),
                   sil_height=h / fg8.shape[0])  # fmt: skip
        if motion_mask is not None:
            mm = cv2.resize(motion_mask, (fg8.shape[1], fg8.shape[0]),
                            interpolation=cv2.INTER_NEAREST)  # fmt: skip
            out["sil_moving"] = float(np.count_nonzero((mm > 0) & (blob > 0)) / max(area, 1))
        return out


def flow_coherence(flow: np.ndarray, mask: np.ndarray | None = None) -> dict[str, float]:
    """Direction agreement of flow vectors (H x W x 2), optionally inside ``mask``.

    ``resultant``: |mean vector| / mean |vector| (1 = everything moves one way).
    ``axial``: the same after doubling the angle, so opposite directions along one line
    agree (1 = back-and-forth along one axis; low = many directions, e.g. several limbs).
    """
    v = flow[mask] if mask is not None else flow.reshape(-1, 2)
    mag = np.hypot(v[:, 0], v[:, 1])
    tot = float(mag.sum())
    if v.shape[0] == 0 or tot < 1e-9:
        return {"resultant": 0.0, "axial": 0.0, "mean_mag": 0.0}
    z = v[:, 0] + 1j * v[:, 1]
    ax = (z * z) / np.maximum(mag, 1e-12)  # doubled angle, magnitude-weighted
    return {
        "resultant": float(np.abs(z.sum()) / tot),
        "axial": float(np.abs(ax.sum()) / tot),
        "mean_mag": tot / v.shape[0],
    }
