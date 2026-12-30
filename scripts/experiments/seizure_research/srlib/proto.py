"""Detector prototypes: frame function -> window features -> decision -> alert times.

A prototype is three small pieces, each replaceable on its own:

1. ``frame_extractor(ctx)`` returns a *streaming, causal* callable
   ``fn(gray, t) -> dict | None``. It sees one analysis frame at a time, in order, and
   may keep state (previous frame, running background...). Values are floats or small
   arrays. The runner stacks them into a ``FrameTable`` and caches it on disk per
   (extractor key, clip, perturbation), so decision logic can be iterated quickly.
2. ``window_features(block, ctx)`` turns the frames of one sliding window into a dict.
   Windows are cut exactly as production does (``WindowAnalyzer.push``).
3. ``decider(ctx)`` returns an object with ``update(t, window) -> Alert | None`` and a
   ``closeness`` attribute: 0..1, how near the clip came to an alert (1 = alerted).

``OnsetFSM`` reproduces the candidate logic of the production incident state machine
(two-tier onset, gap tolerance, active ratio, merge window) so prototypes can reuse it.
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np

_CODE_HASH: dict[tuple[str, ...], str] = {}


def code_hash(files: tuple[str, ...] = ()) -> str:
    """Hash of research-library and production sources that features depend on.

    ``files``: names inside ``srlib`` (default: every module). The production motion,
    preprocess and windowing modules are always included.
    """
    if files not in _CODE_HASH:
        import vigil_edge

        here = Path(__file__).parent
        prod = Path(vigil_edge.__file__).parent
        paths = [here / f for f in files] if files else sorted(here.glob("*.py"))
        paths += [prod / "motion.py", prod / "windowing.py", prod / "preprocess.py"]
        h = hashlib.sha256()
        for p in paths:
            h.update(p.read_bytes())
        _CODE_HASH[files] = h.hexdigest()[:10]
    return _CODE_HASH[files]


FrameOut = dict[str, Any]
FrameFn = Callable[[np.ndarray, float], FrameOut | None]


@dataclass(frozen=True)
class ClipContext:
    """What a prototype may know about a clip (never its label)."""

    name: str
    kind: str  # hand | wide | pi | pi-direct
    size: tuple[int, int]  # analysis frame (width, height)
    fps: float
    config: Any  # VigilConfig the clip is analysed with (baseline rules)


@dataclass
class FrameTable:
    """Per-frame features of one clip: ``t`` plus one array per feature (first axis = time)."""

    t: np.ndarray
    f: dict[str, np.ndarray]

    def __len__(self) -> int:
        return int(self.t.size)

    def slice(self, lo: int, hi: int) -> FrameTable:
        return FrameTable(self.t[lo:hi], {k: v[lo:hi] for k, v in self.f.items()})

    def since(self, t0: float) -> FrameTable:
        """Frames from ``t0`` on: the camera first sees the subject at ``t0``."""
        lo = int(np.searchsorted(self.t, t0 - 1e-9, side="left"))
        return self.slice(lo, len(self))

    def save(self, path: Any, stamp: str) -> None:
        np.savez(path, _t=self.t, _stamp=np.array(stamp), **self.f)

    @staticmethod
    def load(path: Any, stamp: str) -> FrameTable | None:
        try:
            with np.load(path) as z:
                if str(z["_stamp"]) != stamp:
                    return None
                return FrameTable(z["_t"], {k: z[k] for k in z.files if not k.startswith("_")})
        except (OSError, KeyError, ValueError):
            return None


@dataclass
class Block:
    """The frames of one analysis window."""

    t: np.ndarray
    f: dict[str, np.ndarray]

    @property
    def fs(self) -> float:
        n = self.t.size
        dur = float(self.t[-1] - self.t[0]) if n > 1 else 0.0
        return (n - 1) / dur if dur > 0 else 0.0


@dataclass(frozen=True)
class Alert:
    t: float  # when the alert would be raised
    onset: float  # estimated start of the movement
    info: dict[str, float] = field(default_factory=dict)


class Decider(Protocol):
    closeness: float

    def update(self, t: float, window: dict[str, Any]) -> Alert | None: ...


class Prototype:
    """Base class. Override the three methods; keep ``name``/``version`` honest."""

    name = "prototype"
    version = "1"
    window_seconds = 5.0
    step_seconds = 0.5

    def frame_key(self, ctx: ClipContext) -> str:
        """Identifies the frame extractor for the disk cache.

        Covers the prototype's module source, its constructor parameters (instance
        attributes), the whole ``srlib`` package, the production motion and window
        code, and the clip's preprocess and motion settings: a change to any of them
        gives a new key, so stale features cannot be scored.
        """
        params = sorted((k, repr(v)) for k, v in vars(self).items() if not k.startswith("_"))
        mod = inspect.getmodule(type(self))
        src = inspect.getsource(mod) if mod is not None else inspect.getsource(type(self))
        cfg = ctx.config
        sig = f"{src}|{self.version}|{params}|{ctx.kind}|{cfg.preprocess!r}|{cfg.motion!r}"
        digest = hashlib.sha256(f"{sig}|{code_hash()}".encode()).hexdigest()[:12]
        return f"{self.name}-{digest}"

    def window_key(self, ctx: ClipContext) -> str | None:
        """Prototypes with the same key share window features (None: never shared)."""
        return None

    def frame_extractor(self, ctx: ClipContext) -> FrameFn:
        raise NotImplementedError

    def prepare(self, t: np.ndarray, f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        """Extra per-frame columns computed once per table (e.g. smoothed signals)."""
        return {}

    def window_features(self, block: Block, ctx: ClipContext) -> dict[str, Any]:
        raise NotImplementedError

    def decider(self, ctx: ClipContext) -> Decider:
        raise NotImplementedError


def extract_frames(fn: FrameFn, frames: Any, ts: np.ndarray) -> FrameTable:
    """Run a streaming frame function over frames (any iterable of 2-D arrays)."""
    rows: list[FrameOut] = []
    times: list[float] = []
    for gray, t in zip(frames, ts, strict=False):
        out = fn(np.ascontiguousarray(gray), float(t))
        if out is not None:
            rows.append(out)
            times.append(float(t))
    if not rows:
        return FrameTable(np.zeros(0), {})
    cols = {k: np.stack([np.asarray(r[k]) for r in rows]) for k in rows[0]}
    return FrameTable(np.array(times), cols)


def iter_windows(t: np.ndarray, seconds: float, step: float) -> list[tuple[int, int]]:
    """Index ranges [lo, hi) of the windows production would emit for timestamps ``t``.

    Mirrors ``WindowAnalyzer.push``: a window holds the frames of the last ``seconds``,
    is emitted once it spans 90 % of that, and then at most every ``step`` seconds.
    """
    out: list[tuple[int, int]] = []
    last_emit: float | None = None
    lo = 0
    for i in range(t.size):
        horizon = t[i] - seconds
        while t[lo] < horizon:
            lo += 1
        if t[i] - t[lo] < seconds * 0.9:
            continue
        if last_emit is not None and t[i] - last_emit < step:
            continue
        last_emit = float(t[i])
        out.append((lo, i + 1))
    return out


@dataclass
class RunResult:
    alerts: list[Alert]
    closeness: float
    windows: list[dict[str, Any]]


def compute_windows(
    proto: Prototype, ctx: ClipContext, table: FrameTable, stop_after: float | None = None
) -> list[dict[str, Any]]:
    """Window features for every window production would emit over ``table``."""
    out = []
    for lo, hi in iter_windows(table.t, proto.window_seconds, proto.step_seconds):
        t_end = float(table.t[hi - 1])
        if stop_after is not None and t_end > stop_after:
            break
        block = Block(table.t[lo:hi], {k: v[lo:hi] for k, v in table.f.items()})
        out.append({"t_start": float(table.t[lo]), **proto.window_features(block, ctx),
                    "t_end": t_end})  # fmt: skip
    return out


def run_decisions(
    proto: Prototype,
    ctx: ClipContext,
    windows: list[dict[str, Any]],
    *,
    stop_after: float | None = None,
) -> RunResult:
    """Decisions over window features. ``stop_after`` ends the run early (seconds).

    Each window dict is copied first, so a decider may annotate it (score, active...)
    without touching windows shared with other prototypes.
    """
    dec = proto.decider(ctx)
    alerts: list[Alert] = []
    kept: list[dict[str, Any]] = []
    for w in windows:
        if stop_after is not None and w["t_end"] > stop_after:
            break
        w = dict(w)
        a = dec.update(float(w["t_end"]), w)
        if a is not None:
            alerts.append(a)
        kept.append(w)
    return RunResult(alerts, float(dec.closeness), kept)


# --------------------------------------------------------------------- onset FSM


@dataclass
class _Cand:
    onset: float
    last_active: float
    windows: int = 0
    active: int = 0
    strong: int = 0
    peak: float = 0.0


class OnsetFSM:
    """Candidate -> alert logic of the production incident state machine (one detector).

    A run of active windows (pauses up to ``gap_tolerance`` allowed) alerts once it has
    lasted ``onset`` seconds with at least ``min_active_ratio`` of its windows active.
    When fewer than ``strong_min_share`` of the active windows are strong it must last
    ``weak_onset`` instead. After an alert the incident stays open until ``end_quiet``
    seconds without activity; a new run starting within ``merge_gap`` of its end resumes
    it instead of alerting again.
    """

    def __init__(
        self,
        onset: float,
        weak_onset: float | None = None,
        strong_min_share: float = 0.0,
        min_active_ratio: float = 0.6,
        gap_tolerance: float = 3.0,
        end_quiet: float = 8.0,
        merge_gap: float = 30.0,
        window_seconds: float = 5.0,
    ) -> None:
        self.onset = onset
        self.weak_onset = onset if weak_onset is None else weak_onset
        self.strong_min_share = strong_min_share
        self.min_active_ratio = min_active_ratio
        self.gap_tolerance = gap_tolerance
        self.end_quiet = end_quiet
        self.merge_gap = merge_gap
        self.window_seconds = window_seconds
        self.closeness = 0.0
        self.short_by = float("inf")  # seconds the nearest candidate fell short
        self.resumed = 0
        self._cand: _Cand | None = None
        self._open_last_active: float | None = None
        self._prev_ended: float | None = None

    def update(
        self,
        t: float,
        active: bool,
        strong: bool = True,
        coverage: float = 1.0,
        score: float = 0.0,
        t_start: float | None = None,
    ) -> Alert | None:
        if self._open_last_active is not None:
            if active:
                self._open_last_active = t
            if t - self._open_last_active >= self.end_quiet:
                self._prev_ended = self._open_last_active
                self._open_last_active = None
            return None
        cand = self._cand
        if active:
            if cand is None:
                onset = t - max(coverage, 0.1) * self.window_seconds
                if t_start is not None:
                    onset = max(onset, t_start)
                cand = self._cand = _Cand(onset, t)
            cand.last_active = t
            cand.active += 1
            cand.strong += int(strong)
            cand.peak = max(cand.peak, score)
        if cand is None:
            return None
        cand.windows += 1
        if not active:
            if t - cand.last_active > self.gap_tolerance:
                self._cand = None
            return None
        lasted = t - cand.onset
        share = cand.strong / cand.active
        needed = self.onset if share >= self.strong_min_share else self.weak_onset
        if cand.active / cand.windows < self.min_active_ratio:
            return None
        if lasted < needed:
            self.closeness = max(self.closeness, lasted / needed)
            self.short_by = min(self.short_by, needed - lasted)
            return None
        self.closeness, self.short_by = 1.0, 0.0
        self._cand = None
        self._open_last_active = t
        if self._prev_ended is not None and cand.onset - self._prev_ended <= self.merge_gap:
            self.resumed += 1
            return None
        return Alert(t, cand.onset, {"strong_share": share, "peak": cand.peak})
