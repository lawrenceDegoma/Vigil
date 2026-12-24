"""Sliding-window temporal analysis of frame features.

The key measurements for convulsion-like motion are:

* **persistence** – what fraction of frames in the window show motion;
* **rhythm** – spectral concentration of the oscillation signal in a band;
* **in-place vs. travelling** – net displacement of the moving region.

Rhythm is measured on two signals and the stronger one is used:

1. the per-frame mean optical flow projected on its principal axis (captures
   back-and-forth shaking at its fundamental frequency), and
2. the detrended motion-fraction signal (captures pulsing activity even when
   opposing limb movements cancel in the mean flow). The slow band uses the
   lagged ("slow") motion signal instead.

Spectral concentration = power within one main-lobe of the strongest in-band
peak divided by total power above a near-DC cutoff. A pure sinusoid scores
close to 1, broadband noise scores low.
"""

from __future__ import annotations

import logging
from collections import deque

import cv2
import numpy as np
import numpy.typing as npt

from vigil_edge.config import WindowConfig
from vigil_edge.models import FrameFeatures, WindowFeatures

log = logging.getLogger(__name__)

FloatArray = npt.NDArray[np.float64]

_DC_CUTOFF_HZ = 0.2
_SLOW_SHARE_BAND_HZ = (0.15, 7.0)
_SLOW_SPLIT_HZ = 1.0
_LOCK_BOX = 5  # a spot is 5 x 5 cells
_LOCK_MIN_HZ = 1.0  # oscillation energy is counted from here up
_LOCK_MIN_FRAMES = 16


def spectral_concentration(
    signal: FloatArray, sample_rate: float, band: tuple[float, float]
) -> tuple[float, float]:
    """Return (concentration 0..1, peak frequency Hz) of ``signal`` within ``band``."""
    n = signal.size
    if n < 8 or sample_rate <= 0:
        return 0.0, 0.0
    t = np.arange(n, dtype=np.float64)
    # Linear detrend removes drift (e.g. slow posture change) before the FFT.
    slope, intercept = np.polyfit(t, signal, 1)
    x = signal - (slope * t + intercept)
    if float(np.std(x)) < 1e-9:
        return 0.0, 0.0
    x = x * np.hanning(n)
    n_fft = 1 << int(np.ceil(np.log2(n * 4)))
    power = np.abs(np.fft.rfft(x, n_fft)) ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    total = float(power[freqs >= _DC_CUTOFF_HZ].sum())
    in_band = (freqs >= band[0]) & (freqs <= band[1])
    if total <= 0 or not in_band.any():
        return 0.0, 0.0
    band_idx = np.flatnonzero(in_band)
    peak = int(band_idx[np.argmax(power[band_idx])])
    peak_hz = float(freqs[peak])
    half_lobe = 2.0 * sample_rate / n  # Hann main-lobe half-width in Hz
    lobe = np.abs(freqs - peak_hz) <= half_lobe
    lobe &= freqs >= _DC_CUTOFF_HZ
    return float(power[lobe].sum()) / total, peak_hz


def spectral_concentration_columns(
    x: FloatArray, sample_rate: float, band: tuple[float, float], oversample: int = 4
) -> tuple[FloatArray, FloatArray]:
    """Vectorised ``spectral_concentration`` for every column of ``x`` (time x signals)."""
    n, c = x.shape
    zeros = np.zeros(c)
    if n < 8 or sample_rate <= 0:
        return zeros, zeros
    t = np.arange(n, dtype=np.float64)
    design = np.stack([t, np.ones(n)], axis=1)
    coef, *_ = np.linalg.lstsq(design, x, rcond=None)
    resid = x - design @ coef
    live = resid.std(axis=0) > 1e-9
    resid = resid * np.hanning(n)[:, None]
    n_fft = 1 << int(np.ceil(np.log2(n * oversample)))
    power = np.abs(np.fft.rfft(resid, n_fft, axis=0)) ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    above_dc = freqs >= _DC_CUTOFF_HZ
    total = power[above_dc].sum(axis=0)
    band_idx = np.flatnonzero((freqs >= band[0]) & (freqs <= band[1]))
    if band_idx.size == 0:
        return zeros, zeros
    peak = band_idx[np.argmax(power[band_idx], axis=0)]
    peak_hz = freqs[peak]
    half_lobe = 2.0 * sample_rate / n
    lobe = (np.abs(freqs[:, None] - peak_hz[None, :]) <= half_lobe) & above_dc[:, None]
    conc = np.where(live & (total > 0), (power * lobe).sum(axis=0) / np.maximum(total, 1e-30), 0.0)
    return conc, np.where(live, peak_hz, 0.0)


