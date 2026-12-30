"""Domain bridging between handheld close-ups and the fixed camera (private, local only).

Why: every recorded positive is a handheld close-up and every fixed-camera clip is a
negative, so camera domain is confounded with class. Two tools reduce that:

  stab       lock a handheld video onto its scene (srlib/stabilise.py) and write check sheets
  transplant scale the locked subject to a chosen length in analysis pixels and composite
             it onto real fixed-camera background footage (quiet stretch of a development
             clip, with its own sensor noise), at full camera resolution; then encode
             (lossless and H.264 at the camera's bitrate) and run the production pipeline
             on both the direct path (P1) and the 640x360 lores path (P2)
  shake      the reverse: view a fixed-camera clip through a moving close-up window that
             follows the camera path measured from a handheld video (handheld config)

Subject pose on the canvas (centre, nose-to-rump length, angle) is measured by eye from
the check sheets and kept in the private file bridge/poses.json; nothing identifying is
stored in this script. Outputs are ordinary clip directories under bridge/.

  uv run --project services/edge python scripts/experiments/seizure_research/bridge.py stab seizure1
  ... bridge.py transplant --sizes 70,98,140,200 --backgrounds a,b
  ... bridge.py shake
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from build_cache import build_from_video
from srlib.data import BRIDGE, RESEARCH, get_clip, source_videos
from srlib.stabilise import Stabilised, stabilise

from vigil_edge.sources.video_file import VideoFileSource

STAB = BRIDGE / "_stab"
VIDEO = BRIDGE / "_video"
POSES = BRIDGE / "poses.json"
FPS = 15.0
FULL = (1280, 720)  # camera main stream
CROP = (0.14, 0.28, 0.66, 0.57)  # deployed analysis crop
ANALYSIS_W = 384


def poses() -> dict[str, Any]:
    return json.loads(POSES.read_text()) if POSES.is_file() else {}


def load_gray(
    video: Path, t0: float, t1: float, scale: float = 1.0
) -> tuple[list[np.ndarray], Any]:
    """Greyscale frames at 15 fps between t0 and t1 (same sampling as production)."""
    src = VideoFileSource(video, target_fps=FPS, start=t0, end=t1)
    frames, ts = [], []
    for fr in src.frames():
        g = cv2.cvtColor(fr.image, cv2.COLOR_BGR2GRAY)
        if scale != 1.0:
            g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        frames.append(g)
        ts.append(fr.timestamp)
    src.close()
    return frames, np.array(ts)


# ----------------------------------------------------------------------- stab


def _grid(img: np.ndarray, label: str = "") -> np.ndarray:
    g = img.copy()
    h, w = g.shape
    for j in range(1, 10):
        cv2.line(g, (w * j // 10, 0), (w * j // 10, h), 255 if j == 5 else 0, 1)
        cv2.line(g, (0, h * j // 10), (w, h * j // 10), 255 if j == 5 else 0, 1)
    if label:
        cv2.putText(g, label, (3, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, 255, 2)
    return g


def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    """Centred moving median then mean over n samples (edges held)."""
    pad = np.pad(x, n // 2, mode="edge")
    med = np.array([np.median(pad[i : i + n]) for i in range(x.size)])
    pad = np.pad(med, n // 2, mode="edge")
    return np.convolve(pad, np.ones(n) / n, mode="valid")[: x.size]


def blob_pose(frames: list[np.ndarray], m: np.ndarray, open_frac: float = 0.11) -> np.ndarray:
    """Re-reference a locked video to a bright subject on darker ground.

    The scene lock removes fast shake but its scale and position drift when the camera
    moves around the subject. Here the subject's torso (largest bright blob after a wide
    opening, so limbs and small bright objects drop out) gives position and size; only
    their slow parts (2 s smoothing) are used, the fast part still comes from the lock.
    Returns frame -> subject-fixed canvas transforms (same canvas size).
    """
    h, w = frames[0].shape
    k = round(open_frac * w) | 1
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    cen = np.full((len(frames), 2), np.nan)
    area = np.full(len(frames), np.nan)
    for i, fr in enumerate(frames):
        g = cv2.GaussianBlur(fr, (9, 9), 0)
        _, bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        bw = cv2.morphologyEx(bw, cv2.MORPH_OPEN, kern)
        n, _lab, stats, cents = cv2.connectedComponentsWithStats(bw)
        if n > 1:
            j = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            cen[i], area[i] = cents[j], stats[j, cv2.CC_STAT_AREA]
    good = ~np.isnan(area)
    idx = np.arange(len(frames))
    for col in (cen[:, 0], cen[:, 1], area):
        col[~good] = np.interp(idx[~good], idx[good], col[good])
    n = round(2 * FPS) | 1
    inv = np.linalg.inv(m)
    ref = m[0] @ np.array([w / 2, h / 2, 1.0])  # a fixed canvas point
    cam = np.array([(iv @ ref)[:2] for iv in inv])  # where the lock puts it in each frame
    slow = [_smooth(cen[:, 0] - cam[:, 0], n), _smooth(cen[:, 1] - cam[:, 1], n)]
    centre = cam + np.stack(slow, 1)
    size = _smooth(np.sqrt(area), n)
    scale = np.median(size) / size
    ang = np.arctan2(m[:, 1, 0], m[:, 0, 0])
    out = np.zeros_like(m)
    cx, cy = m[0, 0, 2] + w / 2, m[0, 1, 2] + h / 2
    for i in range(len(frames)):
        c, s_ = np.cos(ang[i]) * scale[i], np.sin(ang[i]) * scale[i]
        out[i] = [[c, -s_, cx - (c * centre[i, 0] - s_ * centre[i, 1])],
                  [s_, c, cy - (s_ * centre[i, 0] + c * centre[i, 1])], [0, 0, 1]]  # fmt: skip
    return out


def cmd_stab(
    name: str, t_end: float, scale: float, view: tuple[float, float, float, float], blob: bool
) -> None:
    cv2.setNumThreads(2)
    video = source_videos()[name][0]
    frames, ts = load_gray(video, 0.0, t_end, scale)
    st = stabilise(frames)
    print(f"{name}: {len(frames)} frames at scale {scale}, canvas {st.canvas}; "
          f"chain failures {int((st.chain_inliers[1:] == 0).sum())}, "
          f"anchor corrections {int((st.anchor_inliers > 0).sum())} "
          f"(median {np.median(st.correction_px[st.anchor_inliers > 0]):.2f} px)")  # fmt: skip
    if blob:
        st.m = blob_pose(frames, st.m)
    # First-seen mosaic and coverage in the final coordinates, plus check sheets.
    cw, ch = st.canvas
    x0, y0, x1, y1 = (round(view[0] * cw), round(view[1] * ch), round(view[2] * cw),
                      round(view[3] * ch))  # fmt: skip
    out = RESEARCH / "frames"
    first = np.zeros((ch, cw), np.uint8)
    seen = np.zeros((ch, cw), bool)
    held = np.zeros((ch, cw), np.uint8)
    tiles = []
    pick = {int(i) for i in np.linspace(0, len(frames) - 1, 18)}
    ones = np.full(frames[0].shape, 255, np.uint8)
    for i, fr in enumerate(frames):
        warp = cv2.warpAffine(fr, st.m[i][:2], st.canvas, flags=cv2.INTER_LINEAR)
        cover = cv2.warpAffine(ones, st.m[i][:2], st.canvas, flags=cv2.INTER_NEAREST) > 0
        new = cover & ~seen
        first[new] = warp[new]
        seen |= cover
        held[cover] = warp[cover]
        if i in pick:
            s2 = 250 / (x1 - x0)
            t = cv2.resize(held[y0:y1, x0:x1], None, fx=s2, fy=s2, interpolation=cv2.INTER_AREA)
            tiles.append(_grid(t, f"{ts[i]:.0f}s"))
    rows = [np.hstack(tiles[k : k + 6]) for k in range(0, 18, 6)]
    cv2.imwrite(str(out / f"dev-stab-{name}-time.png"), np.vstack(rows))
    s = 600 / (x1 - x0)
    mosaic = cv2.resize(first[y0:y1, x0:x1], None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(out / f"dev-stab-{name}-mosaic.png"), _grid(mosaic, f"{x0},{y0}-{x1},{y1}"))
    STAB.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        STAB / f"{name}.npz", m=st.m, canvas=np.array(st.canvas), first=first, seen=seen,
        ts=ts, scale=scale, chain=st.chain_inliers, anchor=st.anchor_inliers,
        corr=st.correction_px,
    )  # fmt: skip


def load_stab(name: str) -> tuple[Stabilised, np.ndarray, float]:
    z = np.load(STAB / f"{name}.npz")
    st = Stabilised(z["m"], tuple(int(v) for v in z["canvas"]), z["first"], z["seen"],
                    z["chain"], z["anchor"], z["corr"])  # fmt: skip
    return st, z["ts"], float(z["scale"])


# ------------------------------------------------------------------ transplant


def background_frames(clip_name: str, t0: float, t1: float) -> list[np.ndarray]:
    """Full-resolution grey frames of a quiet stretch of a fixed-camera development clip."""
    clip = get_clip(clip_name)  # raises for sealed clips
    assert clip.source is not None
    frames, _ = load_gray(clip.source, t0, t1)
    return frames


def crop_box() -> tuple[int, int, int, int]:
    w, h = FULL
    x0, y0 = round(CROP[0] * w), round(CROP[1] * h)
    return x0, y0, min(w, round((CROP[0] + CROP[2]) * w)), min(h, round((CROP[1] + CROP[3]) * h))


class Encoder:
    def __init__(self, path: Path, lossless: bool, kbps: int = 1000) -> None:
        exe = shutil.which("ffmpeg")
        assert exe is not None, "ffmpeg is required"
        quality = ["-qp", "0"] if lossless else ["-b:v", f"{kbps}k", "-maxrate", f"{kbps * 2}k",
                                                 "-bufsize", f"{kbps * 2}k"]  # fmt: skip
        self.p = subprocess.Popen(
            [exe, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
             "-s", f"{FULL[0]}x{FULL[1]}", "-r", f"{FPS:g}", "-i", "-", "-c:v", "libx264",
             "-preset", "veryfast", *quality, "-pix_fmt", "yuv420p", "-threads", "2", str(path)],
            stdin=subprocess.PIPE,
        )  # fmt: skip

    def write(self, frame: np.ndarray) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(frame.tobytes())

    def close(self) -> None:
        assert self.p.stdin is not None
        self.p.stdin.close()
        if self.p.wait() != 0:
            raise RuntimeError("ffmpeg failed")


def refilm_still(name: str) -> tuple[list[np.ndarray], Stabilised, np.ndarray]:
    """A still picture of the scene, re-filmed along the real camera path and stabilised
    again from scratch. Method from the critic's round-2 control (r2_dogfree.py)."""
    st, ts, scale = load_stab(name)
    video = source_videos()[name][0]
    fr, _ = load_gray(video, 0.0, float(ts[-1]) + 1e-3, scale)
    t0 = {"seizure1": 30.0}.get(name, 6.0)
    still = st.first.astype(np.float32)
    one = cv2.erode(np.full(fr[0].shape, 255, np.uint8), np.ones((3, 3), np.uint8),
                    borderType=cv2.BORDER_CONSTANT, borderValue=0)  # fmt: skip
    for i in range(int(t0 * FPS) + 1):
        w = cv2.warpAffine(fr[i], st.m[i][:2], st.canvas)
        c = cv2.warpAffine(one, st.m[i][:2], st.canvas) > 250
        still[c] = w[c]
    rng = np.random.default_rng(0)
    h, w_ = fr[0].shape
    out = []
    for i in range(len(fr)):
        g = cv2.warpAffine(still, np.linalg.inv(st.m[i])[:2], (w_, h), flags=cv2.INTER_CUBIC,
                           borderMode=cv2.BORDER_REFLECT)  # fmt: skip
        out.append(np.clip(g + rng.normal(0, 2, g.shape), 0, 255).astype(np.uint8))
    s2 = stabilise(out)
    if poses()[name].get("blob"):
        s2.m = blob_pose(out, s2.m)
    k = int(t0 * FPS)  # align the new canvas to the old one so the same pose applies
    fix = st.m[k] @ np.linalg.inv(s2.m[k])
    s2.m = np.array([fix @ q for q in s2.m])
    s2.first = np.clip(still, 0, 255).astype(np.uint8)
    s2.seen, s2.canvas = st.seen, st.canvas
    return out, s2, ts


