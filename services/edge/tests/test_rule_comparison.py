"""Local steadiness cue, recent-evidence rule and the silent rule comparison.

Synthetic signals only: these check the arithmetic and the plumbing, and that the
comparison can never change an alert. They say nothing about real-world accuracy.
"""

from __future__ import annotations

import itertools
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from helpers import CONVULSING_WINDOW, QUIET_WINDOW, frame_features, result, textured, window
from vigil_edge.comparison import RuleComparator, comparison_rules
from vigil_edge.config import (
    ConfigError,
    ConvulsionConfig,
    IncidentConfig,
    MotionConfig,
    RecordingConfig,
    VigilConfig,
    WindowConfig,
    config_from_dict,
)
from vigil_edge.detectors import ConvulsionDetector, build_detectors
from vigil_edge.incidents import IncidentStateMachine, Output
from vigil_edge.models import (
    ComparisonDetection,
    DetectorMode,
    IncidentEvent,
    IncidentEventType,
    MonitorState,
    RuleComparison,
    SignalType,
    WindowFeatures,
)
from vigil_edge.motion import MotionFeatureExtractor
from vigil_edge.outputs import comparison_line, output_to_dict
from vigil_edge.pipeline import Pipeline, WindowRecord, run_pipeline
from vigil_edge.profiles import get_profile
from vigil_edge.service import EdgeService
from vigil_edge.sources.synthetic import SyntheticSource, get_scenario
from vigil_edge.store import LocalStore
from vigil_edge.window_log import WindowLog
from vigil_edge.windowing import LocalLock, WindowAnalyzer, slow_share

FS = 15.0
N = 75
ROWS, COLS = 14, 20
BAND = (2.8, 5.5)


# --------------------------------------------------------------------------- lock


def reference_lock(x: np.ndarray, fs: float, min_energy: float) -> tuple[float, float]:
    """The cue written the slow, obvious way: a spectrum for every cell."""
    n = x.shape[0]
    flat = x.reshape(n, -1).astype(np.float64)
    t = np.linspace(-1.0, 1.0, n)
    design = np.stack([np.ones(n), t, t * t], axis=1)
    coef, *_ = np.linalg.lstsq(design, flat, rcond=None)
    flat = (flat - design @ coef) * np.hanning(n)[:, None]
    freqs = np.fft.rfftfreq(256, 1.0 / fs)
    keep = freqs >= 1.0
    f = freqs[keep]
    p = (np.abs(np.fft.rfft(flat, 256, axis=0)) ** 2)[keep].reshape(-1, *x.shape[1:])
    pad = np.pad(p, ((0, 0), (2, 2), (2, 2)))
    spots = sum(pad[:, i : i + x.shape[1], j : j + x.shape[2]] for i in range(5) for j in range(5))
    total = spots.sum(axis=0)
    energy = float(p.sum())
    idx = np.flatnonzero((f >= BAND[0]) & (f <= BAND[1]))
    best, best_hz = 0.0, 0.0
    for r in range(x.shape[1]):
        for c in range(x.shape[2]):
            if energy <= 0 or total[r, c] < min_energy * energy:
                continue
            hz = f[idx[np.argmax(spots[idx, r, c])]]
            near = np.abs(f - hz) <= 2.0 * fs / n + 1e-9
            ratio = float(spots[near, r, c].sum() / total[r, c])
            if ratio > best:
                best, best_hz = ratio, float(hz)
    return min(1.0, best), best_hz


def cells(seed: int = 0, noise: float = 0.3) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, noise, (N, ROWS, COLS))


def tone(hz: float, amplitude: float = 8.0) -> np.ndarray:
    return amplitude * np.sin(2 * np.pi * hz * np.arange(N) / FS)


