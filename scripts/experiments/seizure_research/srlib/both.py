"""The agreement rule: the short onset needs BOTH steadiness cues to call the motion unsteady.

``lock`` (research K2c-r) calls a window scratch-like when one small spot swings steadily at
a scratching rate, or when the motion is mostly slow. ADR-025 calls it scratch-like when the
whole picture's motion is periodic. Each misses what the other sees: a tail wag is periodic
but below the lock band, a scratch mixed with walking is locked but not periodic. ``Both``
treats a window as scratch-like when either cue does.

Like every selector here it only chooses between the short and the long onset. It never
suppresses a window, so steady motion still alerts at the long onset. By construction it is
stricter than ``lock``: it can alert later than ``lock`` on the same motion, never earlier.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .rules import Rule


@dataclass(frozen=True)
class Both(Rule):
    name: str = "both"
    selector: str = "lock"
    sel_cut: float = 0.70
    lock_key: str = "lock15"
    slow_cut: float = 0.30
    recent: float = 15.0
    recent_share: float = 0.5
    periodic_cut: float = 0.65  # ADR-025's cut, unchanged

    def scratch_like(self, w: dict[str, Any]) -> bool:
        return bool(w["periodicity"] >= self.periodic_cut) or super().scratch_like(w)
