"""Windowing and onset logic must match production; the sealed guard must fail closed."""

from __future__ import annotations

import json

import numpy as np
import pytest
from srlib import data
from srlib.baseline import Baseline, motion_frame_fn, to_frame_features
from srlib.proto import (
    ClipContext,
    OnsetFSM,
    compute_windows,
    extract_frames,
    iter_windows,
    run_decisions,
)

from vigil_edge.cli import build_config
from vigil_edge.config import WindowConfig
from vigil_edge.detectors.base import Detector
from vigil_edge.incidents import IncidentStateMachine
from vigil_edge.models import (
    DetectionResult,
    DetectorMode,
    FrameFeatures,
    IncidentEvent,
    IncidentEventType,
    SignalType,
)
from vigil_edge.profiles import get_profile
from vigil_edge.windowing import WindowAnalyzer


def _ff(i: int, t: float) -> FrameFeatures:
    return FrameFeatures(i, t, 0.01, 0.01, 0, 0, 0, 0, 0.5, 0, None, None, 0.0)


@pytest.mark.parametrize("jitter", [0.0, 0.01])
def test_iter_windows_matches_window_analyzer(jitter: float) -> None:
    rng = np.random.default_rng(1)
    t = np.arange(400) / 15.0 + rng.uniform(-jitter, jitter, 400)
    t.sort()
    wa = WindowAnalyzer(WindowConfig())
    want = []
    for i, ti in enumerate(t):
        w = wa.push(_ff(i, float(ti)))
        if w is not None:
            want.append((w.t_start, w.t_end, w.n_frames))
    got = [(t[lo], t[hi - 1], hi - lo) for lo, hi in iter_windows(t, 5.0, 0.5)]
    assert got == want and len(got) > 30


class _Det(Detector):
    name = "convulsion"
    signal_type = SignalType.CONVULSION

    def score(self, window):  # type: ignore[no-untyped-def]
        raise NotImplementedError


@pytest.mark.parametrize("seed", range(8))
def test_onset_fsm_matches_production(seed: int) -> None:
    rng = np.random.default_rng(seed)
    det = _Det(DetectorMode.ALERT, 0.5, 6.0, 0.6)
    det.weak_onset_seconds, det.strong_min_share = 14.0, 0.5
    cfg = build_config([], [])
    prod = IncidentStateMachine([det], get_profile(cfg.subject.profile), cfg.incident, 5.0, "t")
    inc = cfg.incident
    mine = OnsetFSM(6.0, 14.0, 0.5, 0.6, inc.gap_tolerance_seconds, inc.end_quiet_seconds,
                    inc.merge_gap_seconds, 5.0)  # fmt: skip
    want, got = [], []
    state = False
    for k in range(1200):
        t = 5.0 + 0.5 * k
        if rng.random() < 0.04:
            state = not state
        active = state and rng.random() < 0.85
        strong, cov = bool(rng.random() < 0.5), float(rng.uniform(0.2, 1.0))
        res = DetectionResult("convulsion", SignalType.CONVULSION, DetectorMode.ALERT, 0.7,
                              active, coverage=cov, strong=strong)  # fmt: skip
        for out in prod.update(t, [res]):
            if isinstance(out, IncidentEvent) and out.event_type is IncidentEventType.OPENED:
                want.append((out.incident.started_at, out.incident.opened_at))
        a = mine.update(t, active, strong, cov, 0.7)
        if a is not None:
            got.append((a.onset, a.t))
    assert len(want) >= 1
    assert np.allclose(want, got) and len(want) == len(got)


def test_onset_fsm_closeness() -> None:
    fsm = OnsetFSM(20.0)
    for k in range(12):  # windows ending 5.0..10.5 s, back-dated to 0: about half way
        fsm.update(5.0 + 0.5 * k, True)
    for k in range(12, 40):
        fsm.update(5.0 + 0.5 * k, False)
    assert 0.5 < fsm.closeness < 1.0 and fsm.short_by > 0


def _moving_frames(n: int = 240) -> tuple[np.ndarray, np.ndarray]:
    from srlib.bench import _synthetic_frames

    return _synthetic_frames(n, (192, 96)), np.arange(n) / 15.0


