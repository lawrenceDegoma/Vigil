"""Feature primitives on synthetic signals with known answers."""

from __future__ import annotations

import numpy as np
import pytest
from srlib import primitives as P

FS = 15.0
T = np.arange(75) / FS


def test_cell_spectra_finds_frequency_and_concentration() -> None:
    rng = np.random.default_rng(0)
    x = np.stack([np.sin(2 * np.pi * 3.0 * T), np.sin(2 * np.pi * 4.5 * T), rng.normal(size=75)], 1)
    sp = P.cell_spectra(x, FS)
    assert sp["peak_hz"][0] == pytest.approx(3.0, abs=0.15)
    assert sp["peak_hz"][1] == pytest.approx(4.5, abs=0.15)
    assert sp["concentration"][0] > 0.9 > 0.6 > sp["concentration"][2]


def test_bin_amplitude_and_phase_coherence() -> None:
    same = np.stack([np.sin(2 * np.pi * 3 * T + 0.1 * k) for k in range(6)], 1)
    amp = P.bin_amplitude(same, FS, 3.0)
    assert np.allclose(np.abs(amp), 1.0, atol=0.08)
    assert P.phase_coherence(amp) > 0.95
    spread = np.stack([np.sin(2 * np.pi * 3 * T + 2 * np.pi * k / 6) for k in range(6)], 1)
    assert P.phase_coherence(P.bin_amplitude(spread, FS, 3.0)) < 0.1


def test_msc_high_for_related_low_for_unrelated() -> None:
    rng = np.random.default_rng(1)
    t = np.arange(600) / FS
    a = np.sin(2 * np.pi * 3 * t) + 0.3 * rng.normal(size=600)
    b = np.sin(2 * np.pi * 3 * t + 1.0) + 0.3 * rng.normal(size=600)
    f, c = P.msc(a, b, FS)
    k = int(np.argmin(np.abs(f - 3.0)))
    assert c[k] > 0.8
    _, c2 = P.msc(a, rng.normal(size=600), FS)
    assert c2[k] < 0.4


def test_cluster_parts_separates_out_of_phase_neighbours() -> None:
    rows, cols = 4, 8
    rhythmic = np.zeros(rows * cols, bool)
    hz = np.full(rows * cols, 3.0)
    amp = np.zeros(rows * cols, complex)
    left = [r * cols + c for r in (1, 2) for c in (1, 2)]
    right = [r * cols + c for r in (1, 2) for c in (3, 4)]  # touches the left block
    far = [3 * cols + 7]
    rhythmic[left + right + far] = True
    amp[left], amp[right], amp[far] = 2.0, 1.0 * np.exp(1j * np.pi), 0.5
    parts = P.cluster_parts(rhythmic, hz, amp, (rows, cols))
    assert [len(p.cells) for p in parts] == [4, 4, 1]
    assert parts[0].centroid == pytest.approx((1.5, 1.5))
    hz[right] = 3.0
    amp[right] = 1.0  # now in phase with the left block: one part
    assert [len(p.cells) for p in P.cluster_parts(rhythmic, hz, amp, (rows, cols))] == [8, 1]


def test_regularity_measures_tell_steady_from_wandering() -> None:
    rng = np.random.default_rng(2)
    steady = np.sin(2 * np.pi * 3.0 * T)
    rate = 3.0 + 1.2 * np.sin(2 * np.pi * 0.3 * T) + rng.normal(0, 0.6, 75)
    phase = 2 * np.pi * np.cumsum(rate) / FS
    wander = np.sin(phase)
    a, b = P.autocorr_regularity(steady, FS), P.autocorr_regularity(wander, FS)
    assert a["r1"] > 0.9 and a["hz"] == pytest.approx(3.0, abs=0.01) and a["decay"] > 0.9
    assert b["r1"] < a["r1"] and b["decay"] < a["decay"]
    ca, cb = P.cycle_cv(steady, FS), P.cycle_cv(wander, FS)
    assert ca["cv"] < 0.05 < cb["cv"] and ca["hz"] == pytest.approx(3.0, abs=0.1)
    assert P.spectral_entropy(steady, FS) < P.spectral_entropy(wander, FS)
    assert P.spectral_entropy(rng.normal(size=75), FS) > 0.8


