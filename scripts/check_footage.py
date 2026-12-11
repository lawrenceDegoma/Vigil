"""Replay the owner's private labelled clips through the current rules.

Local only: the clips, their labels and this check's manifest live in gitignored
data/private/. Run with `make check-footage` before changing or deploying detection
rules; every change must still catch every real seizure (ADR-025).

Manifest (data/private/footage.toml): one [[clip]] per video, with
    path, expect = "seizure" | "nothing", and optionally configs = [...], set = [...]
A seizure clip may set by = <seconds>: the alert must open before this offset.
"""

from __future__ import annotations

import sys
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from vigil_edge.cli import build_config
from vigil_edge.models import HeldDetection, SignalType
from vigil_edge.pipeline import run_pipeline
from vigil_edge.sources.video_file import VideoFileSource

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ROOT / "data" / "private"


def check(clip: dict[str, Any]) -> tuple[bool, str]:
    cfg = build_config([str(ROOT / c) for c in clip.get("configs", [])], clip.get("set", []))
    source = VideoFileSource(PRIVATE / clip["path"], target_fps=cfg.source.target_fps)
    res = run_pipeline(source, cfg)
    alerts = [i for i in res.incidents if i.signal_type is SignalType.CONVULSION]
    held = sum(isinstance(o, HeldDetection) for o in res.outputs)
    found = ", ".join(f"alert {i.opened_at - i.started_at:.1f} s after onset" for i in alerts)
    if clip["expect"] == "seizure":
        ok = bool(alerts) and alerts[0].opened_at <= clip.get("by", float("inf"))
    else:
        ok = not alerts
    note = f" (held back {held}x)" if held else ""
    return ok, f"{clip['path']:<46} expect {clip['expect']:<8} -> {found or 'no alert'}{note}"


def main() -> int:
    manifest = PRIVATE / "footage.toml"
    if not manifest.is_file():
        print("no data/private/footage.toml: nothing to check", file=sys.stderr)
        return 2
    clips = tomllib.loads(manifest.read_text())["clip"]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(check, clips))
    for ok, line in results:
        print("PASS" if ok else "FAIL", line)
    failed = sum(not ok for ok, _ in results)
    print(f"{len(results) - failed} of {len(results)} clips as expected")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
