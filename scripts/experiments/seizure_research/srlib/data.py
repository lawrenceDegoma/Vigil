"""Clip registry for the research cache (private, local only).

Every clip is a directory in the same format, whether it comes from the footage cache
(``data/private/research/cache``) or from domain bridging (``.../bridge``):

  gray.npy   uint8 T x H x W  analysis frames, exactly what the motion stage sees
  raw.npy    uint8 T x H x W  the same frames before the blur (perturbations start here)
  ts.npy     float64 T        timestamps in seconds
  meta.json  optional         {"kind", "domain", "positives", "source", "group", "notes"}

Labels: a clip is positive when it has convulsion intervals; everything else is a
negative clip. The sealed test set is listed in the private file ``sealed.txt``; a
sealed clip is never returned unless ``unseal=True`` is passed explicitly, and the
registry refuses to work at all when that file is missing (fail closed).
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
PRIVATE = ROOT / "data" / "private"
RESEARCH = PRIVATE / "research"
CACHE = RESEARCH / "cache"
BRIDGE = RESEARCH / "bridge"
FEATCACHE = RESEARCH / "featcache"
SEALED_FILE = RESEARCH / "sealed.txt"

# How each kind of footage is analysed (config files, --set overrides).
KIND_CONFIG: dict[str, tuple[list[str], list[str]]] = {
    "hand": ([str(ROOT / "config" / "handheld.toml")], []),
    "wide": ([], ["preprocess.crop=[0.2, 0.55, 0.55, 0.45]"]),
    "pi": ([], ["preprocess.crop=[0.14, 0.28, 0.66, 0.57]", "preprocess.width=384"]),
    # The same crop analysed with more of the main stream's detail (cost experiments).
    "pi480": ([], ["preprocess.crop=[0.14, 0.28, 0.66, 0.57]", "preprocess.width=480"]),
    "pi560": ([], ["preprocess.crop=[0.14, 0.28, 0.66, 0.57]", "preprocess.width=560"]),
    # Frames that are already at analysis geometry (bridged clips).
    "pi-direct": ([], ["preprocess.width=384"]),
}
KIND_DOMAIN = {"hand": "handheld", "wide": "fixed-phone", "pi": "pi", "pi-direct": "bridge",
               "pi480": "pi", "pi560": "pi"}  # fmt: skip


class SealedError(RuntimeError):
    """A sealed test clip was requested without an explicit unseal."""


def sealed_names() -> frozenset[str]:
    """Names of the sealed clips. Fails closed when the list is missing, empty or short.

    The file may carry a line ``#expect N``; the number of names must then equal N.
    """
    if not SEALED_FILE.is_file():
        raise SealedError(f"{SEALED_FILE} is missing: refusing to load clips (fail closed)")
    names: list[str] = []
    expect: int | None = None
    for line in SEALED_FILE.read_text().splitlines():
        line = line.strip()
        if line.startswith("#expect"):
            expect = int(line.split()[1])
        elif line and not line.startswith("#"):
            names.extend(line.split())
    if not names:
        raise SealedError(f"{SEALED_FILE} lists no clips: refusing to load clips (fail closed)")
    if expect is not None and len(set(names)) != expect:
        got = len(set(names))
        raise SealedError(f"{SEALED_FILE}: {got} names, {expect} expected (fail closed)")
    return frozenset(names)


def log_unseal(what: str) -> None:
    """Every deliberate opening of sealed clips leaves a line in a private log."""
    import datetime
    import sys

    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    with (RESEARCH / "unseal.log").open("a") as fh:
        fh.write(f"{stamp} {what} argv={' '.join(sys.argv)}\n")


def source_videos() -> dict[str, tuple[Path, str]]:
    """Cache clip name -> (original video, kind). Paths only; nothing is opened."""
    out: dict[str, tuple[Path, str]] = {}
    first = sorted(PRIVATE.glob("att.*.MP4"))
    if first:
        out["seizure1"] = (first[0], "hand")
    out["seizure2"] = (PRIVATE / "SeizureSample2.MP4", "hand")
    for n in ("IMG_2246", "IMG_4871", "IMG_5362"):
        out[n] = (PRIVATE / f"{n}.MOV", "hand")
    for n in ("IMG_3052", "IMG_3053"):
        out[n] = (PRIVATE / f"{n}.MOV", "wide")
    for d in (PRIVATE / "pi-incidents", RESEARCH / "clips-new"):
        for p in sorted(d.glob("*-incident.mp4")):
            out["pi-" + p.stem.removesuffix("-incident")] = (p, "pi")
    return out


def _label_intervals(video: Path, name: str = "") -> list[tuple[float, float]]:
    """Convulsion intervals: the team's corrected labels (labels_override.json) win."""
    over = RESEARCH / "labels_override.json"
    if over.is_file():
        table = json.loads(over.read_text())
        if name in table:
            return [(float(a), float(b)) for a, b in table[name]]
    lab = video.with_suffix(".labels.json")
    if not lab.is_file():
        return []
    events = json.loads(lab.read_text()).get("events", [])
    return [
        (float(e["start"]), float(e["end"])) for e in events if e.get("signal_type") == "convulsion"
    ]


