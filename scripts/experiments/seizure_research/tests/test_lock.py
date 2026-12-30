"""Local rhythm cues and the rule engine on synthetic inputs."""

from __future__ import annotations

import numpy as np
import pytest
from srlib import lock as lk
from srlib.baseline import Baseline
from srlib.bench import _synthetic_frames
from srlib.proto import ClipContext, compute_windows, extract_frames, run_decisions
from srlib.rules import Rule, decide
from srlib.v2 import V2, visible_only

from vigil_edge.cli import build_config

FS = 15.0
N = 75
T = np.arange(N) / FS


def _scene(seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).normal(0, 0.3, (N, 12, 20))


def test_lock_finds_one_steady_local_oscillator() -> None:
    x = _scene()
    x[:, 4:7, 5:8] += 6 * np.sin(2 * np.pi * 4.0 * T)[:, None, None]
    # a much larger irregular movement elsewhere must not hide it
    rng = np.random.default_rng(1)
    x[:, 8:11, 12:18] += np.cumsum(rng.normal(0, 3, N))[:, None, None]
    res = lk.lock(x, FS)
    assert res.lock > 0.85 and res.hz == pytest.approx(4.0, abs=0.15)
    assert 3 <= res.row <= 7 and 4 <= res.col <= 8


def test_lock_is_low_for_wandering_rate_and_for_slow_rhythm() -> None:
    rng = np.random.default_rng(2)
    rate = 3.5 + 1.3 * np.sin(2 * np.pi * 0.35 * T) + rng.normal(0, 0.8, N)
    x = _scene(3)
    x[:, 4:7, 5:8] += 6 * np.sin(2 * np.pi * np.cumsum(rate) / FS)[:, None, None]
    assert lk.lock(x, FS).lock < 0.7
    y = _scene(4)
    y[:, 4:7, 5:8] += 6 * np.sin(2 * np.pi * 1.8 * T)[:, None, None]  # below the scratch band
    assert lk.lock(y, FS).lock < 0.4
    assert lk.lock(np.zeros((N, 6, 6)), FS).lock == 0.0


def test_fast_lock_matches_reference() -> None:
    fast = lk.FastLock(N, FS)
    for seed, hz in enumerate((3.0, 3.7, 4.4, 5.2)):
        x = _scene(seed)
        x[:, 2:5, 3:6] += 5 * np.sin(2 * np.pi * hz * T)[:, None, None]
        x[:, 7:10, 10:15] += 4 * np.sin(2 * np.pi * 1.6 * T + 1)[:, None, None]
        a, b = lk.lock(x, FS), fast(x)
        assert b.lock == pytest.approx(a.lock, abs=0.06)
        assert b.hz == pytest.approx(a.hz, abs=0.21)


def test_agreement_separates_one_rate_from_several() -> None:
    one = _scene(5)
    for r, c in ((2, 3), (6, 10), (9, 15)):
        one[:, r : r + 2, c : c + 2] += 5 * np.sin(2 * np.pi * 3.8 * T + r)[:, None, None]
    a = lk.agreement(one, FS)
    assert a.agreement > 0.95 and a.hz == pytest.approx(3.8, abs=0.15) and a.regions == 3
    many = _scene(6)
    for (r, c), hz in zip(((2, 3), (6, 10), (9, 15)), (2.0, 3.1, 4.6), strict=True):
        many[:, r : r + 2, c : c + 2] += 5 * np.sin(2 * np.pi * hz * T)[:, None, None]
    b = lk.agreement(many, FS)
    assert b.agreement < 0.6 and b.top_share < 0.6
    drift = _scene(7)
    drift[:, 2:6, 2:6] += 20 * np.sin(2 * np.pi * 0.5 * T)[:, None, None]
    assert lk.agreement(drift, FS).low_share > 0.8