def rhythmic_regions(
    cells: FloatArray,
    grid: tuple[int, int],
    aspect: float,
    sample_rate: float,
    band: tuple[float, float],
    ref_hz: float,
    min_activity: float,
    min_periodicity: float,
    hz_tolerance: float,
    max_cells: int = 160,
) -> tuple[float, int, float]:
    """Where the rhythm is: (fraction of rhythmic cells, clusters, extent in frame-widths).

    ``cells`` is time x (rows*cols). A cell is rhythmic when it moves enough, with a
    clear in-band rhythm close to ``ref_hz`` (the window's dominant frequency; when 0,
    the median frequency of the clearly rhythmic cells). Extent is the largest
    distance between two rhythmic cell centres: one scratching leg stays compact,
    paddling limbs span the body.
    """
    cols, rows = grid
    mean = cells.mean(axis=0)
    idx = np.flatnonzero(mean >= min_activity)
    if idx.size == 0:
        return 0.0, 0, 0.0
    if idx.size > max_cells:
        # Bound the cost with a spatially even subsample. Keeping only the busiest
        # cells shrank the measured spread in close-ups (seizure alert 10.5 -> 12.6 s).
        idx = idx[np.linspace(0, idx.size - 1, max_cells).astype(int)]
    conc, hz = spectral_concentration_columns(cells[:, idx], sample_rate, band, oversample=2)
    clear = conc >= min_periodicity
    if not clear.any():
        return 0.0, 0, 0.0
    ref = ref_hz if ref_hz > 0 else float(np.median(hz[clear]))
    keep = clear & (np.abs(hz - ref) <= hz_tolerance)
    count = int(keep.sum())
    if count == 0:
        return 0.0, 0, 0.0
    rhythmic = np.zeros(rows * cols, dtype=bool)
    rhythmic[idx[keep]] = True
    grid_mask = rhythmic.reshape(rows, cols).astype(np.uint8)
    n_labels, _ = cv2.connectedComponents(grid_mask, connectivity=8)
    ys, xs = np.nonzero(grid_mask)
    # cell centres in frame-width units
    px = (xs + 0.5) / cols
    py = (ys + 0.5) / rows * aspect
    extent = 0.0
    if count > 1:
        d = np.hypot(px[:, None] - px[None, :], py[:, None] - py[None, :])
        extent = float(d.max())
    return count / (rows * cols), n_labels - 1, extent


def principal_axis_projection(dx: FloatArray, dy: FloatArray) -> FloatArray:
    """Project 2-D flow vectors onto their direction of greatest variance."""
    vecs = np.stack([dx, dy], axis=1)
    centred = vecs - vecs.mean(axis=0)
    cov = centred.T @ centred
    if float(np.trace(cov)) < 1e-12:
        return np.zeros(dx.size)
    _vals, eigvecs = np.linalg.eigh(cov)
    projected: FloatArray = centred @ eigvecs[:, -1]
    return projected


def reversal_rate(signal: FloatArray, duration: float) -> float:
    """Direction reversals per second, with a deadband against noise."""
    if signal.size < 3 or duration <= 0:
        return 0.0
    x = signal - signal.mean()
    deadband = 0.15 * float(np.std(x))
    signs = np.sign(np.where(np.abs(x) < deadband, 0.0, x))
    signs = signs[signs != 0]
    if signs.size < 2:
        return 0.0
    return float(np.count_nonzero(np.diff(signs))) / duration


