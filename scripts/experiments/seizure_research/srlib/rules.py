"""Decision rules over round-2 window features.

``Rule`` is the production convulsion score and incident logic with the activity source,
floors, onset tiers and the "which onset" selector as parameters. With default
parameters a rule equals the deployed rules (checked in the tests). A selector only
chooses between the short and the long onset; it never suppresses a window.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from vigil_edge.detectors.base import ramp

from .proto import Alert, OnsetFSM
from .v2 import FLOORS


@dataclass(frozen=True)
class Rule:
    """Deployed convulsion logic with its knobs exposed. Defaults = ADR-025."""

    name: str = "adr025"
    thr: int = 14  # difference threshold of the motion stage (selects the feature set)
    channel: str = "fast"  # where persistence and intensity come from
    floor: float = 0.004
    activity_ramp: tuple[float, float] = (0.006, 0.03)
    flow_ramp: tuple[float, float] = (0.02, 0.12)
    onset: float = 15.0
    long_onset: float = 40.0
    selector: str = "periodicity"  # periodicity | lock | agree | lock+agree | none
    sel_cut: float = 0.65  # periodicity/lock cut: at or above = scratch-like
    agree_cut: float = 0.9
    agree_band: tuple[float, float] = (3.0, 5.0)
    agree_key: str = "agree"  # agree | agree_mask | agree_lagm
    slow_cut: float = 0.0  # > 0: mostly-slow motion (share of power below 1 Hz) also waits
    slow_key: str = "low_flow"
    strong_share: float = 0.5
    lock_key: str = "lock"  # lock | lock_<variant> (v3l features)
    lock2_key: str = ""  # e.g. lock2a: a second, separate locked spot at another rate ...
    lock2_cut: float = 0.7  # ... at or above this means "not one scratch"
    ar_key: str = ""  # "": channel/floor above; else a window feature, e.g. ar_fast_ad
    travel_key: str = "travel"  # travel | travel_rel (v3 features)
    recent: float = 0.0  # > 0: enough recent strong windows also opens the short onset
    recent_share: float = 0.5  # ... strong windows needed = recent_share * recent / step
    slow_rhythm_hz: float = 1.0
    light_tolerant: bool = False  # (c) one bright frame does not cancel a window
    count_active: bool = False  # (d) onset counted in active windows, not back-dated
    max_travel: float | None = None  # None: the clip's configuration
    threshold: float = 0.5
    rhythm_floor: float = 0.35
    periodicity_ramp: tuple[float, float] = (0.12, 0.4)
    active_ratio_ramp: tuple[float, float] = (0.5, 0.9)
    min_active_ratio: float = 0.6

    def scratch_like(self, w: dict[str, Any]) -> bool:
        """True when the window should count towards the LONG onset."""
        if self.slow_cut > 0 and w[self.slow_key] >= self.slow_cut:
            return True
        if self.selector == "none":
            return False
        if self.selector == "periodicity":
            return bool(w["periodicity"] >= self.sel_cut)
        locked = w[self.lock_key] >= self.sel_cut
        if self.lock2_key and w[self.lock2_key] >= self.lock2_cut:
            locked = False
        hz = w[f"{self.agree_key}_hz"]
        unison = (w[self.agree_key] >= self.agree_cut
                  and self.agree_band[0] <= hz <= self.agree_band[1])  # fmt: skip
        if self.selector == "lock":
            return bool(locked)
        if self.selector == "agree":
            return bool(unison)
        if self.selector == "lock+agree":
            return bool(locked or unison)
        raise ValueError(self.selector)

    def score(self, w: dict[str, Any], cfg: Any) -> tuple[float, list[str], float]:
        """(score, suppressions, coverage) for one window, as the production detector."""
        c = cfg.detectors.convulsion
        fi = FLOORS.index(self.floor)
        ar = w[self.ar_key] if self.ar_key else w[f"ar_{self.channel}_{fi}"]
        act = w[f"act_{self.channel}"]
        sup = []
        if w["camera_motion"] > c.max_camera_motion:
            sup.append("camera_motion")
        light = w["light_2nd"] if self.light_tolerant else w["lighting_change"]
        if light > c.max_lighting_change:
            sup.append("lighting_change")
        if w[self.travel_key] > (c.max_travel if self.max_travel is None else self.max_travel):
            sup.append("locomotion")
        if w["region_area"] > c.max_region_area:
            sup.append("scene_wide_motion")
        if (self.slow_rhythm_hz > 0 and w["periodicity"] >= c.slow_rhythm_min_periodicity
                and 0 < w["dominant_hz"] < self.slow_rhythm_hz):  # fmt: skip
            sup.append("slow_rhythm")
        persistence = ramp(ar, *self.active_ratio_ramp)
        intensity = max(ramp(act, *self.activity_ramp), ramp(w["flow_magnitude"], *self.flow_ramp))
        rhythm = ramp(w["periodicity"], *self.periodicity_ramp)
        score = persistence * intensity * (self.rhythm_floor + (1 - self.rhythm_floor) * rhythm)
        return round(score, 4), sup, round(ar, 4)


class RecentFSM(OnsetFSM):
    """OnsetFSM plus a second way to the short onset: recent evidence.

    The base machine asks whether at least ``strong_min_share`` of ALL the candidate's
    active windows are strong, so a scratch that runs into a seizure waits until the
    seizure outweighs the scratch (or for the long onset). Here the short onset also
    opens when at least ``need`` strong active windows ended within the last ``recent``
    seconds, whatever came before. It can only make an alert earlier, never later.
    """

    def __init__(self, *args: Any, recent: float, need: int, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.recent, self.need = recent, need
        self._strong_t: list[float] = []

    def update(self, t: float, active: bool, strong: bool = True, coverage: float = 1.0,
               score: float = 0.0, t_start: float | None = None) -> Alert | None:  # fmt: skip
        if self._cand is None and self._open_last_active is None:
            self._strong_t = []
        if active and strong:
            self._strong_t.append(t)
        self._strong_t = [x for x in self._strong_t if x > t - self.recent]
        cand = self._cand
        boosted = 0
        if (active and cand is not None and self._open_last_active is None
                and len(self._strong_t) >= self.need):  # fmt: skip
            # Make the base machine see a strong-majority candidate for this update.
            boosted = max(0, cand.active + 1 - cand.strong - int(strong))
            cand.strong += boosted
        out = super().update(t, active, strong, coverage, score, t_start)
        if boosted and self._cand is cand:
            cand.strong -= boosted
        return out


class RuleDecider:
    def __init__(self, rule: Rule, cfg: Any) -> None:
        self.rule, self.cfg = rule, cfg
        i = cfg.incident
        args = (rule.onset, rule.long_onset, rule.strong_share, rule.min_active_ratio,
                i.gap_tolerance_seconds, i.end_quiet_seconds, i.merge_gap_seconds,
                cfg.window.seconds)  # fmt: skip
        self.fsm: OnsetFSM
        if rule.recent > 0:
            need = round(rule.recent_share * rule.recent / cfg.window.step_seconds)
            self.fsm = RecentFSM(*args, recent=rule.recent, need=need)
        else:
            self.fsm = OnsetFSM(*args)
        self.count = 0.0

    @property
    def closeness(self) -> float:
        return self.fsm.closeness

    def update(self, t: float, w: dict[str, Any]) -> Alert | None:
        r = self.rule
        score, sup, cov = r.score(w, self.cfg)
        active = not sup and score >= r.threshold
        strong = not r.scratch_like(w)
        w.update(score=score, active=float(active), strong=float(strong), suppressed="|".join(sup))
        if r.count_active:
            # Onset measured as active window steps since the candidate began: coverage
            # 0.1 makes the back-dating half a second instead of up to five.
            return self.fsm.update(t, active, strong, 0.1, score, None)
        return self.fsm.update(t, active, strong, cov, score, w["t_start"])


def decide(
    rule: Rule, cfg: Any, windows: list[dict[str, Any]], stop_after: float | None = None
) -> tuple[list[Alert], float, list[dict[str, Any]]]:
    dec = RuleDecider(rule, cfg)
    alerts, kept = [], []
    for w in windows:
        if stop_after is not None and w["t_end"] > stop_after:
            break
        w = dict(w)
        a = dec.update(float(w["t_end"]), w)
        if a is not None:
            alerts.append(a)
        kept.append(w)
    return alerts, float(dec.closeness), kept
