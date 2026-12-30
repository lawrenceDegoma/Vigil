"""Baselines: the production rules run from cached analysis frames.

The frame function is production's ``MotionFeatureExtractor``; window features come from
production's ``WindowAnalyzer.compute``; the verdict per window from production's
``ConvulsionDetector``; alerts from production's ``IncidentStateMachine``. Only the
plumbing is ours, so a baseline here equals a replay through ``vigil analyze`` (checked
by ``evaluate.py --verify`` against each clip's result.json).

Rule sets:
  adr025  the deployed rules (code defaults)
  adr023  onset 25 s for every candidate, slow-rhythm limit 1.8 Hz
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from vigil_edge.detectors import ConvulsionDetector
from vigil_edge.incidents import IncidentStateMachine
from vigil_edge.models import FrameFeatures, IncidentEvent, IncidentEventType
from vigil_edge.motion import MotionFeatureExtractor
from vigil_edge.profiles import get_profile
from vigil_edge.windowing import WindowAnalyzer

from .proto import (
    Alert,
    Block,
    ClipContext,
    FrameFn,
    FrameOut,
    OnsetFSM,
    Prototype,
    code_hash,
)

# Sources the cached frame features of the baseline depend on.
FRAME_CODE = ("baseline.py", "perturb.py")

RULESETS: dict[str, tuple[str, ...]] = {
    "adr025": (),
    "adr023": (
        "detectors.convulsion.onset_seconds=25",
        "detectors.convulsion.steady_onset_seconds=25",
        "detectors.convulsion.slow_rhythm_hz=1.8",
    ),
}
NAN2 = (np.nan, np.nan)
NAN4 = (np.nan,) * 4
SCALARS = (
    "motion_fraction",
    "slow_motion_fraction",
    "flow_dx",
    "flow_dy",
    "flow_magnitude",
    "global_motion",
    "brightness",
    "brightness_delta",
    "region_area",
    "aspect",
)


def motion_frame_fn(ctx: ClipContext, keep_mask: bool = False) -> FrameFn:
    """Production motion stage as a streaming frame function."""
    w, h = ctx.size
    roi = np.full((h, w), 255, np.uint8)
    ext = MotionFeatureExtractor(ctx.config.motion, roi, ctx.fps)
    index = 0

    def fn(gray: np.ndarray, t: float) -> FrameOut | None:
        nonlocal index
        f = ext.process(gray, t, index)
        index += 1
        if f is None:
            return None
        out: FrameOut = {k: getattr(f, k) for k in SCALARS}
        out["centroid"] = np.array(f.centroid or NAN2)
        out["region"] = np.array(f.region or NAN4)
        out["cells"] = f.cells
        if keep_mask and ext.last_debug is not None:
            out["_mask"] = ext.last_debug.mask
        return out

    return fn


def to_frame_features(t: np.ndarray, f: dict[str, np.ndarray]) -> np.ndarray:
    """Rebuild production FrameFeatures objects from table columns (object array)."""
    out = np.empty(t.size, dtype=object)
    cen, reg = f["centroid"], f["region"]
    for i in range(t.size):
        has_c = not np.isnan(cen[i, 0])
        has_r = not np.isnan(reg[i, 0])
        out[i] = FrameFeatures(
            index=i + 1,
            timestamp=float(t[i]),
            motion_fraction=float(f["motion_fraction"][i]),
            slow_motion_fraction=float(f["slow_motion_fraction"][i]),
            flow_dx=float(f["flow_dx"][i]),
            flow_dy=float(f["flow_dy"][i]),
            flow_magnitude=float(f["flow_magnitude"][i]),
            global_motion=float(f["global_motion"][i]),
            brightness=float(f["brightness"][i]),
            brightness_delta=float(f["brightness_delta"][i]),
            centroid=(float(cen[i, 0]), float(cen[i, 1])) if has_c else None,
            region=tuple(float(v) for v in reg[i]) if has_r else None,  # type: ignore[arg-type]
            region_area=float(f["region_area"][i]),
            cells=f["cells"][i],
            aspect=float(f["aspect"][i]),
        )
    return out


class ProductionDecider:
    """Production incident state machine; a mirror OnsetFSM supplies the near-miss margin."""

    def __init__(self, cfg: Any) -> None:
        self.det = ConvulsionDetector(cfg.detectors.convulsion)
        self.fsm = IncidentStateMachine(
            [self.det],
            get_profile(cfg.subject.profile),
            cfg.incident,
            cfg.window.seconds,
            "research",
        )
        c, i = cfg.detectors.convulsion, cfg.incident
        self.mirror = OnsetFSM(
            c.onset_seconds,
            c.steady_onset_seconds,
            c.uneven_min_share,
            c.min_active_ratio,
            i.gap_tolerance_seconds,
            i.end_quiet_seconds,
            i.merge_gap_seconds,
            cfg.window.seconds,
        )
        self.held = 0
        self.mirror_alerts: list[Alert] = []

    @property
    def closeness(self) -> float:
        return self.mirror.closeness

    def update(self, t: float, window: dict[str, Any]) -> Alert | None:
        wf = window["_wf"]
        res = self.det.evaluate(wf)
        window.update(
            score=res.score,
            active=float(res.active),
            strong=float(res.strong),
            suppressed="|".join(res.suppressed_by),
            **{f"c_{k}": v for k, v in res.components.items()},
        )
        m = self.mirror.update(t, res.active, res.strong, res.coverage, res.score, wf.t_start)
        if m is not None:
            self.mirror_alerts.append(m)
        alert: Alert | None = None
        for out in self.fsm.update(t, [res], wf):
            if isinstance(out, IncidentEvent) and out.event_type is IncidentEventType.OPENED:
                inc = out.incident
                alert = Alert(inc.opened_at, inc.started_at, {"peak": inc.peak_score})
            elif type(out).__name__ == "HeldDetection":
                self.held += 1
        return alert


class Baseline(Prototype):
    """The production rules with optional ``--set`` style overrides."""

    def __init__(self, name: str = "adr025", sets: tuple[str, ...] | None = None) -> None:
        self.name = name
        self.sets = RULESETS[name] if sets is None else tuple(sets)
        self._cfg: dict[str, Any] = {}

    def cfg(self, ctx: ClipContext) -> Any:
        if ctx.kind not in self._cfg:
            from vigil_edge.cli import build_config

            from .data import KIND_CONFIG

            bad = [s for s in self.sets if s.strip().startswith(("preprocess.", "source."))]
            if bad:
                # The cached analysis frames were made with the clip's own preprocess
                # settings; a rule cannot change them after the fact.
                raise ValueError(f"preprocess/source overrides need rebuilt frames: {bad}")
            files, base = KIND_CONFIG[ctx.kind]
            self._cfg[ctx.kind] = build_config(files, [*base, *self.sets])
        return self._cfg[ctx.kind]

    def frame_key(self, ctx: ClipContext) -> str:
        # The motion stage is the same for every rule set: share its cache.
        sig = f"{self.cfg(ctx).motion!r}|{ctx.config.preprocess!r}|{code_hash(FRAME_CODE)}"
        return f"vigil-motion-{hashlib.sha256(sig.encode()).hexdigest()[:10]}"

    def frame_extractor(self, ctx: ClipContext) -> FrameFn:
        return motion_frame_fn(ClipContext(ctx.name, ctx.kind, ctx.size, ctx.fps, self.cfg(ctx)))

    def prepare(self, t: np.ndarray, f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        return {"_ff": to_frame_features(t, f)}

    def window_key(self, ctx: ClipContext) -> str:
        # Window features do not depend on the detector settings either.
        sig = f"{self.cfg(ctx).window!r}|{code_hash(FRAME_CODE)}"
        return f"{self.frame_key(ctx)}-window-{hashlib.sha256(sig.encode()).hexdigest()[:8]}"

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        cfg = self.cfg(ctx)
        ff = block.f["_ff"] if "_ff" in block.f else to_frame_features(block.t, block.f)
        wf = WindowAnalyzer(cfg.window).compute(list(ff))
        return {**wf.as_dict(), "_wf": wf}

    def decider(self, ctx: ClipContext) -> ProductionDecider:
        return ProductionDecider(self.cfg(ctx))