def slow_share(signal: FloatArray, sample_rate: float) -> float:
    """Share of the signal's power between 0.15 and 7 Hz that lies below 1 Hz."""
    n = signal.size
    if n < _LOCK_MIN_FRAMES or sample_rate <= 0:
        return 0.0
    t = np.arange(n, dtype=np.float64)
    slope, intercept = np.polyfit(t, signal, 1)
    x = (signal - (slope * t + intercept)) * np.hanning(n)
    n_fft = _lock_fft_size(n)
    power = np.abs(np.fft.rfft(x, n_fft)) ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    lo, hi = _SLOW_SHARE_BAND_HZ
    total = float(power[(freqs >= lo) & (freqs <= hi)].sum())
    if total <= 0:
        return 0.0
    return float(power[(freqs >= lo) & (freqs < _SLOW_SPLIT_HZ)].sum()) / total


def _lock_fft_size(n: int) -> int:
    return 256 if n <= 128 else 1 << int(np.ceil(np.log2(n * 2)))


def _box_sum(p: npt.NDArray[np.floating], k: int) -> FloatArray:
    """k x k box sum over the first two axes (zero border), per channel."""
    out: FloatArray = cv2.boxFilter(
        p, cv2.CV_64F, (k, k), normalize=False, borderType=cv2.BORDER_CONSTANT
    ).astype(np.float64, copy=False)
    return out


class LocalLock:
    """Steadiness of the steadiest small spot in the picture.

    Input: time x rows x columns grey-level cell means (frame median removed). Each cell
    is detrended (quadratic) and Hann-windowed. For every 5 x 5 spot: the share of its
    power at or above 1 Hz that lies within one spectral lobe of its strongest rate in
    ``band``. The result is the highest share among spots holding at least ``min_energy``
    of the whole picture's oscillation energy, and that spot's rate.

    Written for the Pi, whose apt NumPy uses the unoptimised reference BLAS: large matrix
    products are avoided (the detrend is applied as a rank-3 correction) and the spectra
    come from OpenCV. The first version took 139 ms per window on the Pi 3 B+, more than
    a frame's 67 ms.
    """

    def __init__(self, band: tuple[float, float], min_energy: float) -> None:
        self.band = band
        self.min_energy = min_energy
        self._plans: dict[int, tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]] = {}

    def _plan(self, n: int) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
        """Orthonormal quadratic basis (n x 3) and Hann window for n frames."""
        plan = self._plans.get(n)
        if plan is None:
            if len(self._plans) >= 16:  # frame counts vary by a frame or two; stay bounded
                self._plans.clear()
            t = np.linspace(-1.0, 1.0, n)
            basis = np.linalg.qr(np.stack([np.ones(n), t, t * t], axis=1))[0]
            plan = self._plans[n] = (basis.astype(np.float32), np.hanning(n).astype(np.float32))
        return plan

    def __call__(self, cells: npt.NDArray[np.floating], sample_rate: float) -> tuple[float, float]:
        """Return (lock 0..1, rate in Hz of the locked spot)."""
        n, rows, cols = cells.shape
        if n < _LOCK_MIN_FRAMES or sample_rate <= 0:
            return 0.0, 0.0
        n_fft = _lock_fft_size(n)
        nyquist = n_fft // 2
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
        n_low = int(np.count_nonzero(freqs < _LOCK_MIN_HZ))
        half_lobe = 2.0 * sample_rate / n + 1e-9
        # Only rates that can fall inside a lobe around a peak in the band are needed.
        first = max(n_low, int(np.searchsorted(freqs, self.band[0] - half_lobe)))
        last = int(np.searchsorted(freqs, self.band[1] + half_lobe, side="right"))
        f = freqs[first:last]
        idx = np.flatnonzero((f >= self.band[0]) & (f <= self.band[1]))
        if idx.size == 0 or n_low == 0 or n_low > nyquist:
            return 0.0, 0.0
        basis, hann = self._plan(n)
        x = np.ascontiguousarray(cells.reshape(n, -1).T, dtype=np.float32)  # cells x time
        x -= (x @ basis) @ basis.T
        x *= hann
        padded = np.zeros((rows * cols, n_fft), dtype=np.float32)
        padded[:, :n] = x
        # Packed spectrum: bin k >= 1 is (re, im) at columns 2k - 1 and 2k; Nyquist is real.
        spec = cv2.dft(padded, flags=cv2.DFT_ROWS)
        tail = spec[:, 2 * n_low - 1 :]
        cell_total = np.einsum("ij,ij->i", tail, tail, dtype=np.float64).reshape(rows, cols)
        energy = float(cell_total.sum())
        if energy <= 0:
            return 0.0, 0.0
        total = _box_sum(cell_total, _LOCK_BOX)
        rr, cc = np.nonzero(total >= self.min_energy * energy)
        if rr.size == 0:
            return 0.0, 0.0
        # Band power only where it can reach a spot that holds enough energy.
        r = _LOCK_BOX // 2
        r0, r1 = max(int(rr.min()) - r, 0), int(rr.max()) + r + 1
        c0, c1 = max(int(cc.min()) - r, 0), int(cc.max()) + r + 1
        area = spec.reshape(rows, cols, n_fft)[r0:r1, c0:c1]
        power = np.ascontiguousarray(area[..., 2 * first - 1 : 2 * last - 1 : 2] ** 2)
        im = area[..., 2 * first : min(2 * last, n_fft) : 2]
        power[..., : im.shape[-1]] += im**2
        so = _box_sum(power, _LOCK_BOX)[rr - r0, cc - c0]  # eligible spots x rates
        peak_hz = f[idx[np.argmax(so[:, idx], axis=1)]]
        near = np.abs(f[None, :] - peak_hz[:, None]) <= half_lobe
        ratio = (so * near).sum(axis=1) / np.maximum(total[rr, cc], 1e-30)
        best = int(np.argmax(ratio))
        return float(min(1.0, ratio[best])), float(peak_hz[best])


