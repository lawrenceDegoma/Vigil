"""Silent comparison of confirmation rules (never alerts, never exported).

The alerting rule is whatever ``[detectors.convulsion]`` says. Beside it, the other
confirmation rules are run on the same window features, each in its own private state
machine in shadow mode, so nothing here can open, change or delay an incident:

* ``alerting``  a copy of the alerting rule, to know the candidate's extent and when
                the rule confirms it;
* ``lock``      short onset unless the window's steadiest spot is locked or the motion
                is mostly slow, plus the recent-evidence rule (research 2026-12);
* ``both``      as ``lock``, but a window must also be uneven for ADR-025 (ADR-028);
* ``periodicity`` the ADR-025 selector, when the alerting rule uses another one;
* ``fixed25``   25 s for all motion with a 1.8 Hz slow-rhythm limit (ADR-023).

For every candidate of the alerting rule that lasted ``compare_report_seconds`` one
``RuleComparison`` says when each rule would have alerted, with the candidate's median
features. A ``ComparisonDetection`` marks the moment another rule would have alerted
(used only for the optional ``recording.record_comparison`` clips).

"Would have alerted" is per candidate. While a real incident is open the alerting
state machine forms no new candidate, so a comparison line during an open incident
describes motion that the real machine counts as part of that incident.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from vigil_edge.config import SELECTORS, ConvulsionConfig, VigilConfig
from vigil_edge.detectors.convulsion import ConvulsionDetector
from vigil_edge.incidents import CandidateView, IncidentStateMachine
from vigil_edge.models import (
    ComparisonDetection,
    DetectorMode,
    RuleComparison,
    ShadowDetection,
    WindowFeatures,
)
from vigil_edge.profiles import Profile

ALERTING = "alerting"
_STAT_KEYS = ("periodicity", "dominant_hz", "lock", "lock_hz", "slow_share", "activity", "travel")


def comparison_rules(cfg: ConvulsionConfig) -> dict[str, ConvulsionConfig]:
    """Rule name -> detector settings, all in shadow mode. The alerting rule comes first."""
    shadow = replace(cfg, mode=DetectorMode.SHADOW)
    return {
        ALERTING: shadow,
        **{s: replace(shadow, selector=s) for s in SELECTORS if s != cfg.selector},
        "fixed25": replace(
            shadow,
            selector="periodicity",
            onset_seconds=25.0,
            steady_onset_seconds=25.0,
            slow_rhythm_hz=1.8,
        ),
    }


@dataclass(slots=True)
class _Rule:
    name: str
    detector: ConvulsionDetector
    fsm: IncidentStateMachine


@dataclass(slots=True)
class _Episode:
    view: CandidateView
    verdicts: dict[str, float | None]
    rows: list[tuple[float, ...]] = field(default_factory=list)
    uneven: int = 0
    unlocked: int = 0


class RuleComparator:
    def __init__(self, config: VigilConfig, profile: Profile) -> None:
        conv = config.detectors.convulsion
        self.report_seconds = conv.compare_report_seconds
        self._steady_rhythm = conv.steady_rhythm
        self._lock_cfg = replace(conv, selector="lock")
        self._rules = []
        for name, cfg in comparison_rules(conv).items():
            det = ConvulsionDetector(cfg, config.window.step_seconds)
            fsm = IncidentStateMachine(
                [det], profile, config.incident, config.window.seconds, f"compare:{name}"
            )
            self._rules.append(_Rule(name, det, fsm))
        self._lock_det = ConvulsionDetector(self._lock_cfg, config.window.step_seconds)
        self._episode: _Episode | None = None

    @property
    def rule_names(self) -> list[str]:
        return [r.name for r in self._rules]

    def update(self, window: WindowFeatures) -> list[ComparisonDetection | RuleComparison]:
        t = window.t_end
        out: list[ComparisonDetection | RuleComparison] = []
        for rule in self._rules:
            result = rule.detector.evaluate(window)
            confirmed = [
                o for o in rule.fsm.update(t, [result], window) if isinstance(o, ShadowDetection)
            ]
            if rule.name == ALERTING:
                view = rule.fsm.candidate(rule.detector.name)
                ep = self._episode
                if view is None:
                    if ep is not None:
                        out.extend(self._close(t))
                    continue
                if ep is None:
                    ep = self._episode = _Episode(view, dict.fromkeys(self.rule_names))
                ep.view = view
                if result.active:
                    ep.rows.append(tuple(float(getattr(window, k)) for k in _STAT_KEYS))
                    ep.uneven += int(window.periodicity < self._steady_rhythm)
                    ep.unlocked += int(self._lock_det.strong(window, {}))
            ep = self._episode
            if confirmed and ep is not None and ep.verdicts[rule.name] is None:
                ep.verdicts[rule.name] = round(t - ep.view.onset, 3)
                if rule.name != ALERTING:
                    c = confirmed[0]
                    out.append(
                        ComparisonDetection(
                            t, c.detector, c.signal_type, rule.name, c.started_at, c.peak_score
                        )
                    )
        return out

    def finish(self, t: float) -> list[ComparisonDetection | RuleComparison]:
        """Report the candidate in progress at the end of the stream."""
        return self._close(t)

    def _close(self, t: float) -> list[ComparisonDetection | RuleComparison]:
        ep, self._episode = self._episode, None
        if ep is None:
            return []
        v = ep.view
        lasted = v.last_active - v.onset
        if lasted < self.report_seconds or not ep.rows:
            return []
        med = np.median(np.array(ep.rows), axis=0)
        stats = {k: round(float(m), 4) for k, m in zip(_STAT_KEYS, med, strict=True)}
        stats["peak_score"] = round(v.peak, 4)
        stats["uneven_share"] = round(ep.uneven / len(ep.rows), 3)
        stats["unlocked_share"] = round(ep.unlocked / len(ep.rows), 3)
        det = self._rules[0].detector
        return [
            RuleComparison(
                at=t,
                detector=det.name,
                signal_type=det.signal_type,
                started_at=v.onset,
                lasted=round(lasted, 3),
                windows=v.windows,
                active_windows=v.active_windows,
                verdicts=ep.verdicts,
                stats=stats,
            )
        ]