def test_frequency_track_sees_drift() -> None:
    t = np.arange(150) / FS
    chirp = np.sin(2 * np.pi * (2.0 * t + 0.5 * 0.2 * t**2))  # 2 Hz rising 0.2 Hz/s
    tr = P.frequency_track(chirp, FS)
    assert tr["slope"] == pytest.approx(0.2, abs=0.06)
    flat = P.frequency_track(np.sin(2 * np.pi * 3 * t), FS)
    assert abs(flat["slope"]) < 0.02 and flat["std"] < 0.1


def test_low_frequency_share_and_interior_peak() -> None:
    drift = np.exp(-T / 2.0) + 0.02 * np.sin(2 * np.pi * 0.5 * T)
    rhythm = np.sin(2 * np.pi * 3 * T)
    share = P.low_frequency_share(np.stack([drift, rhythm], 1), FS)
    assert share[0] > 0.8 and share[1] < 0.05
    assert P.interior_peak(drift, FS)[0] < 0.05  # falls from DC: no real in-band peak
    conc, hz = P.interior_peak(rhythm, FS)
    assert conc > 0.9 and hz == pytest.approx(3.0, abs=0.15)


def test_bouts() -> None:
    t = np.arange(150) / FS
    active = ((t > 1) & (t < 4)) | ((t > 4.1) & (t < 5)) | ((t > 7) & (t < 9))
    b = P.bouts(active, t, min_gap=0.3)
    assert b["n"] == 2 and b["pauses"] == 1
    assert b["longest_bout"] == pytest.approx(4.0, abs=0.2)
    assert b["mean_pause"] == pytest.approx(2.0, abs=0.2)
    assert P.bouts(np.zeros(150, bool), t)["n"] == 0


def test_silhouette_tracks_a_new_object_and_its_moving_share() -> None:
    rng = np.random.default_rng(3)
    sil = P.Silhouette(fps=15.0, scale=1.0)
    bg = np.full((60, 120), 80, np.uint8)
    for _ in range(30):
        out = sil.update(bg + rng.integers(0, 3, bg.shape).astype(np.uint8))
    assert out["sil_area"] == 0.0
    obj = bg.copy()
    obj[20:40, 30:90] = 180  # wide, flat object
    motion = np.zeros_like(bg)
    motion[20:40, 30:60] = 255  # its left half moves
    for _ in range(45):  # 3 s: must not be absorbed
        out = sil.update(obj, motion)
    assert out["sil_area"] == pytest.approx(20 * 60 / (60 * 120), rel=0.1)
    assert out["sil_aspect"] == pytest.approx(3.0, rel=0.1)
    assert out["sil_height"] == pytest.approx(20 / 60, rel=0.1)
    assert out["sil_moving"] == pytest.approx(0.5, abs=0.05)
    assert abs(out["sil_angle"]) < 0.1


def test_flow_coherence() -> None:
    one_way = np.zeros((10, 10, 2), np.float32)
    one_way[..., 0] = 1.0
    assert P.flow_coherence(one_way)["resultant"] == pytest.approx(1.0)
    back_forth = one_way.copy()
    back_forth[:5, :, 0] = -1.0
    c = P.flow_coherence(back_forth)
    assert c["resultant"] < 0.01 and c["axial"] == pytest.approx(1.0)
    rng = np.random.default_rng(4)
    ang = rng.uniform(0, 2 * np.pi, (40, 40))
    c = P.flow_coherence(np.stack([np.cos(ang), np.sin(ang)], -1))
    assert c["resultant"] < 0.1 and c["axial"] < 0.1