class WindowAnalyzer:
    """Accumulates frame features and emits a ``WindowFeatures`` every step."""

    def __init__(self, cfg: WindowConfig) -> None:
        self.cfg = cfg
        self._lock = LocalLock(cfg.lock_band_hz, cfg.lock_energy_share)
        self._cues_ok = True
        self._buf: deque[FrameFeatures] = deque()
        self._last_emit: float | None = None

    def reset(self) -> None:
        self._buf.clear()
        self._last_emit = None

    def push(self, f: FrameFeatures) -> WindowFeatures | None:
        self._buf.append(f)
        horizon = f.timestamp - self.cfg.seconds
        while self._buf and self._buf[0].timestamp < horizon:
            self._buf.popleft()
        span = f.timestamp - self._buf[0].timestamp
        if span < self.cfg.seconds * 0.9:
            return None
        if self._last_emit is not None and f.timestamp - self._last_emit < self.cfg.step_seconds:
            return None
        self._last_emit = f.timestamp
        return self.compute(list(self._buf))

    def compute(self, frames: list[FrameFeatures]) -> WindowFeatures:
        cfg = self.cfg
        n = len(frames)
        t0, t1 = frames[0].timestamp, frames[-1].timestamp
        duration = max(t1 - t0, 1e-6)
        fs = (n - 1) / duration if n > 1 else 0.0

        motion = np.array([f.motion_fraction for f in frames])
        slow = np.array([f.slow_motion_fraction for f in frames])
        dx = np.array([f.flow_dx for f in frames])
        dy = np.array([f.flow_dy for f in frames])
        flow_mag = np.array([f.flow_magnitude for f in frames])

        axis_signal = principal_axis_projection(dx, dy)
        conc_flow, hz_flow = spectral_concentration(axis_signal, fs, cfg.band_hz)
        conc_motion, hz_motion = spectral_concentration(motion, fs, cfg.band_hz)
        if conc_flow >= conc_motion:
            periodicity, dominant = conc_flow, hz_flow
        else:
            periodicity, dominant = conc_motion, hz_motion

        low_flow, low_hz_flow = spectral_concentration(axis_signal, fs, cfg.low_band_hz)
        low_motion, low_hz_motion = spectral_concentration(slow, fs, cfg.low_band_hz)
        if low_flow >= low_motion:
            low_periodicity, low_dominant = low_flow, low_hz_flow
        else:
            low_periodicity, low_dominant = low_motion, low_hz_motion

        centroids = np.array([f.centroid for f in frames if f.centroid is not None])
        travel = 0.0
        if len(centroids) >= 6:
            third = len(centroids) // 3
            start = centroids[:third].mean(axis=0)
            end = centroids[-third:].mean(axis=0)
            travel = float(np.linalg.norm(end - start))

        rhythm_cells, rhythm_clusters, rhythm_extent = 0.0, 0, 0.0
        grids = [f.cells for f in frames if f.cells is not None]
        sustained = float(np.mean(motion > cfg.activity_floor)) >= 0.5
        if sustained and len(grids) == n and n >= 8:  # only matters for sustained motion
            rows, cols = grids[0].shape
            stack = np.stack([g.reshape(-1) for g in grids]).astype(np.float64)
            rhythm_cells, rhythm_clusters, rhythm_extent = rhythmic_regions(
                stack,
                (cols, rows),
                frames[-1].aspect,
                fs,
                cfg.band_hz,
                dominant if periodicity >= 0.2 else 0.0,
                cfg.cell_min_activity,
                cfg.cell_periodicity,
                cfg.cell_hz_tolerance,
            )

        lock, lock_hz, slow_part = self._local_cues(frames, sustained, axis_signal, fs)

        areas = [f.region_area for f in frames if f.region is not None]
        global_motion = np.array([f.global_motion for f in frames])

        return WindowFeatures(
            t_start=t0,
            t_end=t1,
            n_frames=n,
            sample_rate=fs,
            activity=float(motion.mean()),
            active_ratio=float(np.mean(motion > cfg.activity_floor)),
            slow_activity=float(slow.mean()),
            slow_active_ratio=float(np.mean(slow > cfg.activity_floor)),
            flow_magnitude=float(flow_mag.mean()),
            periodicity=periodicity,
            dominant_hz=dominant,
            low_periodicity=low_periodicity,
            low_dominant_hz=low_dominant,
            reversal_rate=reversal_rate(axis_signal, duration),
            travel=travel,
            region_area=float(np.mean(areas)) if areas else 0.0,
            camera_motion=float(np.percentile(global_motion, 90)),
            lighting_change=float(max(f.brightness_delta for f in frames)),
            rhythmic_cells=rhythm_cells,
            rhythmic_clusters=rhythm_clusters,
            rhythmic_extent=rhythm_extent,
            lock=lock,
            lock_hz=lock_hz,
            slow_share=slow_part,
        )

    def _local_cues(
        self, frames: list[FrameFeatures], sustained: bool, axis_signal: FloatArray, fs: float
    ) -> tuple[float, float, float]:
        """``lock``, its rate and ``slow_share``; zeros (not scratch-like) after a fault.

        ADR-025 alerting does not read these, so a fault here must never end the session.
        With zeros, ``selector = "lock"`` would use the short onset: it errs towards alerting.
        """
        if not self._cues_ok:
            return 0.0, 0.0, 0.0
        try:
            lock, lock_hz = 0.0, 0.0
            greys = [f.grey_cells for f in frames if f.grey_cells is not None]
            if sustained and len(greys) == len(frames):  # only such windows can become active
                lock, lock_hz = self._lock(np.stack(greys), fs)
            return lock, lock_hz, slow_share(axis_signal, fs)
        except Exception:
            self._cues_ok = False
            log.exception("local steadiness cue failed; off until the next session")
            return 0.0, 0.0, 0.0