def test_baseline_runs_end_to_end_and_holds_back_a_steady_rhythm() -> None:
    frames, ts = _moving_frames(600)
    proto = Baseline("adr025")
    ctx = ClipContext("synthetic", "pi", (192, 96), 15.0, build_config([], []))
    table = extract_frames(proto.frame_extractor(ctx), frames, ts)
    assert len(table) == len(frames) - 1  # the first frame has no predecessor
    table.f.update(proto.prepare(table.t, table.f))
    res = run_decisions(proto, ctx, compute_windows(proto, ctx, table))
    assert res.windows and {"score", "active", "periodicity"} <= set(res.windows[0])
    # A 3 Hz sway shows at 3 Hz in the flow signal or at 6 Hz in the moving-area signal
    # (area changes twice per cycle); production takes whichever is clearer.
    hz = float(np.median([w["dominant_hz"] for w in res.windows]))
    assert min(abs(hz - 3.0), abs(hz - 6.0)) < 0.3
    # A perfectly steady rhythm is "steady": the deployed rule waits 40 s, so no alert yet.
    assert res.alerts == [] and 0.5 < res.closeness < 1.0


def test_frame_features_round_trip() -> None:
    frames, ts = _moving_frames(40)
    ctx = ClipContext("synthetic", "pi", (192, 96), 15.0, build_config([], []))
    table = extract_frames(motion_frame_fn(ctx), frames, ts)
    ff = to_frame_features(table.t, table.f)
    assert ff[5].motion_fraction == table.f["motion_fraction"][5]
    assert ff[5].cells.shape == (16, 32)


def test_sealed_clips_are_refused(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    cache = tmp_path / "cache"
    for name in ("open-clip", "secret-clip"):
        (cache / name).mkdir(parents=True)
        np.save(cache / name / "ts.npy", np.arange(3.0))
    bridge = tmp_path / "bridge" / "derived"
    bridge.mkdir(parents=True)
    np.save(bridge / "ts.npy", np.arange(3.0))
    (bridge / "meta.json").write_text(json.dumps({"group": "secret-clip", "kind": "pi"}))
    monkeypatch.setattr(data, "CACHE", cache)
    monkeypatch.setattr(data, "BRIDGE", tmp_path / "bridge")
    monkeypatch.setattr(data, "SEALED_FILE", tmp_path / "sealed.txt")
    with pytest.raises(data.SealedError):  # no list: fail closed
        data.load_clips()
    (tmp_path / "sealed.txt").write_text("")
    with pytest.raises(data.SealedError):  # empty list: fail closed
        data.load_clips()
    (tmp_path / "sealed.txt").write_text("#expect 2\nsecret-clip\n")
    with pytest.raises(data.SealedError):  # shorter than declared: fail closed
        data.get_clip("open-clip")
    monkeypatch.setattr(data, "RESEARCH", tmp_path)
    (tmp_path / "sealed.txt").write_text("#expect 1\nsecret-clip\n")
    assert [c.name for c in data.load_clips()] == ["open-clip"]
    with pytest.raises(data.SealedError):
        data.get_clip("secret-clip")
    with pytest.raises(data.SealedError):  # derived from a sealed clip
        data.get_clip("derived")
    names = {c.name for c in data.load_clips(unseal=True)}
    assert names == {"open-clip", "secret-clip", "derived"}
    assert data.get_clip("secret-clip", unseal=True).sealed
    assert "get_clip secret-clip" in (tmp_path / "unseal.log").read_text()


def test_cache_keys_follow_parameters_and_settings() -> None:
    from srlib.proto import Prototype
    from srlib.v2 import V2

    class P(Prototype):
        name = "p"

        def __init__(self, thr: int) -> None:
            self.thr = thr

    cfg = build_config([], [])
    ctx = ClipContext("c", "pi", (64, 32), 15.0, cfg)
    assert P(50).frame_key(ctx) != P(200).frame_key(ctx)
    assert P(50).frame_key(ctx) == P(50).frame_key(ctx)
    wide = ClipContext("c", "pi", (64, 32), 15.0, build_config([], ["preprocess.width=200"]))
    assert P(50).frame_key(ctx) != P(50).frame_key(wide)
    assert Baseline("adr025").frame_key(ctx) != Baseline("adr025").frame_key(wide)
    assert V2(14).frame_key(ctx) != V2(8).frame_key(ctx) != V2(8).frame_key(wide)
    with pytest.raises(ValueError):  # a rule cannot change the frames after the fact
        Baseline("x", ("preprocess.width=200",)).cfg(ctx)
