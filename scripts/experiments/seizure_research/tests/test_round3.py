"""Round-3 additions: recent-evidence onset, exact fast lock, v3 window features."""

from __future__ import annotations

import numpy as np
from srlib import lock as lk
from srlib.bench import _synthetic_frames
from srlib.lockfast import ExactLock
from srlib.proto import ClipContext, compute_windows, extract_frames
from srlib.rules import OnsetFSM, RecentFSM
from srlib.v3 import V3

from vigil_edge.cli import build_config

ARGS = (15.0, 40.0, 0.5, 0.6, 3.0, 8.0, 20.0, 5.0)


def _first_alert(fsm: OnsetFSM, strong_from: float, until: float = 80.0) -> float | None:
    for k in range(int(until / 0.5)):
        t = 5.0 + 0.5 * k
        a = fsm.update(t, True, strong=t >= strong_from)
        if a is not None:
            return t
    return None


def test_recent_evidence_opens_the_short_onset_after_a_long_steady_start() -> None:
    # 20 s of steady (not strong) activity, then strong activity.
    base = _first_alert(OnsetFSM(*ARGS), strong_from=25.0)
    recent = _first_alert(RecentFSM(*ARGS, recent=15.0, need=15), strong_from=25.0)
    assert base is not None and recent is not None
    assert recent < base
    assert recent >= 25.0 + 7.0  # needs 15 strong windows first


def test_recent_evidence_never_fires_on_steady_activity_and_never_delays() -> None:
    never = 1e9
    assert (
        _first_alert(RecentFSM(*ARGS, recent=15.0, need=15), strong_from=never, until=33.0) is None
    )
    for start in (0.0, 8.0, 14.0, 30.0):
        a = _first_alert(OnsetFSM(*ARGS), strong_from=start)
        b = _first_alert(RecentFSM(*ARGS, recent=15.0, need=15), strong_from=start)
        assert a is not None and b is not None and b <= a


def test_exact_lock_equals_reference() -> None:
    rng = np.random.default_rng(3)
    n, fs = 71, 14.25
    t = np.arange(n) / fs
    fast = ExactLock(n, fs)
    for seed in range(6):
        x = rng.normal(0, 0.4, (n, 23, 48))
        x[:, 5:8, 10:13] += 5 * np.sin(2 * np.pi * (3.0 + 0.3 * seed) * t)[:, None, None]
        x[:, 15:20, 30:40] += np.cumsum(rng.normal(0, 2, n))[:, None, None]
        ref = lk.lock(x, fs)
        got = fast(x)
        assert abs(ref.lock - got.lock) < 1e-9 and (ref.row, ref.col) == (got.row, got.col)
        med = np.median(x.reshape(n, -1), axis=1)[:, None, None]
        assert abs(fast(x - med, centered=True).lock - ref.lock) < 1e-9
    assert fast(np.zeros((n, 23, 48))).lock == 0.0


def test_v3_adds_adaptive_floor_and_relative_travel() -> None:
    frames = _synthetic_frames(240, (192, 96))
    cfg = build_config([], [])
    ctx = ClipContext("synthetic", "pi", (192, 96), 15.0, cfg)
    proto = V3(14)
    table = extract_frames(proto.frame_extractor(ctx), frames, np.arange(len(frames)) / 15.0)
    table.f.update(proto.prepare(table.t, table.f))
    wins = compute_windows(proto, ctx, table)
    assert wins and all(k in wins[-1] for k in ("ar_fast_ad", "ad_floor", "travel_rel"))
    assert all(w["ad_floor"] >= 0.00032 for w in wins)


def test_profile_reproduces_lock_and_higher_share_only_lowers_it() -> None:
    from srlib.v4 import pick, profile

    rng = np.random.default_rng(5)
    n, fs = 75, 15.0
    t = np.arange(n) / fs
    x = rng.normal(0, 0.4, (n, 23, 48))
    x[:, 5:7, 10:12] += 3 * np.sin(2 * np.pi * 4.0 * t)[:, None, None]  # small steady spot
    x[:, 12:20, 25:40] += np.cumsum(rng.normal(0, 4, (n, 8, 15)), axis=0)  # big irregular area
    prof = profile(x, fs)
    for m in (0.05, 0.15):
        assert abs(pick(prof, m)[0] - lk.lock(x, fs, min_energy=m).lock) < 1e-9
    assert pick(prof, 0.15)[0] <= pick(prof, 0.05)[0]


def test_second_locked_spot_needs_distance_and_another_rate() -> None:
    from srlib.v4 import pick, profile

    n, fs = 75, 15.0
    t = np.arange(n) / fs
    base = np.random.default_rng(6).normal(0, 0.05, (n, 23, 48))
    one = base.copy()
    one[:, 5:7, 10:12] += 3 * np.sin(2 * np.pi * 4.0 * t)[:, None, None]
    two = one.copy()
    two[:, 15:17, 35:37] += 3 * np.sin(2 * np.pi * 3.2 * t)[:, None, None]
    same = one.copy()
    same[:, 15:17, 35:37] += 3 * np.sin(2 * np.pi * 4.0 * t + 1.0)[:, None, None]
    assert pick(profile(one, fs), 0.15, 0.5)[2] < 0.5
    assert pick(profile(two, fs), 0.15, 0.5)[2] > 0.7
    assert pick(profile(same, fs), 0.15, 0.5)[2] < 0.5
