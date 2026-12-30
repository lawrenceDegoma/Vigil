"""Typed, strictly validated configuration (docs/DECISIONS.md ADR-004).

All thresholds are *experimental engineering defaults*, not medically validated
values. They exist to be tuned against labeled footage.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
import types
from dataclasses import asdict, dataclass, field, fields, is_dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar, Union, get_args, get_origin, get_type_hints

from vigil_edge.models import DetectorMode

RULES_VERSION = "motion-rules-0.1.0"


class ConfigError(ValueError):
    pass


Range = tuple[float, float]


def _check_range(name: str, value: Range, lo: float = 0.0, hi: float | None = None) -> None:
    a, b = value
    if not (a < b):
        raise ConfigError(f"{name}: lower bound {a} must be < upper bound {b}")
    if a < lo or (hi is not None and b > hi):
        raise ConfigError(f"{name}: {value} outside allowed [{lo}, {hi}]")


@dataclass(frozen=True)
class SubjectConfig:
    name: str = "Subject"
    profile: str = "dog"


@dataclass(frozen=True)
class SourceConfig:
    target_fps: float = 15.0  # analysis rate; sources are subsampled to this

    def __post_init__(self) -> None:
        if not (1.0 <= self.target_fps <= 60.0):
            raise ConfigError("source.target_fps must be within [1, 60]")


@dataclass(frozen=True)
class PreprocessConfig:
    width: int = 320  # analysis width in pixels; height keeps aspect ratio
    blur_kernel: int = 5  # odd Gaussian kernel; 0/1 disables
    # Region of interest polygon in normalized coordinates [[x, y], ...]; empty = full frame.
    roi: tuple[tuple[float, float], ...] = ()
    # Analysis crop [x, y, w, h] (normalized, full frame) applied *before* resizing, to put
    # more pixels on the area where the subject rests. Empty = full frame. ROI points stay
    # in full-frame coordinates.
    crop: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if self.crop:
            if len(self.crop) != 4:
                raise ConfigError("preprocess.crop must be [x, y, w, h]")
            x, y, w, h = self.crop
            if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
                raise ConfigError("preprocess.crop must lie within the frame (normalized)")
        if not (64 <= self.width <= 1920):
            raise ConfigError("preprocess.width must be within [64, 1920]")
        if self.blur_kernel > 1 and self.blur_kernel % 2 == 0:
            raise ConfigError("preprocess.blur_kernel must be odd")
        if self.roi and len(self.roi) < 3:
            raise ConfigError("preprocess.roi needs at least 3 points")
        for x, y in self.roi:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ConfigError("preprocess.roi points must be normalized to [0, 1]")


@dataclass(frozen=True)
class MotionConfig:
    diff_threshold: int = 14  # grey-level change counted as motion (0..255)
    stabilize: bool = False  # compensate camera motion (handheld footage); off for fixed mounts
    flow: bool = True  # dense optical flow for direction/oscillation features
    flow_width: int = 160  # optical flow runs at this width to bound CPU cost
    min_region_area: float = 0.0004  # ignore moving blobs smaller than this fraction of frame
    # Second, lagged difference for slow movements (e.g. heaving) that move too
    # little between consecutive frames to register. 0 disables.
    slow_lag_seconds: float = 0.25
    # Coarse grid (columns, rows) of per-cell motion, used to measure how far apart
    # the rhythmically moving parts are (one leg vs several limbs). DETECTION §5.6.
    grid: tuple[int, int] = (32, 16)
    # Cells across the frame width for the grey-level cell signal behind the local
    # steadiness cue (window ``lock``); 48 gives 8 px cells at width 384. 0 disables.
    # Not computed with ``stabilize`` (cells are not registered across a moving camera).
    lock_columns: int = 48

    def __post_init__(self) -> None:
        if self.lock_columns != 0 and not (16 <= self.lock_columns <= 96):
            raise ConfigError("motion.lock_columns must be 0 or within [16, 96]")
        if not (4 <= self.grid[0] <= 64 and 2 <= self.grid[1] <= 64):
            raise ConfigError("motion.grid must be [4..64 columns, 2..64 rows]")
        if not (0.0 <= self.slow_lag_seconds <= 2.0):
            raise ConfigError("motion.slow_lag_seconds must be within [0, 2]")
        if not (1 <= self.diff_threshold <= 255):
            raise ConfigError("motion.diff_threshold must be within [1, 255]")
        if not (32 <= self.flow_width <= 640):
            raise ConfigError("motion.flow_width must be within [32, 640]")


@dataclass(frozen=True)
class WindowConfig:
    seconds: float = 5.0  # sliding analysis window length
    step_seconds: float = 0.5  # how often a window is evaluated
    activity_floor: float = 0.004  # motion_fraction above which a frame counts as active
    band_hz: Range = (1.0, 6.0)  # rhythmic band for convulsion-like motion
    low_band_hz: Range = (0.4, 1.2)  # slow rhythmic band for retching-like motion
    # A grid cell is "rhythmic" when it moves (mean moving fraction >= cell_min_activity)
    # with a clear in-band rhythm (concentration >= cell_periodicity) at the window's
    # dominant frequency (within cell_hz_tolerance). DETECTION §5.6.
    cell_min_activity: float = 0.02
    cell_periodicity: float = 0.3
    cell_hz_tolerance: float = 0.75
    # Local steadiness cue ``lock``: rate band of a scratching limb, and the share of the
    # picture's oscillation energy a spot (5 x 5 cells) must hold to count.
    lock_band_hz: Range = (2.8, 5.5)
    lock_energy_share: float = 0.15

    def __post_init__(self) -> None:
        _check_range("window.lock_band_hz", self.lock_band_hz)
        if not (0.0 < self.lock_energy_share < 1.0):
            raise ConfigError("window.lock_energy_share must be within (0, 1)")
        if not (0.0 < self.cell_min_activity < 1.0 and 0.0 < self.cell_periodicity <= 1.0):
            raise ConfigError("window.cell_min_activity / cell_periodicity must be within (0, 1)")
        if not (0.1 <= self.cell_hz_tolerance <= 3.0):
            raise ConfigError("window.cell_hz_tolerance must be within [0.1, 3]")
        if not (1.0 <= self.seconds <= 30.0):
            raise ConfigError("window.seconds must be within [1, 30]")
        if not (0.05 <= self.step_seconds <= self.seconds):
            raise ConfigError("window.step_seconds must be within [0.05, window.seconds]")
        _check_range("window.band_hz", self.band_hz)
        _check_range("window.low_band_hz", self.low_band_hz)


SELECTORS = ("periodicity", "lock", "both")


@dataclass(frozen=True)
class ConvulsionConfig:
    """Sustained, rhythmic, in-place, whole-body motion. Experimental rule set."""

    mode: DetectorMode = DetectorMode.ALERT
    threshold: float = 0.5  # window score needed to count as active
    onset_seconds: float = 15.0  # persistence before an incident opens (uneven motion, ADR-025)
    min_active_ratio: float = 0.6  # fraction of windows active during the onset period
    # Score ramps: (value giving 0, value giving 1)
    active_ratio_ramp: Range = (0.5, 0.9)
    activity_ramp: Range = (0.006, 0.03)
    flow_ramp: Range = (0.02, 0.12)  # residual flow magnitude, frame-widths/s
    periodicity_ramp: Range = (0.12, 0.4)
    rhythm_floor: float = 0.35  # score multiplier when no rhythm is found (irregular jerks)
    # Suppressions (each blocks the window outright)
    max_travel: float = 0.1  # walking/running moves the region across the frame
    max_camera_motion: float = 0.05  # frame-widths/s; a fixed camera should not move
    max_lighting_change: float = 0.06  # per-frame brightness jump
    max_region_area: float = 0.6  # motion over most of the frame = scene-wide change
    # A clearly rhythmic motion slower than this (Hz) is evidence AGAINST a convulsion
    # (e.g. a person exercising). 0 disables. See DETECTION §5.4 and ADR-021.
    slow_rhythm_hz: float = 1.0  # ADR-021, lowered from 1.8 by ADR-025
    slow_rhythm_min_periodicity: float = 0.3  # only when the rhythm is this clear
    # Steady versus uneven motion (DETECTION §5.11, ADR-025): scratching is almost
    # mechanical, the recorded seizures are not. A window is "steady" when its
    # periodicity reaches steady_rhythm. A candidate confirms after onset_seconds if at
    # least uneven_min_share of its active windows are uneven, otherwise only after
    # steady_onset_seconds. Steady motion is delayed, never ignored.
    steady_rhythm: float = 0.65
    uneven_min_share: float = 0.5
    steady_onset_seconds: float = 40.0
    # Which cue decides between the two onsets. "periodicity": steady_rhythm (ADR-025,
    # the only evaluated alerting rule). "lock": a window is scratch-like when its
    # steadiest spot is locked (lock >= lock_steady) or the motion is mostly slow
    # (slow_share >= slow_share_max); with "lock" the short onset also opens when at
    # least recent_min_share of the windows in the last recent_seconds were active and
    # not scratch-like (a scratch that runs into an episode). "both": scratch-like when
    # either cue says so, otherwise as "lock" (ADR-028). Changing this needs an ADR.
    selector: str = "periodicity"
    lock_steady: float = 0.7
    slow_share_max: float = 0.3
    recent_seconds: float = 15.0
    recent_min_share: float = 0.5
    # Silent comparison (never alerts, never exported): the other confirmation rules
    # ("lock", "both", and "fixed25" = 25 s for all motion, 1.8 Hz slow limit, ADR-023) are
    # run on the same windows, and one log line is written for every candidate that
    # lasted compare_report_seconds, saying when each rule would have alerted.
    compare: bool = True
    compare_report_seconds: float = 12.0

    def __post_init__(self) -> None:
        _validate_detector("convulsion", self.threshold, self.onset_seconds, self.min_active_ratio)
        if self.selector not in SELECTORS:
            raise ConfigError(f"detectors.convulsion.selector must be one of {SELECTORS}")
        if not (0.0 < self.lock_steady <= 1.0 and 0.0 < self.slow_share_max <= 1.0):
            raise ConfigError(
                "detectors.convulsion.lock_steady and slow_share_max must be within (0, 1]"
            )
        if not (0.0 <= self.recent_seconds <= 120.0 and 0.0 < self.recent_min_share <= 1.0):
            raise ConfigError(
                "detectors.convulsion.recent_seconds must be within [0, 120] and "
                "recent_min_share within (0, 1]"
            )
        if not (1.0 <= self.compare_report_seconds <= 600.0):
            raise ConfigError("detectors.convulsion.compare_report_seconds must be in [1, 600]")
        for name in ("active_ratio_ramp", "activity_ramp", "flow_ramp", "periodicity_ramp"):
            _check_range(f"detectors.convulsion.{name}", getattr(self, name))
        if not (0.0 <= self.rhythm_floor <= 1.0):
            raise ConfigError("detectors.convulsion.rhythm_floor must be within [0, 1]")
        if not (0.0 < self.steady_rhythm <= 1.0 and 0.0 <= self.uneven_min_share <= 1.0):
            raise ConfigError(
                "detectors.convulsion.steady_rhythm must be in (0, 1] and "
                "uneven_min_share within [0, 1]"
            )
        if not (self.onset_seconds <= self.steady_onset_seconds <= 600.0):
            raise ConfigError(
                "detectors.convulsion.steady_onset_seconds must be within [onset_seconds, 600]"
            )
        if not (0.0 <= self.slow_rhythm_hz <= 3.0):
            raise ConfigError("detectors.convulsion.slow_rhythm_hz must be within [0, 3]")
        if not (0.0 < self.slow_rhythm_min_periodicity <= 1.0):
            raise ConfigError("detectors.convulsion.slow_rhythm_min_periodicity must be in (0, 1]")


@dataclass(frozen=True)
class VomitingConfig:
    """EXPERIMENTAL: slow rhythmic heaving while stationary. Expected to be noisy."""

    mode: DetectorMode = DetectorMode.SHADOW
    threshold: float = 0.35
    onset_seconds: float = 4.0
    min_active_ratio: float = 0.6
    # Ramps apply to the lagged ("slow") motion channel. Heaving has still
    # phases between contractions, so the active ratio is naturally ~0.5.
    active_ratio_ramp: Range = (0.2, 0.5)
    activity_ramp: Range = (0.001, 0.004)
    low_periodicity_ramp: Range = (0.15, 0.4)
    max_activity: float = 0.08  # vigorous motion is something else (play, convulsion)
    max_flow: float = 0.08  # frame-widths/s; heaving is slow, shaking/walking is fast
    max_travel: float = 0.06
    max_camera_motion: float = 0.05
    max_lighting_change: float = 0.06

    def __post_init__(self) -> None:
        _validate_detector("vomiting", self.threshold, self.onset_seconds, self.min_active_ratio)
        for name in ("active_ratio_ramp", "activity_ramp", "low_periodicity_ramp"):
            _check_range(f"detectors.vomiting.{name}", getattr(self, name))


def _validate_detector(name: str, threshold: float, onset: float, ratio: float) -> None:
    if not (0.0 < threshold <= 1.0):
        raise ConfigError(f"detectors.{name}.threshold must be within (0, 1]")
    if not (0.0 <= onset <= 600.0):
        raise ConfigError(f"detectors.{name}.onset_seconds must be within [0, 600]")
    if not (0.0 < ratio <= 1.0):
        raise ConfigError(f"detectors.{name}.min_active_ratio must be within (0, 1]")


@dataclass(frozen=True)
class DetectorsConfig:
    convulsion: ConvulsionConfig = field(default_factory=ConvulsionConfig)
    vomiting: VomitingConfig = field(default_factory=VomitingConfig)


@dataclass(frozen=True)
class IncidentConfig:
    gap_tolerance_seconds: float = 3.0  # brief pauses that don't break a candidate
    end_quiet_seconds: float = 8.0  # inactivity before an episode is considered ended
    merge_gap_seconds: float = 30.0  # resumption within this continues the same incident
    recovery_observation_seconds: float = 120.0
    early_warning_window_seconds: float = 600.0

    def __post_init__(self) -> None:
        for f in fields(self):
            if getattr(self, f.name) < 0:
                raise ConfigError(f"incident.{f.name} must be >= 0")


@dataclass(frozen=True)
class RecordingConfig:
    """Event-only clip recording and retention (DESIGN §5.3)."""

    enabled: bool = True
    pre_event_seconds: float = 30.0
    post_event_seconds: float = 120.0
    max_clip_seconds: float = 600.0  # longer episodes continue in a new clip
    record_shadow: bool = True  # short clips for shadow detections (to review them)
    # Short clips when only a comparison rule would have alerted (convulsion.compare).
    record_comparison: bool = False
    retention_days: int = 30
    disk_quota_gb: float = 8.0  # clips beyond this are deleted oldest-unpreserved-first
    min_free_gb: float = 2.0  # keep at least this much free on the data volume
    # Software recorder (non-Picamera2 sources): stored width and JPEG quality.
    software_width: int = 640
    software_jpeg_quality: int = 80

    def __post_init__(self) -> None:
        if not (0 <= self.pre_event_seconds <= 120):
            raise ConfigError("recording.pre_event_seconds must be within [0, 120]")
        if not (0 <= self.post_event_seconds <= 900):
            raise ConfigError("recording.post_event_seconds must be within [0, 900]")
        if not (30 <= self.max_clip_seconds <= 3600):
            raise ConfigError("recording.max_clip_seconds must be within [30, 3600]")
        if not (1 <= self.retention_days <= 3650):
            raise ConfigError("recording.retention_days must be within [1, 3650]")
        if self.disk_quota_gb <= 0 or self.min_free_gb < 0:
            raise ConfigError("recording.disk_quota_gb must be > 0 and min_free_gb >= 0")
        if not (10 <= self.software_jpeg_quality <= 100):
            raise ConfigError("recording.software_jpeg_quality must be within [10, 100]")


Size = tuple[int, int]


@dataclass(frozen=True)
class CameraConfig:
    """Live camera settings (Phase 2).

    ``picamera2`` records ``main_size`` with the hardware H.264 encoder into a
    circular buffer while analysis reads the small ``analysis_size`` (lores)
    stream, so the CPU never touches full-resolution pixels.
    """

    backend: str = "picamera2"  # picamera2 | opencv (USB webcam / dev)
    device: int = 0  # opencv device index
    fps: float = 15.0
    main_size: Size = (1280, 720)
    analysis_size: Size = (320, 180)
    bitrate: int = 2_000_000
    hflip: bool = False
    vflip: bool = False
    # Continuous autofocus can "hunt" and look like scene-wide motion; for a
    # fixed mount prefer a single focus at startup or a manual lens position.
    autofocus: str = "once"  # once | continuous | manual
    lens_position: float = 1.0  # dioptres for manual focus (1.0 ≈ 1 m)

    def __post_init__(self) -> None:
        if self.backend not in ("picamera2", "opencv"):
            raise ConfigError("camera.backend must be 'picamera2' or 'opencv'")
        if self.autofocus not in ("once", "continuous", "manual"):
            raise ConfigError("camera.autofocus must be once | continuous | manual")
        if not (1 <= self.fps <= 60):
            raise ConfigError("camera.fps must be within [1, 60]")
        for name in ("main_size", "analysis_size"):
            w, h = getattr(self, name)
            if w <= 0 or h <= 0 or w % 2 or h % 2:
                raise ConfigError(f"camera.{name} must be positive even dimensions")
        if self.analysis_size[0] > self.main_size[0]:
            raise ConfigError("camera.analysis_size must not be wider than camera.main_size")


@dataclass(frozen=True)
class ServiceConfig:
    """Long-running edge service settings (Phase 2). Secrets come from env vars."""

    device_id: str = "dev-device"  # overridden by VIGIL_DEVICE_ID
    data_dir: str = "./data/edge"  # overridden by VIGIL_DATA_DIR
    heartbeat_seconds: float = 60.0
    housekeeping_seconds: float = 300.0  # retention + disk checks
    camera_stall_seconds: float = 5.0  # no frame for this long → camera unhealthy
    reconnect_min_seconds: float = 1.0
    reconnect_max_seconds: float = 60.0
    outbox_max_rows: int = 20000
    # Local numeric log of window features (no pictures; never uploaded), to review an
    # event that raised no alert. One JSON line per window whose mean moving fraction
    # reaches window_log_min_activity; oldest days are deleted beyond window_log_max_mb.
    window_log: bool = False
    window_log_max_mb: int = 200
    window_log_min_activity: float = 0.0005

    def __post_init__(self) -> None:
        if not (1 <= self.window_log_max_mb <= 10000):
            raise ConfigError("service.window_log_max_mb must be within [1, 10000]")
        if not (0.0 <= self.window_log_min_activity < 1.0):
            raise ConfigError("service.window_log_min_activity must be within [0, 1)")
        if not self.device_id or len(self.device_id) > 64:
            raise ConfigError("service.device_id must be 1-64 characters")
        if self.heartbeat_seconds < 5 or self.housekeeping_seconds < 10:
            raise ConfigError("service.heartbeat_seconds >= 5 and housekeeping_seconds >= 10")
        if not (0 < self.reconnect_min_seconds <= self.reconnect_max_seconds):
            raise ConfigError("service reconnect bounds must satisfy 0 < min <= max")


@dataclass(frozen=True)
class CloudConfig:
    """Phase 3 cloud sync: deliver the outbox to the backend's device-ingest function.

    The device token comes from the VIGIL_DEVICE_TOKEN environment variable
    (/etc/vigil/vigil.env), never from this file. Detection never depends on it.
    """

    enabled: bool = False
    endpoint: str = ""  # Edge Functions base URL, e.g. https://<project>.supabase.co/functions/v1
    batch_size: int = 50  # outbox rows per request (the server accepts up to 100)
    interval_seconds: float = 5.0  # poll interval; incident events wake the sender at once
    timeout_seconds: float = 10.0
    max_backoff_seconds: float = 300.0
    max_rejections: int = 5  # a message the server rejects this often is parked, not retried
    upload_clips: bool = True  # clips of ALERTED incidents only (ADR-010); False = local only
    max_upload_mb: float = 45.0  # larger clips are split into playable parts (Free plan: 50 MB)

    def __post_init__(self) -> None:
        if self.enabled:
            local = self.endpoint.startswith(("http://127.0.0.1", "http://localhost"))
            if not (self.endpoint.startswith("https://") or local):
                raise ConfigError("cloud.endpoint must be https:// (http only for localhost)")
        if not (1 <= self.batch_size <= 100):
            raise ConfigError("cloud.batch_size must be within [1, 100]")
        if self.interval_seconds < 1 or not (1 <= self.timeout_seconds <= 60):
            raise ConfigError("cloud.interval_seconds >= 1 and timeout_seconds within [1, 60]")
        if self.max_backoff_seconds < self.interval_seconds:
            raise ConfigError("cloud.max_backoff_seconds must be >= interval_seconds")
        if self.max_rejections < 1:
            raise ConfigError("cloud.max_rejections must be >= 1")
        if not (1 <= self.max_upload_mb <= 50):
            raise ConfigError("cloud.max_upload_mb must be within [1, 50]")


_COMPARE_ONLY = ("compare", "compare_report_seconds")
_LOCK_ONLY = {
    "convulsion": (
        "selector",
        "lock_steady",
        "slow_share_max",
        "recent_seconds",
        "recent_min_share",
    ),
    "motion": ("lock_columns",),
    "window": ("lock_band_hz", "lock_energy_share"),
}


@dataclass(frozen=True)
class VigilConfig:
    subject: SubjectConfig = field(default_factory=SubjectConfig)
    source: SourceConfig = field(default_factory=SourceConfig)
    preprocess: PreprocessConfig = field(default_factory=PreprocessConfig)
    motion: MotionConfig = field(default_factory=MotionConfig)
    window: WindowConfig = field(default_factory=WindowConfig)
    detectors: DetectorsConfig = field(default_factory=DetectorsConfig)
    incident: IncidentConfig = field(default_factory=IncidentConfig)
    recording: RecordingConfig = field(default_factory=RecordingConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    service: ServiceConfig = field(default_factory=ServiceConfig)
    cloud: CloudConfig = field(default_factory=CloudConfig)

    def __post_init__(self) -> None:
        nyquist = self.source.target_fps / 2.0
        if self.window.band_hz[1] >= nyquist:
            raise ConfigError(
                f"window.band_hz upper bound {self.window.band_hz[1]} Hz must be below the "
                f"Nyquist limit {nyquist} Hz for source.target_fps={self.source.target_fps}"
            )
        if self.window.seconds * self.window.low_band_hz[0] < 1.5:
            raise ConfigError(
                "window.seconds is too short to resolve window.low_band_hz (need ≥1.5 cycles)"
            )

    @property
    def rule_version(self) -> str:
        """Rule-set version plus a hash of every detection-relevant setting."""
        ignored = ("subject", "recording", "camera", "service", "cloud")
        relevant = {k: v for k, v in config_to_dict(self).items() if k not in ignored}
        # Settings that cannot change an alert stay out of the hash, so the same alerting
        # rules keep the same version: the comparison is log-only, and the lock cue is
        # read by alerting only with selector = "lock" or "both".
        conv = relevant["detectors"]["convulsion"]
        for key in _COMPARE_ONLY:
            conv.pop(key)
        if conv["selector"] == "periodicity":
            for key in _LOCK_ONLY["convulsion"]:
                conv.pop(key)
            for section in ("motion", "window"):
                for key in _LOCK_ONLY[section]:
                    relevant[section].pop(key)
        digest = hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()
        return f"{RULES_VERSION}+{digest[:8]}"

    def with_overrides(self, **sections: Any) -> VigilConfig:
        """Return a copy with whole sections replaced, re-running validation."""
        return replace(self, **sections)


# --------------------------------------------------------------------------- loading

T = TypeVar("T")


def _coerce(tp: Any, value: Any, path: str) -> Any:
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        if value is None:
            return None
        return _coerce(args[0], value, path)
    if is_dataclass(tp) and isinstance(tp, type):
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: expected a table")
        return _build(tp, value, path)
    if isinstance(tp, type) and issubclass(tp, Enum):
        try:
            return tp(value)
        except ValueError:
            allowed = ", ".join(str(m.value) for m in tp)
            raise ConfigError(f"{path}: {value!r} is not one of: {allowed}") from None
    if origin is tuple:
        targs = get_args(tp)
        if not isinstance(value, list | tuple):
            raise ConfigError(f"{path}: expected an array")
        if len(targs) == 2 and targs[1] is Ellipsis:
            return tuple(_coerce(targs[0], v, f"{path}[{i}]") for i, v in enumerate(value))
        if len(value) != len(targs):
            raise ConfigError(f"{path}: expected {len(targs)} values, got {len(value)}")
        pairs = enumerate(zip(targs, value, strict=True))
        return tuple(_coerce(a, v, f"{path}[{i}]") for i, (a, v) in pairs)
    if tp is bool:
        if not isinstance(value, bool):
            raise ConfigError(f"{path}: expected true/false")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{path}: expected an integer")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ConfigError(f"{path}: expected a number")
        return float(value)
    if tp is str:
        if not isinstance(value, str):
            raise ConfigError(f"{path}: expected a string")
        return value
    raise ConfigError(f"{path}: unsupported config type {tp!r}")


def _build(cls: type[T], data: dict[str, Any], path: str = "") -> T:
    hints = get_type_hints(cls)
    known = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    unknown = set(data) - known
    if unknown:
        where = f" in [{path}]" if path else ""
        raise ConfigError(f"unknown config key(s){where}: {', '.join(sorted(unknown))}")
    kwargs = {k: _coerce(hints[k], v, f"{path}.{k}" if path else k) for k, v in data.items()}
    return cls(**kwargs)


def config_from_dict(data: dict[str, Any]) -> VigilConfig:
    return _build(VigilConfig, data)


def load_config(path: Path | str | None = None) -> VigilConfig:
    """Load a TOML config file; ``None`` returns the built-in defaults."""
    if path is None:
        return VigilConfig()
    p = Path(path)
    try:
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {p}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from None
    return config_from_dict(data)


def config_to_dict(config: VigilConfig) -> dict[str, Any]:
    def convert(obj: Any) -> Any:
        if isinstance(obj, Enum):
            return obj.value
        if isinstance(obj, dict):
            return {k: convert(v) for k, v in obj.items()}
        if isinstance(obj, list | tuple):
            return [convert(v) for v in obj]
        return obj

    result: dict[str, Any] = convert(asdict(config))
    return result
