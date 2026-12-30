"""Perturbation ensemble: small changes a robust decision must survive.

Each perturbation maps the *unblurred* analysis frames (raw.npy) and timestamps to new
ones; the production blur is applied afterwards, so the motion stage sees what it would
see had the camera delivered the perturbed picture. ``base`` returns the cached blurred
frames untouched.

  zoom-/zoom+   subject 7 % smaller / larger (resize about the centre)
  noise         Gaussian sensor noise, sigma 4 grey levels
  dark/bright   gain 0.8 / 1.25
  jpeg          per-frame JPEG, quality 50
  h264          libx264 crf 30 at analysis size via ffmpeg (skipped when ffmpeg is missing)
  shift         first 0.2 s of the CLIP dropped. Note: this does not move the window grid
                relative to a movement that the evaluator cuts to (start offsets); use the
                evaluator's ``phases`` for that. Kept for whole-clip runs only.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import cv2
import numpy as np

Frames = Iterator[np.ndarray]


def blur(frame: np.ndarray, k: int = 5) -> np.ndarray:
    return cv2.GaussianBlur(frame, (k, k), 0) if k > 1 else frame


def _zoom(frame: np.ndarray, s: float) -> np.ndarray:
    h, w = frame.shape
    if s >= 1.0:
        cw, ch = round(w / s), round(h / s)
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        return cv2.resize(frame[y0 : y0 + ch, x0 : x0 + cw], (w, h), interpolation=cv2.INTER_LINEAR)
    sw, sh = round(w * s), round(h * s)
    small = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
    x0, y0 = (w - sw) // 2, (h - sh) // 2
    return cv2.copyMakeBorder(
        small, y0, h - sh - y0, x0, w - sw - x0, borderType=cv2.BORDER_REPLICATE
    )


def _gain(frame: np.ndarray, g: float) -> np.ndarray:
    return cv2.convertScaleAbs(frame, alpha=g)


def _jpeg(frame: np.ndarray, q: int) -> np.ndarray:
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, q])
    assert ok
    return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)


def h264_roundtrip(frames: np.ndarray, fps: float, crf: int = 30) -> np.ndarray:
    """Encode a T x H x W uint8 stack with libx264 and decode it again (same length)."""
    exe = shutil.which("ffmpeg")
    if exe is None:
        raise RuntimeError("ffmpeg not found")
    t, h, w = frames.shape
    ph, pw = h + h % 2, w + w % 2  # yuv420p needs even sizes
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "x.mkv"
        enc = subprocess.Popen(
            [exe, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
             "-s", f"{pw}x{ph}", "-r", f"{fps:.4f}", "-i", "-", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
             "-threads", "1", str(out)],
            stdin=subprocess.PIPE,
        )  # fmt: skip
        assert enc.stdin is not None
        for fr in frames:
            if (ph, pw) != (h, w):
                fr = cv2.copyMakeBorder(fr, 0, ph - h, 0, pw - w, cv2.BORDER_REPLICATE)
            enc.stdin.write(np.ascontiguousarray(fr).tobytes())
        enc.stdin.close()
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg encode failed")
        dec = subprocess.run(
            [exe, "-loglevel", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "gray",
             "-threads", "1", "-"],
            capture_output=True, check=True,
        )  # fmt: skip
    arr = np.frombuffer(dec.stdout, np.uint8).reshape(-1, ph, pw)[:, :h, :w]
    if arr.shape[0] != t:
        raise RuntimeError(f"h264 round trip changed the frame count ({t} -> {arr.shape[0]})")
    return arr


def _per_frame(fn: Callable[[np.ndarray], np.ndarray]) -> Callable[..., tuple[Frames, np.ndarray]]:
    def apply(raw: np.ndarray, ts: np.ndarray, k: int) -> tuple[Frames, np.ndarray]:
        return (blur(fn(np.asarray(f)), k) for f in raw), ts

    return apply


def _noise(sigma: float, seed: int = 7) -> Callable[..., tuple[Frames, np.ndarray]]:
    def apply(raw: np.ndarray, ts: np.ndarray, k: int) -> tuple[Frames, np.ndarray]:
        rng = np.random.default_rng(seed)

        def gen() -> Frames:
            for f in raw:
                n = rng.normal(0.0, sigma, f.shape).astype(np.float32)
                yield blur(np.clip(f.astype(np.float32) + n, 0, 255).astype(np.uint8), k)

        return gen(), ts

    return apply


def _h264(raw: np.ndarray, ts: np.ndarray, k: int) -> tuple[Frames, np.ndarray]:
    fps = (ts.size - 1) / max(float(ts[-1] - ts[0]), 1e-6)
    out = h264_roundtrip(np.asarray(raw), fps)
    return (blur(f, k) for f in out), ts


def _shift(n: int) -> Callable[..., tuple[Frames, np.ndarray]]:
    def apply(raw: np.ndarray, ts: np.ndarray, k: int) -> tuple[Frames, np.ndarray]:
        return (blur(np.asarray(f), k) for f in raw[n:]), ts[n:]

    return apply


def _drop(count: int, seed: int) -> Callable[..., tuple[Frames, np.ndarray]]:
    """``count`` randomly chosen frames never arrive (the timestamps keep their gaps)."""

    def apply(raw: np.ndarray, ts: np.ndarray, k: int) -> tuple[Frames, np.ndarray]:
        rng = np.random.default_rng(seed)
        gone = set(rng.choice(np.arange(5, ts.size - 5), size=count, replace=False).tolist())
        keep = np.array([i for i in range(ts.size) if i not in gone])
        return (blur(np.asarray(raw[i]), k) for i in keep), ts[keep]

    return apply


PERTURBATIONS: dict[str, Callable[..., tuple[Frames, np.ndarray]]] = {
    "zoom-": _per_frame(lambda f: _zoom(f, 0.93)),
    "zoom+": _per_frame(lambda f: _zoom(f, 1.07)),
    "noise": _noise(4.0),
    "dark": _per_frame(lambda f: _gain(f, 0.8)),
    "bright": _per_frame(lambda f: _gain(f, 1.25)),
    "jpeg": _per_frame(lambda f: _jpeg(f, 50)),
    "h264": _h264,
    "shift": _shift(3),
    # Second tier (protocol section 4): not part of the default ensemble.
    "noise2": _noise(2.0, seed=11),
    "noise6": _noise(6.0, seed=13),
    "gain0.7": _per_frame(lambda f: _gain(f, 0.7)),
    "zoom0.8": _per_frame(lambda f: _zoom(f, 0.8)),
    "zoom1.1": _per_frame(lambda f: _zoom(f, 1.1)),
    "soft": _per_frame(lambda f: cv2.GaussianBlur(f, (3, 3), 0)),
    "drop2": _drop(2, seed=17),
    "drop3pc": lambda raw, ts, k: _drop(max(1, round(0.03 * ts.size)), seed=19)(raw, ts, k),
}
EXTRA = ("noise2", "noise6", "gain0.7", "zoom0.8", "zoom1.1", "soft", "drop2", "drop3pc")
if shutil.which("ffmpeg") is None:
    del PERTURBATIONS["h264"]


def perturbed(
    name: str, clip_gray: np.ndarray, clip_raw: np.ndarray | None, ts: np.ndarray, k: int = 5
) -> tuple[Frames, np.ndarray]:
    """Frames (blurred, ready for the motion stage) and timestamps for one perturbation."""
    if name == "base":
        return iter(clip_gray), ts
    if clip_raw is None:
        raise FileNotFoundError("perturbations need raw.npy (build_cache.py --raw)")
    return PERTURBATIONS[name](clip_raw, ts, k)
