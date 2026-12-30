"""Perturbations, stabilisation and the benchmark helper."""

from __future__ import annotations

import shutil

import cv2
import numpy as np
import pytest
from srlib.bench import _synthetic_frames, benchmark
from srlib.perturb import PERTURBATIONS, blur, h264_roundtrip, perturbed
from srlib.proto import ClipContext
from srlib.stabilise import stabilise

from vigil_edge.cli import build_config


def test_perturbations_keep_shape_and_change_little() -> None:
    raw = _synthetic_frames(30, (96, 48))
    gray = np.stack([blur(f) for f in raw])
    ts = np.arange(30) / 15.0
    base, t0 = perturbed("base", gray, raw, ts)
    assert np.array_equal(np.stack(list(base)), gray) and t0 is ts
    for name in PERTURBATIONS:
        frames, t = perturbed(name, gray, raw, ts)
        out = np.stack(list(frames))
        assert out.shape[1:] == gray.shape[1:] and out.dtype == np.uint8
        if name.startswith("drop"):
            assert len(out) == len(t) < 30
            continue
        assert len(out) == len(t) == (27 if name == "shift" else 30)
        ref = gray[3:] if name == "shift" else gray
        mean_diff = float(np.mean(np.abs(out.astype(int) - ref.astype(int))))
        assert mean_diff < 40, name
        if name != "shift":
            assert mean_diff > 0, name
    with pytest.raises(FileNotFoundError):
        perturbed("noise", gray, None, ts)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_h264_round_trip_keeps_frame_count_and_content() -> None:
    raw = _synthetic_frames(20, (97, 49))  # odd sizes are padded internally
    out = h264_roundtrip(raw, 15.0)
    assert out.shape == raw.shape
    assert np.mean(np.abs(out.astype(int) - raw.astype(int))) < 6


def test_stabilise_removes_synthetic_shake() -> None:
    rng = np.random.default_rng(5)
    scene = cv2.GaussianBlur(rng.integers(0, 255, (300, 300)).astype(np.uint8), (7, 7), 0)
    frames, shifts = [], []
    pos = np.array([0.0, 0.0])
    for _ in range(40):
        pos = 0.8 * pos + rng.normal(0, 2.0, 2)
        m = np.array([[1, 0, -90 - pos[0]], [0, 1, -90 - pos[1]]])
        frames.append(cv2.warpAffine(scene, m, (120, 120)))
        shifts.append(pos.copy())
    st = stabilise(frames)
    centre = np.array([mm @ np.array([60, 60, 1.0]) for mm in st.m])[:, :2]
    truth = np.array(shifts) + centre[0] - shifts[0]
    assert np.abs(centre - truth).max() < 1.0  # sub-pixel lock, no drift over 40 frames
    assert st.seen.sum() > 120 * 120


def test_benchmark_reports_labelled_estimates() -> None:
    from srlib.baseline import Baseline

    ctx = ClipContext("synthetic", "pi", (192, 96), 15.0, build_config([], []))
    r = benchmark(Baseline("adr025"), ctx, seconds=8.0)
    assert r["frame_ms"] > 0 and r["window_ms_p95"] > 0
    assert any(k.endswith("ESTIMATE") for k in r)