def _run_v2(frames: np.ndarray, rule: Rule) -> tuple[list[float], list[dict]]:
    ts = np.arange(len(frames)) / FS
    cfg = build_config([], [])
    ctx = ClipContext("synthetic", "pi", (frames.shape[2], frames.shape[1]), FS, cfg)
    proto = V2(rule.thr)
    table = extract_frames(proto.frame_extractor(ctx), frames, ts)
    table.f.update(proto.prepare(table.t, table.f))
    wins = compute_windows(proto, ctx, table)
    alerts, _close, kept = decide(rule, cfg, wins)
    return [a.t for a in alerts], kept


def test_default_rule_equals_production_baseline() -> None:
    frames = _synthetic_frames(700, (192, 96), seed=3)
    frames[300:] = frames[300]  # movement stops at 20 s
    cfg = build_config([], ["detectors.convulsion.steady_onset_seconds=16"])
    ctx = ClipContext("synthetic", "pi", (192, 96), FS, cfg)
    base = Baseline("x", ("detectors.convulsion.steady_onset_seconds=16",))
    ts = np.arange(len(frames)) / FS
    tb = extract_frames(base.frame_extractor(ctx), frames, ts)
    tb.f.update(base.prepare(tb.t, tb.f))
    ref = run_decisions(base, ctx, compute_windows(base, ctx, tb))
    proto = V2()
    t2 = extract_frames(proto.frame_extractor(ctx), frames, ts)
    t2.f.update(proto.prepare(t2.t, t2.f))
    alerts, _c, kept = decide(Rule(long_onset=16.0), cfg, compute_windows(proto, ctx, t2))
    assert [a.t for a in alerts] == [a.t for a in ref.alerts] and len(alerts) == 1
    assert [w["score"] for w in kept] == [w["score"] for w in ref.windows]


def test_selector_only_chooses_the_onset_and_never_suppresses() -> None:
    frames = _synthetic_frames(900, (192, 96), seed=1)  # steady 3 Hz sway for 60 s
    short, _ = _run_v2(frames, Rule(selector="none", onset=10.0, long_onset=30.0))
    lockd, kept = _run_v2(frames, Rule(selector="lock", sel_cut=0.75, onset=10.0, long_onset=30.0))
    assert len(short) == 1 and len(lockd) == 1  # still alerts, later
    assert short[0] < 12.5 and 28.0 < lockd[0] < 33.0
    assert np.median([w["lock"] for w in kept if w["active"]]) > 0.75


def test_lagged_channel_sees_slow_small_motion_better() -> None:
    rng = np.random.default_rng(5)
    base = rng.integers(70, 90, (96, 192)).astype(np.uint8)
    frames = np.repeat(base[None], 300, axis=0).copy()
    for i in range(300):  # a faint bar sweeping slowly back and forth at 1.8 Hz
        x = int(96 + 10 * np.sin(2 * np.pi * 1.8 * i / FS))
        frames[i, 40:56, x : x + 6] += 22
    _, kept = _run_v2(frames, Rule())
    w = kept[len(kept) // 2]
    assert w["act_l4"] > 1.2 * w["act_fast"] > 0
    assert w["ar_m4_0"] >= w["ar_fast_0"]


def test_visible_only_freezes_the_rest() -> None:
    frames = _synthetic_frames(450, (192, 96), seed=2)
    ts = np.arange(450) / FS
    cfg = build_config([], [])
    ctx = ClipContext("synthetic", "pi", (192, 96), FS, cfg)
    proto = V2()
    tb = extract_frames(proto.frame_extractor(ctx), frames, ts)
    f = visible_only(tb.t, tb.f, 10.0, 20.0)
    out = tb.t < 9.9
    assert f["motion_fraction"][out].max() == 0 and f["lag4"][tb.t > 20.2].max() == 0
    assert np.isnan(f["centroid"][out]).all()
    assert np.ptp(f["cellsig"][out], axis=0).max() == 0
    inside = (tb.t > 10.5) & (tb.t < 19.5)
    assert np.array_equal(f["motion_fraction"][inside], tb.f["motion_fraction"][inside])