@dataclass
class Clip:
    name: str
    path: Path
    kind: str  # key of KIND_CONFIG
    domain: str  # handheld | fixed-phone | pi | bridge-fixed | bridge-hand
    positives: list[tuple[float, float]] = field(default_factory=list)
    sealed: bool = False
    source: Path | None = None  # original video, when there is one
    group: str = ""  # clip this one was derived from (bridged clips)
    notes: str = ""

    @property
    def positive(self) -> bool:
        return bool(self.positives)

    @cached_property
    def ts(self) -> np.ndarray:
        return np.asarray(np.load(self.path / "ts.npy"), dtype=np.float64)

    @cached_property
    def gray(self) -> np.ndarray:
        return np.load(self.path / "gray.npy", mmap_mode="r")

    @property
    def has_raw(self) -> bool:
        return (self.path / "raw.npy").is_file()

    @cached_property
    def raw(self) -> np.ndarray:
        """Frames before the blur. Build with ``build_cache.py --raw <clip>``."""
        if not self.has_raw:
            raise FileNotFoundError(
                f"{self.name}: no raw.npy (run build_cache.py --raw {self.name})"
            )
        return np.load(self.path / "raw.npy", mmap_mode="r")

    def frames(self) -> dict[str, np.ndarray]:
        """Per-frame features stored by build_cache (baseline rules)."""
        with np.load(self.path / "frames.npz") as z:
            return {k: z[k] for k in z.files}

    def windows(self) -> dict[str, np.ndarray]:
        """windows.csv as columns (numeric columns as float arrays)."""
        with (self.path / "windows.csv").open() as fh:
            rows = list(csv.DictReader(fh))
        out: dict[str, np.ndarray] = {}
        for k in rows[0] if rows else []:
            col = [r[k] for r in rows]
            out[k] = np.array(col) if k == "suppressed" else np.array(col, dtype=np.float64)
        return out

    def result(self) -> dict[str, Any]:
        p = self.path / "result.json"
        return json.loads(p.read_text()) if p.is_file() else {}

    def config(self, sets: tuple[str, ...] = ()) -> Any:
        """The VigilConfig this clip is analysed with (plus rule overrides)."""
        from vigil_edge.cli import build_config

        files, base = KIND_CONFIG[self.kind]
        return build_config(files, [*base, *sets])


def _from_dir(d: Path, sealed: frozenset[str], videos: dict[str, tuple[Path, str]]) -> Clip:
    name = d.name
    meta: dict[str, Any] = {}
    if (d / "meta.json").is_file():
        meta = json.loads((d / "meta.json").read_text())
    video, kind = videos.get(name, (None, meta.get("kind", "pi")))
    kind = meta.get("kind", kind)
    positives = [tuple(p) for p in meta.get("positives", [])]
    if video is not None and "positives" not in meta:
        positives = _label_intervals(video, name)
    group = meta.get("group", "")
    return Clip(
        name=name,
        path=d,
        kind=kind,
        domain=meta.get("domain", KIND_DOMAIN.get(kind, kind)),
        positives=[(float(a), float(b)) for a, b in positives],
        # A clip derived from a sealed clip is sealed too.
        sealed=name in sealed or group in sealed or bool(meta.get("sealed", False)),
        source=video,
        group=group,
        notes=meta.get("notes", ""),
    )


def list_names(include_bridge: bool = True) -> list[str]:
    """All clip names on disk (names only; nothing is opened)."""
    dirs = [CACHE, BRIDGE] if include_bridge else [CACHE]
    return sorted(
        p.name for d in dirs if d.is_dir() for p in d.iterdir() if (p / "ts.npy").is_file()
    )


def load_clips(
    *, unseal: bool = False, include_bridge: bool = True, only_sealed: bool = False
) -> list[Clip]:
    """Development clips (default), or with ``unseal=True`` the sealed ones as well."""
    sealed = sealed_names()
    if unseal:
        log_unseal("load_clips")
    videos = source_videos()
    out: list[Clip] = []
    for root in (CACHE, BRIDGE) if include_bridge else (CACHE,):
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if not (d / "ts.npy").is_file():
                continue
            if d.name in sealed and not unseal:
                continue  # do not even read its metadata
            clip = _from_dir(d, sealed, videos)
            if clip.sealed and not unseal:
                continue
            if only_sealed and not clip.sealed:
                continue
            out.append(clip)
    return out


def get_clip(name: str, *, unseal: bool = False) -> Clip:
    sealed = sealed_names()
    if unseal and name in sealed:
        log_unseal(f"get_clip {name}")
    if name in sealed and not unseal:
        raise SealedError(f"{name} is in the sealed test set; pass --unseal only when told to")
    for root in (CACHE, BRIDGE):
        d = root / name
        if (d / "ts.npy").is_file():
            clip = _from_dir(d, sealed, source_videos())
            if clip.sealed and not unseal:
                raise SealedError(f"{name} derives from a sealed clip; pass --unseal")
            return clip
    raise KeyError(f"no clip named {name}")
