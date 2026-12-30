"""Lock a handheld video onto its (static) scene: per-frame similarity to a fixed canvas.

Two estimates are combined for every frame:

1. frame-to-frame camera motion (sparse Lucas-Kanade + RANSAC similarity), chained to
   predict where the frame sits on the canvas;
2. a correction against a slowly updated *anchor mosaic* held in canvas coordinates,
   which removes the drift a pure chain accumulates.

RANSAC follows the dominant motion: the scene and whatever lies still in it. Moving
limbs are outliers. The model is a similarity, so strong viewpoint changes (walking
around the subject) leave slow residual warping; fast shake is removed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

LK: dict[str, Any] = {"winSize": (21, 21), "maxLevel": 3}


def to3(m: np.ndarray) -> np.ndarray:
    return np.vstack([m, [0.0, 0.0, 1.0]]) if m.shape[0] == 2 else m


def similarity(src: np.ndarray, dst: np.ndarray, thr: float = 2.0) -> tuple[np.ndarray, int] | None:
    if len(src) < 12:
        return None
    m, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=thr)
    if m is None or inl is None:
        return None
    return to3(m), int(inl.sum())


def track(
    a: np.ndarray, b: np.ndarray, mask: np.ndarray | None, n: int = 400
) -> tuple[np.ndarray, int, int] | None:
    """Similarity a -> b from tracked corners: (3x3, inliers, tracked) or None."""
    pts = cv2.goodFeaturesToTrack(a, maxCorners=n, qualityLevel=0.01, minDistance=8, mask=mask)
    if pts is None or len(pts) < 12:
        return None
    nxt, status, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, **LK)
    if nxt is None:
        return None
    good = status.reshape(-1) == 1
    fit = similarity(pts[good], nxt[good])
    if fit is None:
        return None
    return fit[0], fit[1], int(good.sum())


@dataclass
class Stabilised:
    m: np.ndarray  # N x 3 x 3, frame -> canvas
    canvas: tuple[int, int]  # (width, height)
    first: np.ndarray  # first-seen value of every canvas pixel (uint8)
    seen: np.ndarray  # canvas pixels ever covered (bool)
    chain_inliers: np.ndarray  # per frame; 0 = frame-to-frame estimate failed
    anchor_inliers: np.ndarray  # per frame; 0 = no anchor correction applied
    correction_px: np.ndarray  # size of the anchor correction, px


def stabilise(
    frames: list[np.ndarray], canvas_mult: float = 3.0, alpha: float = 0.04
) -> Stabilised:
    h, w = frames[0].shape
    cw, ch = round(w * canvas_mult), round(h * canvas_mult)
    m = np.eye(3)
    m[0, 2], m[1, 2] = (cw - w) / 2, (ch - h) / 2
    anchor = np.zeros((ch, cw), np.float32)
    valid = np.zeros((ch, cw), bool)
    first = np.zeros((ch, cw), np.uint8)
    ones = np.full((h, w), 255, np.uint8)
    out = np.zeros((len(frames), 3, 3))
    ci = np.zeros(len(frames), int)
    ai = np.zeros(len(frames), int)
    corr = np.zeros(len(frames))
    kernel = np.ones((9, 9), np.uint8)
    prev: np.ndarray | None = None
    for i, cur in enumerate(frames):
        if prev is not None:
            ff = track(prev, cur, None)
            if ff is not None and ff[1] >= 20:
                m = m @ np.linalg.inv(ff[0])
                ci[i] = ff[1]
        warp = cv2.warpAffine(cur, m[:2], (cw, ch), flags=cv2.INTER_LINEAR)
        cover = cv2.warpAffine(ones, m[:2], (cw, ch), flags=cv2.INTER_NEAREST) > 0
        if i > 0:
            both = (cv2.erode((cover & valid).astype(np.uint8), kernel) > 0).astype(np.uint8)
            fit = track(anchor.astype(np.uint8), warp, both * 255, n=600)
            if fit is not None and fit[1] >= 40 and fit[1] >= 0.3 * fit[2]:
                c = fit[0]
                centre = m @ np.array([w / 2, h / 2, 1.0])
                shift = float(np.linalg.norm((c @ centre)[:2] - centre[:2]))
                if shift < 0.05 * w:
                    m = np.linalg.inv(c) @ m
                    ai[i], corr[i] = fit[1], shift
                    warp = cv2.warpAffine(cur, m[:2], (cw, ch), flags=cv2.INTER_LINEAR)
                    cover = cv2.warpAffine(ones, m[:2], (cw, ch), flags=cv2.INTER_NEAREST) > 0
        new = cover & ~valid
        anchor[new] = warp[new]
        first[new] = warp[new]
        old = cover & valid
        anchor[old] += alpha * (warp[old].astype(np.float32) - anchor[old])
        valid |= cover
        out[i] = m
        prev = cur
    return Stabilised(out, (cw, ch), first, valid, ci, ai, corr)