def wander(lo: float, hi: float, amplitude: float = 8.0, seed: int = 1) -> np.ndarray:
    """An oscillation whose rate keeps changing (uneven motion)."""
    rng = np.random.default_rng(seed)
    hz = np.repeat(rng.uniform(lo, hi, N // 5 + 1), 5)[:N]
    return amplitude * np.sin(2 * np.pi * np.cumsum(hz) / FS)


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("min_energy", [0.05, 0.15])
def test_lock_matches_the_plain_definition(seed: int, min_energy: float) -> None:
    x = cells(seed, noise=1.0)
    x[:, 3:6, 4:7] += tone(3.7)[:, None, None]
    x[:, 8:12, 10:16] += wander(1.5, 5.0, seed=seed)[:, None, None]
    fs = FS * (1 + 0.01 * seed)  # the measured rate is never exactly nominal
    got = LocalLock(BAND, min_energy)(x, fs)
    want = reference_lock(x, fs, min_energy)
    # The cue uses single precision for speed; its decision limit is 0.70.
    assert got[0] == pytest.approx(want[0], abs=1e-6)
    assert got[1] == pytest.approx(want[1], abs=1e-9)


@pytest.mark.parametrize("fs", [10.0, 11.0, 12.5, 15.0, 25.0])
@pytest.mark.parametrize("corner", [(0, 0), (ROWS - 5, COLS - 5)])
def test_lock_matches_at_other_rates_and_picture_corners(
    fs: float, corner: tuple[int, int]
) -> None:
    # 10 and 11 fps put the highest rate (Nyquist) inside the band's search range.
    r, c = corner
    x = cells(4, noise=1.0)
    x[:, r : r + 5, c : c + 5] += (12 * np.sin(2 * np.pi * 4.6 * np.arange(N) / fs))[:, None, None]
    got = LocalLock(BAND, 0.15)(x, fs)
    want = reference_lock(x, fs, 0.15)
    assert want[0] > 0.5
    assert got[0] == pytest.approx(want[0], abs=1e-6)
    assert got[1] == pytest.approx(want[1], abs=1e-9)


def test_one_steady_spot_locks_and_uneven_motion_does_not() -> None:
    lock = LocalLock(BAND, 0.15)
    steady = cells()
    steady[:, 5:8, 8:11] += tone(4.0)[:, None, None]
    value, hz = lock(steady, FS)
    assert value > 0.85 and hz == pytest.approx(4.0, abs=0.15)

    uneven = cells()
    uneven[:, 2:12, 3:17] += wander(1.5, 5.5)[:, None, None]
    assert lock(uneven, FS)[0] < 0.6


def test_small_steady_spot_beside_larger_uneven_motion_is_not_a_lock() -> None:
    x = cells()
    x[:, 0:3, 0:3] += tone(4.0, amplitude=11.0)[:, None, None]  # a small steady spot
    x[:, 6:14, 8:20] += wander(1.5, 5.5, amplitude=10.0)[:, None, None]  # the body
    assert LocalLock(BAND, 0.05)(x, FS)[0] > 0.7  # a low energy share is fooled
    assert LocalLock(BAND, 0.15)(x, FS)[0] < 0.7  # the adopted share is not


def test_lock_handles_empty_and_short_input() -> None:
    lock = LocalLock(BAND, 0.15)
    assert lock(np.zeros((N, ROWS, COLS)), FS) == (0.0, 0.0)
    assert lock(cells()[:10], FS) == (0.0, 0.0)
    assert lock(cells(), 0.0) == (0.0, 0.0)
    assert lock(cells(), 4.0) == (0.0, 0.0)  # band above the Nyquist rate


def test_slow_share_separates_swaying_from_limb_rate() -> None:
    t = np.arange(N) / FS
    assert slow_share(np.sin(2 * np.pi * 0.6 * t), FS) > 0.8
    assert slow_share(np.sin(2 * np.pi * 3.5 * t), FS) < 0.05
    assert slow_share(np.zeros(N), FS) == 0.0
    assert slow_share(np.ones(8), FS) == 0.0


def test_window_carries_lock_only_for_sustained_motion() -> None:
    analyzer = WindowAnalyzer(WindowConfig())
    grid = cells()
    grid[:, 5:8, 8:11] += tone(4.0)[:, None, None]

    def frames(motion: float) -> list:  # type: ignore[type-arg]
        return [
            frame_features(
                i / FS,
                motion_fraction=motion,
                flow_dx=0.1 * float(np.sin(2 * np.pi * 4.0 * i / FS)),
                grey_cells=grid[i].astype(np.float32),
            )
            for i in range(N)
        ]

    moving = analyzer.compute(frames(0.02))
    assert moving.lock > 0.85 and moving.lock_hz == pytest.approx(4.0, abs=0.15)
    assert moving.slow_share < 0.05
    still = analyzer.compute(frames(0.0))
    assert still.lock == 0.0
    no_grid = analyzer.compute([replace(f, grey_cells=None) for f in frames(0.02)])
    assert no_grid.lock == 0.0


def test_motion_stage_provides_centred_grey_cells() -> None:
    h, w = 120, 160
    roi = np.full((h, w), 255, np.uint8)
    ext = MotionFeatureExtractor(MotionConfig(), roi, FS)
    img = textured(h, w)
    assert ext.process(img, 0.0, 0) is None
    f = ext.process(img, 1 / FS, 1)
    assert f is not None and f.grey_cells is not None
    assert f.grey_cells.shape == (h // 3, w // 3)  # 160 / 48 columns -> 3 px cells
    assert f.grey_cells.dtype == np.float32
    assert float(np.median(f.grey_cells)) == pytest.approx(0.0, abs=1e-4)
    # A uniform exposure step changes nothing after the median is removed.
    brighter = ext.process(np.clip(img.astype(np.int16) + 9, 0, 255).astype(np.uint8), 2 / FS, 2)
    assert brighter is not None and brighter.grey_cells is not None
    assert float(np.abs(brighter.grey_cells - f.grey_cells).max()) < 1.0

    for cfg in (MotionConfig(lock_columns=0), MotionConfig(stabilize=True)):
        off = MotionFeatureExtractor(cfg, roi, FS)
        off.process(img, 0.0, 0)
        g = off.process(img, 1 / FS, 1)
        assert g is not None and g.grey_cells is None


# --------------------------------------------------------------------------- detector


def test_default_selector_is_periodicity_and_ignores_the_new_cues() -> None:
    det = ConvulsionDetector(ConvulsionConfig())
    assert det.cfg.selector == "periodicity"
    assert det.recent_min_windows == 0  # recent-evidence rule is off for ADR-025
    uneven = replace(CONVULSING_WINDOW, periodicity=0.4, lock=0.95, slow_share=0.9)
    steady = replace(CONVULSING_WINDOW, periodicity=0.9, lock=0.1, slow_share=0.0)
    assert det.evaluate(uneven).strong and not det.evaluate(steady).strong


def test_lock_selector_calls_locked_or_slow_windows_scratch_like() -> None:
    det = ConvulsionDetector(ConvulsionConfig(selector="lock"), step_seconds=0.5)
    assert det.recent_seconds == 15.0 and det.recent_min_windows == 15
    base = replace(CONVULSING_WINDOW, periodicity=0.9)  # periodicity no longer decides
    assert det.evaluate(replace(base, lock=0.3, slow_share=0.1)).strong
    assert not det.evaluate(replace(base, lock=0.7, slow_share=0.1)).strong
    assert not det.evaluate(replace(base, lock=0.3, slow_share=0.3)).strong
    # The selector never changes the score or the suppressions.
    ref = ConvulsionDetector(ConvulsionConfig()).evaluate(base)
    got = det.evaluate(replace(base, lock=0.9))
    assert (got.score, got.active, got.suppressed_by) == (ref.score, ref.active, ref.suppressed_by)


def test_both_selector_needs_the_two_cues_to_agree_that_motion_is_unsteady() -> None:
    det = ConvulsionDetector(ConvulsionConfig(selector="both"), step_seconds=0.5)
    assert det.recent_seconds == 15.0 and det.recent_min_windows == 15
    base = replace(CONVULSING_WINDOW, periodicity=0.4, lock=0.3, slow_share=0.1)
    assert det.evaluate(base).strong
    for steady in ({"periodicity": 0.65}, {"lock": 0.7}, {"slow_share": 0.3}):
        got = det.evaluate(replace(base, **steady))
        assert not got.strong and got.active  # delayed, never suppressed


def test_selector_and_comparison_settings_are_validated() -> None:
    with pytest.raises(ConfigError):
        ConvulsionConfig(selector="magic")
    with pytest.raises(ConfigError):
        ConvulsionConfig(lock_steady=0.0)
    with pytest.raises(ConfigError):
        ConvulsionConfig(compare_report_seconds=0.0)
    with pytest.raises(ConfigError):
        MotionConfig(lock_columns=4)
    with pytest.raises(ConfigError):
        WindowConfig(lock_energy_share=1.0)


def test_defaults_keep_two_detectors_and_adr025_alerting() -> None:
    cfg = VigilConfig()
    assert [d.name for d in build_detectors(cfg)] == ["convulsion", "vomiting"]
    conv = cfg.detectors.convulsion
    assert (conv.selector, conv.onset_seconds, conv.steady_onset_seconds) == (
        "periodicity",
        15.0,
        40.0,
    )
    assert conv.compare and not cfg.recording.record_comparison and not cfg.service.window_log


def test_rule_version_changes_only_when_alerting_can_change() -> None:
    base = VigilConfig()

    def with_conv(**kw: object) -> VigilConfig:
        conv = replace(base.detectors.convulsion, **kw)  # type: ignore[arg-type]
        return base.with_overrides(detectors=replace(base.detectors, convulsion=conv))

    same = [
        with_conv(compare=False),
        with_conv(compare_report_seconds=30.0),
        with_conv(lock_steady=0.5, slow_share_max=0.5, recent_seconds=0.0),
        base.with_overrides(motion=replace(base.motion, lock_columns=0)),
        base.with_overrides(window=replace(base.window, lock_energy_share=0.05)),
    ]
    assert {c.rule_version for c in same} == {base.rule_version}
    lock = with_conv(selector="lock")
    assert lock.rule_version != base.rule_version
    assert with_conv(selector="lock", lock_steady=0.6).rule_version != lock.rule_version
    assert with_conv(selector="lock", compare=False).rule_version == lock.rule_version
    assert with_conv(selector="both").rule_version not in (base.rule_version, lock.rule_version)
    assert with_conv(onset_seconds=14.0).rule_version != base.rule_version


# --------------------------------------------------------------------------- state machine

STEP = 0.5
FIRST = window(active_ratio=0.1)


def lock_fsm(recent_seconds: float = 15.0) -> IncidentStateMachine:
    counter = itertools.count(1)
    det = ConvulsionDetector(
        ConvulsionConfig(selector="lock", recent_seconds=recent_seconds), step_seconds=STEP
    )
    return IncidentStateMachine(
        [det],
        get_profile("dog"),
        IncidentConfig(),
        window_seconds=5.0,
        rule_version="test",
        id_factory=lambda: f"id-{next(counter)}",
    )


def drive(fsm: IncidentStateMachine, until: float, strong_from: float) -> list[Output]:
    out: list[Output] = []
    t = 0.0
    while t <= until + 1e-9:
        out += fsm.update(t, [result("convulsion", True, strong=t >= strong_from)], FIRST)
        t = round(t + STEP, 6)
    return out


def opened_at(outs: list[Output]) -> list[float]:
    return [
        o.at
        for o in outs
        if isinstance(o, IncidentEvent) and o.event_type is IncidentEventType.OPENED
    ]


def test_recent_evidence_opens_the_short_onset_after_a_steady_start() -> None:
    # 20 s of scratch-like motion, then uneven motion: 15 strong windows are in hand
    # 7 s later, long before strong windows are half of the candidate (at 40 s).
    assert opened_at(drive(lock_fsm(), 60.0, strong_from=20.0)) == [27.0]
    # Without the rule the candidate waits for the majority, i.e. the long onset.
    assert opened_at(drive(lock_fsm(recent_seconds=0.0), 60.0, strong_from=20.0)) == [39.5]


def test_recent_evidence_never_fires_before_the_short_onset_or_on_steady_motion() -> None:
    assert opened_at(drive(lock_fsm(), 60.0, strong_from=0.0)) == [15.0]  # plain short onset
    assert opened_at(drive(lock_fsm(), 60.0, strong_from=5.0)) == [15.0]
    assert opened_at(drive(lock_fsm(), 60.0, strong_from=1e9)) == [40.0]  # steady throughout


def test_recent_evidence_needs_enough_windows_inside_the_last_seconds() -> None:
    fsm = lock_fsm()
    out: list[Output] = []
    t = 0.0
    while t <= 38.0:
        # After 20 s only every third window is strong: never 15 within 15 s.
        strong = t >= 20.0 and round(t / STEP) % 3 == 0
        out += fsm.update(t, [result("convulsion", True, strong=strong)], FIRST)
        t = round(t + STEP, 6)
    assert opened_at(out) == []


def test_candidate_view_reports_the_candidate() -> None:
    fsm = lock_fsm()
    assert fsm.candidate("convulsion") is None
    drive(fsm, 5.0, strong_from=0.0)
    view = fsm.candidate("convulsion")
    assert view is not None and view.active_windows == 11 and not view.confirmed
    assert fsm.candidate("nothing") is None


# --------------------------------------------------------------------------- comparison


def comparator(**conv: object) -> RuleComparator:
    cfg = VigilConfig().with_overrides(
        detectors=replace(
            VigilConfig().detectors,
            convulsion=ConvulsionConfig(**conv),  # type: ignore[arg-type]
        )
    )
    return RuleComparator(cfg, get_profile("dog"))


def feed(
    cmp: RuleComparator, until: float, **features: float
) -> list[ComparisonDetection | RuleComparison]:
    out: list[ComparisonDetection | RuleComparison] = []
    t = 5.0
    while t <= until + 1e-9:
        w = replace(CONVULSING_WINDOW, t_start=t - 5.0, t_end=t, **features)
        out += cmp.update(w)
        t = round(t + STEP, 6)
    for i in range(1, 9):  # quiet: the candidate ends after the gap tolerance
        tq = round(until + i * STEP, 6)
        out += cmp.update(replace(QUIET_WINDOW, t_start=tq - 5.0, t_end=tq))
    return out


def summaries(outs: list[ComparisonDetection | RuleComparison]) -> list[RuleComparison]:
    return [o for o in outs if isinstance(o, RuleComparison)]


def test_rules_are_all_shadow_copies_of_the_alerting_settings() -> None:
    rules = comparison_rules(ConvulsionConfig())
    assert list(rules) == ["alerting", "lock", "both", "fixed25"]
    assert all(r.mode is DetectorMode.SHADOW for r in rules.values())
    assert rules["alerting"] == replace(ConvulsionConfig(), mode=DetectorMode.SHADOW)
    assert rules["lock"].selector == "lock"
    f25 = rules["fixed25"]
    assert (f25.onset_seconds, f25.steady_onset_seconds, f25.slow_rhythm_hz) == (25.0, 25.0, 1.8)
    assert list(comparison_rules(ConvulsionConfig(selector="lock"))) == [
        "alerting",
        "periodicity",
        "both",
        "fixed25",
    ]


def test_steady_locked_motion_only_the_25_second_rule_would_alert() -> None:
    # A 32 s scratch: steady (ADR-025 waits for 40 s), locked (so does "lock").
    outs = feed(comparator(), 32.0, periodicity=0.9, lock=0.9)
    [line] = summaries(outs)
    assert line.verdicts["alerting"] is None and line.verdicts["lock"] is None
    assert line.verdicts["fixed25"] == pytest.approx(25.0, abs=0.6)
    assert line.lasted == pytest.approx(32.0, abs=0.6)
    assert line.stats["uneven_share"] == 0.0 and line.stats["unlocked_share"] == 0.0
    [moment] = [o for o in outs if isinstance(o, ComparisonDetection)]
    assert moment.rule == "fixed25" and moment.at == pytest.approx(25.0, abs=0.6)


def test_periodic_but_unlocked_motion_only_the_lock_rule_would_alert() -> None:
    outs = feed(comparator(), 22.0, periodicity=0.9, lock=0.2)
    [line] = summaries(outs)
    assert line.verdicts["alerting"] is None and line.verdicts["fixed25"] is None
    assert line.verdicts["lock"] == pytest.approx(15.0, abs=0.6)
    assert line.verdicts["both"] is None


def test_uneven_but_locked_motion_only_the_alerting_rule_alerts() -> None:
    [line] = summaries(feed(comparator(), 22.0, periodicity=0.4, lock=0.9))
    assert line.verdicts["alerting"] == pytest.approx(15.0, abs=0.6)
    assert line.verdicts["lock"] is None and line.verdicts["fixed25"] is None
    assert line.verdicts["both"] is None


def test_agreement_rule_alerts_on_uneven_unlocked_motion_and_on_long_steady_motion() -> None:
    [line] = summaries(feed(comparator(), 22.0, periodicity=0.4, lock=0.2))
    assert line.verdicts["both"] == pytest.approx(15.0, abs=0.6)
    [line] = summaries(feed(comparator(), 50.0, periodicity=0.9, lock=0.9))
    assert line.verdicts["both"] == pytest.approx(40.0, abs=0.6)


def test_short_candidates_are_not_reported() -> None:
    assert feed(comparator(), 11.0, periodicity=0.4, lock=0.2) == []  # lasted 11 s
    assert len(summaries(feed(comparator(), 14.0, periodicity=0.4, lock=0.2))) == 1


def test_finish_reports_the_candidate_in_progress() -> None:
    cmp = comparator()
    t = 5.0
    while t <= 25.0:
        cmp.update(replace(CONVULSING_WINDOW, t_start=t - 5.0, t_end=t, periodicity=0.4))
        t = round(t + STEP, 6)
    [line] = summaries(cmp.finish(25.0))
    assert line.verdicts["alerting"] is not None
    assert cmp.finish(25.0) == []


def test_comparison_outputs_are_plain_numbers() -> None:
    [line] = summaries(feed(comparator(), 32.0, periodicity=0.9, lock=0.9))
    d = output_to_dict(line)
    assert d["kind"] == "rule_comparison" and json.loads(json.dumps(d)) == d
    text = comparison_line(line)
    assert "alerting=none" in text and "fixed25=2" in text and "log only" in text
    moment = ComparisonDetection(25.0, "convulsion", SignalType.CONVULSION, "lock", 9.5, 1.0)
    assert output_to_dict(moment)["rule"] == "lock"


# --------------------------------------------------------------------------- end to end


def incident_times(cfg: VigilConfig, scenario: str) -> list[tuple[str, float]]:
    res = run_pipeline(SyntheticSource(get_scenario(scenario), fps=cfg.source.target_fps), cfg)
    assert res.shadow_detections == []  # the comparison never shows up as a shadow detection
    return [(e.event_type.value, e.at) for e in res.events]


@pytest.mark.slow
@pytest.mark.parametrize("scenario", ["convulsion", "long_scratch", "walk"])
def test_comparison_never_changes_incidents(scenario: str) -> None:
    on = VigilConfig()
    off = on.with_overrides(
        detectors=replace(on.detectors, convulsion=replace(on.detectors.convulsion, compare=False))
    )
    assert incident_times(on, scenario) == incident_times(off, scenario)


@pytest.mark.slow
def test_pipeline_reports_one_comparison_for_a_synthetic_convulsion() -> None:
    cfg = VigilConfig()
    res = run_pipeline(SyntheticSource(get_scenario("convulsion"), fps=15), cfg)
    lines = [o for o in res.outputs if isinstance(o, RuleComparison)]
    assert len(lines) == 1 and set(lines[0].verdicts) == {"alerting", "lock", "both", "fixed25"}
    [opened] = [e for e in res.events if e.event_type is IncidentEventType.OPENED]
    # The private copy of the alerting rule confirms when the real one does.
    assert lines[0].started_at + (lines[0].verdicts["alerting"] or 0.0) == pytest.approx(
        opened.at, abs=1e-3
    )
    assert any(w.features.lock > 0 for w in res.windows)  # the cue is computed live


def service_cfg(tmp_path: Path, **service: object) -> VigilConfig:
    return config_from_dict(
        {
            "service": {"data_dir": str(tmp_path / "edge"), "device_id": "test-pi", **service},
            "recording": {"pre_event_seconds": 5.0, "post_event_seconds": 10.0},
        }
    )


@pytest.mark.slow
def test_service_logs_the_comparison_and_exports_nothing_new(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    svc = EdgeService(
        service_cfg(tmp_path), lambda: SyntheticSource(get_scenario("long_scratch"), fps=15)
    )
    svc.run(housekeeping_thread=False)
    lines = [r.getMessage() for r in caplog.records if "rule comparison" in r.getMessage()]
    assert len(lines) == 1 and "alerting=none" in lines[0]
    store = LocalStore(svc.paths.db)
    try:
        kinds = {m.kind for m in store.pending(1000)}
        assert kinds == {"heartbeat"}  # no incident, and the comparison is never queued
        assert store.list_clips() == []  # and no clip: record_comparison is off
    finally:
        store.close()
    assert not svc.paths.window_log_dir.exists()  # the window log is off by default


@pytest.mark.slow
def test_service_writes_the_window_log_when_enabled(tmp_path: Path) -> None:
    svc = EdgeService(
        service_cfg(tmp_path, window_log=True),
        lambda: SyntheticSource(get_scenario("convulsion"), fps=15),
    )
    svc.run(housekeeping_thread=False)
    [path] = sorted(svc.paths.window_log_dir.glob("windows-*.jsonl"))
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["kind"] == "session" and rows[0]["rules"] == svc.cfg.rule_version
    data = rows[1:]
    assert data and all({"utc", "lock", "slow_share", "periodicity"} <= set(r) for r in data)
    assert any(r["detectors"]["convulsion"]["active"] for r in data)
    assert all(isinstance(r["lock"], float) for r in data)


# --------------------------------------------------------------------------- window log


def record(t: float, activity: float) -> WindowRecord:
    w: WindowFeatures = replace(CONVULSING_WINDOW, t_start=t - 5.0, t_end=t, activity=activity)
    det = ConvulsionDetector(ConvulsionConfig())
    return WindowRecord(w, (det.evaluate(w),), MonitorState.MONITORING)


def test_window_log_skips_quiet_windows_and_stays_bounded(tmp_path: Path) -> None:
    log = WindowLog(tmp_path / "wl", max_bytes=20_000, min_activity=0.001, rule_version="r")
    day1 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    log.write(record(5.0, 0.0), day1)
    assert log.written == 0
    for i in range(40):
        log.write(record(5.0 + i * 0.5, 0.02), day1)
    assert log.written == 40
    # Later days: the oldest files go once the folder is over its limit.
    for d in range(2, 6):
        for i in range(40):
            log.write(record(5.0 + i * 0.5, 0.02), datetime(2026, 12, d, 12, 0, tzinfo=UTC))
    log.close()
    files = sorted(p.name for p in (tmp_path / "wl").glob("*.jsonl"))
    assert files[-1] == "windows-2026-12-05.jsonl" and "windows-2026-12-01.jsonl" not in files
    assert sum(p.stat().st_size for p in (tmp_path / "wl").glob("*.jsonl")) < 2 * 20_000
    first = (tmp_path / "wl" / files[-1]).read_text().splitlines()[0]
    assert json.loads(first)["kind"] == "session"


def test_window_log_pauses_when_one_day_alone_is_over_the_limit(tmp_path: Path) -> None:
    log = WindowLog(tmp_path / "wl", max_bytes=4_000, min_activity=0.0, rule_version="r")
    day = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    for i in range(3000):
        log.write(record(5.0 + i * 0.5, 0.02), day)
    assert log.written < 3000  # stopped at a size check
    log.close()


def test_comparison_clip_only_when_asked(tmp_path: Path) -> None:
    from test_recording import Rig

    moment = ComparisonDetection(10, "convulsion", SignalType.CONVULSION, "lock", 6, 0.9)
    rig = Rig(tmp_path / "a", pre_event_seconds=5.0)
    rig.advance_to(10)
    rig.mgr.handle(moment, 10)
    rig.advance_to(41)
    assert rig.clips() == [] and not RecordingConfig().record_comparison

    rig = Rig(tmp_path / "b", pre_event_seconds=5.0, record_comparison=True)
    rig.advance_to(10)
    rig.mgr.handle(moment, 10)
    rig.advance_to(41)
    [rec] = rig.clips()
    assert rec.kind == "shadow"


# --------------------------------------------------------------------------- fault isolation


def uneven_window(i: int) -> WindowFeatures:
    t = 5.0 + 0.5 * i
    return replace(CONVULSING_WINDOW, t_start=t - 5.0, t_end=t, periodicity=0.4)


def incident_events(pipeline: Pipeline, i: int) -> list[IncidentEvent]:
    outputs = pipeline._handle_window(uneven_window(i))
    return [o for o in outputs if isinstance(o, IncidentEvent)]


def test_a_fault_in_the_comparison_never_costs_an_alert(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    healthy = Pipeline(VigilConfig(), (320, 180), FS)
    opening = next(i for i in range(80) if incident_events(healthy, i))

    def broken(_self: RuleComparator, _window: WindowFeatures) -> list[Output]:
        raise RuntimeError("comparison bug")

    # The comparison fails on the very window that opens the incident.
    pipeline = Pipeline(VigilConfig(), (320, 180), FS)
    assert not any(incident_events(pipeline, i) for i in range(opening))
    monkeypatch.setattr(RuleComparator, "update", broken)
    [event] = incident_events(pipeline, opening)
    assert event.event_type is IncidentEventType.OPENED
    assert pipeline.comparator is None  # off, and later windows still work
    incident_events(pipeline, opening + 1)
    assert sum("rule comparison failed" in r.getMessage() for r in caplog.records) == 1


def test_a_fault_when_closing_the_comparison_still_closes_incidents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = Pipeline(VigilConfig(), (320, 180), FS)
    assert any(incident_events(pipeline, i) for i in range(60))

    def broken(_self: RuleComparator, _t: float) -> list[Output]:
        raise RuntimeError("comparison bug")

    monkeypatch.setattr(RuleComparator, "finish", broken)
    assert any(isinstance(o, IncidentEvent) for o in pipeline.finish_outputs(35.0))


def test_a_fault_in_the_new_cues_leaves_the_window_unchanged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def run() -> list[WindowFeatures]:
        analyzer = WindowAnalyzer(WindowConfig())
        out = []
        for i in range(120):
            f = replace(
                frame_features(i / FS, motion_fraction=0.05 + 0.01 * (i % 3)),
                grey_cells=np.full((ROWS, COLS), float(i % 5), dtype=np.float32),
            )
            w = analyzer.push(f)
            if w is not None:
                out.append(replace(w, lock=0.0, lock_hz=0.0, slow_share=0.0))
        return out

    expected = run()

    def broken(*_args: object) -> tuple[float, float]:
        raise RuntimeError("cue bug")

    monkeypatch.setattr(LocalLock, "__call__", broken)
    assert run() == expected and expected
    assert sum("local steadiness cue failed" in r.getMessage() for r in caplog.records) == 1