def transplant(
    name: str, length_px: float, bg: str, *, frozen: bool = False, lead: float = 15.0,
    tail: float = 15.0, place: tuple[float, float] = (0.5, 0.62), keep_video: bool = False,
    region: str = "", gain: float = 1.0, ellipse: tuple[float, float] | None = None,
    variants: bool = True, extra_kinds: tuple[str, ...] = (), null: str = "",
) -> list[str]:  # fmt: skip
    """One (seizure, subject length, background) cell: 2 encodings x 2 replay paths.

    ``null`` makes a control that must stay silent, from the same video and camera path:
    ``ground1``/``ground2`` paste a subject-free patch of ground (``pose["ground"]``:
    centre and ellipse), ``still`` pastes a still picture of the scene re-filmed along the
    measured camera path and stabilised again from scratch (only artefacts move).
    """
    cv2.setNumThreads(1)
    pose = dict(poses()[name])
    bgs = poses()["backgrounds"][bg]
    if null == "still":
        frames, st, ts = refilm_still(name)
    else:
        st, ts, scale = load_stab(name)
        video = source_videos()[name][0]
        frames, _ = load_gray(video, 0.0, float(ts[-1]) + 1e-3, scale)
    if null.startswith("ground"):
        pose["centre"], ellipse = pose["ground"][null]
    assert len(frames) == len(ts)
    back = background_frames(bgs["clip"], bgs["t0"], bgs["t1"])
    x0, y0, x1, y1 = crop_box()
    px_per_analysis = (x1 - x0) / ANALYSIS_W
    k = length_px * px_per_analysis / pose["length"]  # canvas px -> full-frame px
    ang = -np.deg2rad(pose["angle"])
    cx, cy = pose["centre"]
    tx, ty = x0 + place[0] * (x1 - x0), y0 + place[1] * (y1 - y0)
    c, s = np.cos(ang) * k, np.sin(ang) * k
    sim = np.array([[c, -s, tx - (c * cx - s * cy)], [s, c, ty - (s * cx + c * cy)], [0, 0, 1.0]])
    # Static patch: an ellipse around the subject, inside what the video ever showed.
    seen = cv2.warpAffine(st.seen.astype(np.uint8) * 255, sim[:2], FULL, flags=cv2.INTER_LINEAR)
    ell = np.zeros(FULL[::-1], np.uint8)
    ax = ellipse or pose.get("ellipse", [0.8, 0.65])
    lpx = length_px * px_per_analysis
    cv2.ellipse(ell, (round(tx), round(ty)), (round(ax[0] * lpx), round(ax[1] * lpx)), 0, 0, 360,
                255, -1)  # fmt: skip
    if region:  # must-alert variants: only part of the subject is visible
        keep = np.zeros_like(ell)
        rx0, ry0, rx1, ry1 = pose["regions"][region]  # in subject lengths about the centre
        cv2.rectangle(keep, (round(tx + rx0 * lpx), round(ty + ry0 * lpx)),
                      (round(tx + rx1 * lpx), round(ty + ry1 * lpx)), 255, -1)  # fmt: skip
        ell = cv2.bitwise_and(ell, keep)
    feather = max(3, round(0.06 * lpx)) | 1
    hard = cv2.erode(cv2.bitwise_and(ell, seen), np.ones((feather, feather), np.uint8))
    alpha = cv2.GaussianBlur(hard, (feather, feather), 0).astype(np.float32) / 255.0
    held = cv2.warpAffine(st.first, sim[:2], FULL, flags=cv2.INTER_LINEAR).astype(np.float32)
    band = (alpha > 0.05) & (alpha < 0.6)
    # Brightness: the patch rim takes the background's level; ``gain`` scales the patch
    # contrast about its rim level (1 = as filmed).
    rim = float(np.median(held[band])) if band.any() else 0.0
    offset = float(np.median(back[0][band])) - rim if band.any() else 0.0
    ones = np.full(frames[0].shape, 255, np.uint8)
    edge = max(5, round(0.04 * frames[0].shape[1])) | 1
    inner = cv2.GaussianBlur(cv2.erode(cv2.copyMakeBorder(
        ones[edge:-edge, edge:-edge], edge, edge, edge, edge, cv2.BORDER_CONSTANT, value=0),
        np.ones((edge, edge), np.uint8)), (edge, edge), 0)  # fmt: skip

    def paste(i: int) -> None:
        g = sim @ st.m[i]
        f = float(np.sqrt(abs(np.linalg.det(g[:2, :2]))))
        fr, wm = frames[i], inner
        if f < 0.7:  # shrink with area averaging first, so the warp itself is near 1:1
            fr = cv2.resize(fr, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
            wm = cv2.resize(inner, (fr.shape[1], fr.shape[0]), interpolation=cv2.INTER_AREA)
            g = g @ np.diag([1 / f, 1 / f, 1.0])
        warp = cv2.warpAffine(fr, g[:2], FULL, flags=cv2.INTER_LINEAR)
        a = cv2.warpAffine(wm, g[:2], FULL, flags=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        held[:] = a * warp + (1.0 - a) * held

    tag = f"T-{name}-L{round(length_px):03d}-bg{bg}" + (f"-{region}" if region else "")
    tag += "-frozen" if frozen else ""
    tag += f"-g{gain:g}" if gain != 1.0 else ""
    tag += f"-e{ellipse[0]:g}x{ellipse[1]:g}" if ellipse and not null else ""
    if null:
        tag = f"N-{null}-{name}-L{round(length_px):03d}-bg{bg}"
    VIDEO.mkdir(parents=True, exist_ok=True)
    vids = {"raw": VIDEO / f"{tag}-raw.mkv", "h264": VIDEO / f"{tag}-h264.mp4"}
    enc = {"raw": Encoder(vids["raw"], True), "h264": Encoder(vids["h264"], False)}
    n_lead, n_tail = round(lead * FPS), round(tail * FPS)
    order = [0] * n_lead + list(range(len(frames))) + [len(frames) - 1] * n_tail
    if frozen:
        order = [0] * len(order)
    period = 2 * (len(back) - 1)
    last = -1
    for j, i in enumerate(order):
        if i != last:
            paste(i)
            last = i
        b = j % period
        bgf = back[b if b < len(back) else period - b].astype(np.float32)
        patch = (held - rim) * gain + rim + offset
        out = np.clip(bgf * (1.0 - alpha) + patch * alpha, 0, 255).astype(np.uint8)
        for e in enc.values():
            e.write(out)
    for e in enc.values():
        e.close()
    pos = [] if frozen or null else [[lead + a, lead + b] for a, b in pose["positives"]]
    lines = []
    for codec, vid in vids.items():
        if not variants and codec != "raw":
            continue
        for path, lores in (("p1", None), ("p2", (640, 360))) if variants else (("p1", None),):
            cname = f"{tag}-{codec}-{path}"
            meta = {
                "kind": "pi", "domain": "null" if null else "bridge-fixed", "group": name,
                "positives": pos, "null": null,
                "length_px": length_px, "background": bg, "codec": codec, "path": path,
                "frozen": frozen, "lead": lead, "region": region, "gain": gain,
                "secondary": [[lead + a, lead + b] for a, b in pose.get("secondary", [])],
                "notes": "transplant of a handheld positive onto fixed-camera background",
            }  # fmt: skip
            raw = codec == "raw" and path == "p1" and bg == "a" and gain == 1.0 and not ellipse
            lines.append(build_from_video(cname, vid, "pi", BRIDGE / cname, meta, lores=lores,
                                          keep_raw=raw))  # fmt: skip
    for kind in extra_kinds:  # the lossless render analysed with another configuration
        cname = f"{tag}-raw-p1-{kind}"
        meta = {
            "kind": kind, "domain": f"bridge-{kind}", "group": name, "positives": pos,
            "length_px": length_px, "background": bg, "codec": "raw", "path": "p1",
            "frozen": frozen, "lead": lead, "region": region, "gain": gain,
            "secondary": [[lead + a, lead + b] for a, b in pose.get("secondary", [])],
        }  # fmt: skip
        lines.append(build_from_video(cname, vids["raw"], kind, BRIDGE / cname, meta,
                                      keep_raw=False))  # fmt: skip
    if not keep_video:
        for vid in vids.values():
            vid.unlink(missing_ok=True)
    return lines


def shake(neg: str, path_from: str, span: float = 75.0, length_px: float = 98.0) -> str:
    """Reverse bridge: film a fixed-camera clip the way ``path_from`` was filmed.

    A virtual handheld camera looks at the fixed-camera frame with the framing, wander
    and shake measured from the handheld video (its frame -> subject-fixed canvas
    transforms), centred on where the clip's activity is and scaled so the subject fills
    the virtual frame as it filled the phone's. The result is analysed with the handheld
    configuration. The picture is upsampled, so it is softer than a real close-up.
    """
    cv2.setNumThreads(1)
    clip = get_clip(neg)  # raises for sealed clips
    assert clip.source is not None
    pose = poses()[path_from]
    st, _ts, scale = load_stab(path_from)
    f = clip.frames()
    act = f["motion_fraction"] > 0.004
    if not act.any():
        return f"{neg}: no activity, skipped"
    t_act = f["timestamp"][act]
    cen = np.nanmedian(f["centroid"][act], axis=0)
    t0 = max(0.0, float(t_act[0]) - 10.0)
    frames, _ = load_gray(clip.source, t0, t0 + span)
    x0, y0, x1, y1 = crop_box()
    target = np.array([x0 + cen[0] * (x1 - x0), y0 + cen[1] * (y1 - y0)])
    k = length_px * (x1 - x0) / ANALYSIS_W / pose["length"]
    cx, cy = pose["centre"]
    a = np.array([[k, 0, target[0] - k * cx], [0, k, target[1] - k * cy], [0, 0, 1.0]])
    src = VideoFileSource(source_videos()[path_from][0])
    w, h = (round(v * scale) for v in src.frame_size)
    src.close()
    n = len(st.m)
    name = f"R-{neg}-as-{path_from}"
    VIDEO.mkdir(parents=True, exist_ok=True)
    vid = VIDEO / f"{name}.mkv"
    exe = shutil.which("ffmpeg")
    assert exe is not None
    ew, eh = w + w % 2, h + h % 2
    enc = subprocess.Popen(
        [exe, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s",
         f"{ew}x{eh}", "-r", f"{FPS:g}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
         "-qp", "0", "-pix_fmt", "yuv420p", "-threads", "2", str(vid)],
        stdin=subprocess.PIPE,
    )  # fmt: skip
    assert enc.stdin is not None
    period = 2 * (n - 1)
    for i, fr in enumerate(frames):
        j = i % period
        m = a @ st.m[j if j < n else period - j]  # virtual frame -> fixed-camera frame
        out = cv2.warpAffine(fr, m[:2], (ew, eh), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                             borderMode=cv2.BORDER_REPLICATE)  # fmt: skip
        enc.stdin.write(out.tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    meta = {
        "kind": "hand",
        "domain": "bridge-hand",
        "group": neg,
        "positives": [],
        "path_from": path_from,
        "t0": t0,
        "notes": "fixed-camera negative seen through a measured handheld camera path",
    }
    line = build_from_video(name, vid, "hand", BRIDGE / name, meta, keep_raw=False)
    vid.unlink(missing_ok=True)
    return line


def cmd_shake(args: argparse.Namespace) -> None:
    from srlib.data import load_clips

    negs = [c.name for c in load_clips(include_bridge=False) if c.domain == "pi"]
    jobs = [(n, p) for p in args.paths.split(",") for n in negs]
    with ProcessPoolExecutor(args.jobs) as pool:
        for fut in as_completed([pool.submit(shake, n, p) for n, p in jobs]):
            print(fut.result(), flush=True)


def cmd_transplant(args: argparse.Namespace) -> None:
    jobs: list[tuple[Any, ...]] = []
    for name in args.clips.split(","):
        for bg in args.backgrounds.split(","):
            for size in (float(s) for s in args.sizes.split(",")):
                jobs.append((name, size, bg, False, args.region))
        if args.controls:
            jobs.append((name, 98.0, "a", True, ""))
    with ProcessPoolExecutor(args.jobs) as pool:
        futs = [pool.submit(transplant, n, s, b, frozen=f, region=r, keep_video=args.keep_video)
                for n, s, b, f, r in jobs]  # fmt: skip
        for fut in as_completed(futs):
            print("\n".join(fut.result()), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("stab")
    a.add_argument("name")
    a.add_argument("--t-end", type=float, default=80.0)
    a.add_argument("--scale", type=float, default=1.0)
    a.add_argument("--view", default="0.2,0.2,0.8,0.8", help="canvas fractions x0,y0,x1,y1")
    a.add_argument("--blob", action="store_true", help="bright subject: re-reference to it")
    b = sub.add_parser("transplant")
    b.add_argument("--clips", default="seizure1,seizure2")
    b.add_argument("--sizes", default="70,98,140,200")
    b.add_argument("--backgrounds", default="a,b")
    b.add_argument("--region", default="")
    b.add_argument("--controls", action="store_true", help="also the frozen-patch control")
    b.add_argument("--keep-video", action="store_true")
    b.add_argument("--jobs", type=int, default=4)
    c = sub.add_parser("shake")
    c.add_argument("--paths", default="seizure1,seizure2", help="handheld videos to copy from")
    c.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    if args.cmd == "shake":
        cmd_shake(args)
    elif args.cmd == "stab":
        view = tuple(float(v) for v in args.view.split(","))
        cmd_stab(args.name, args.t_end, args.scale, view, args.blob)  # type: ignore[arg-type]
    else:
        cmd_transplant(args)


if __name__ == "__main__":
    main()
