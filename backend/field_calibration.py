"""
Per-video field calibration: sample player feet from the actual upload to build
a custom image quadrilateral — not the fixed default trapezoid used as a generic prior.
"""
from __future__ import annotations

import os
from typing import List, Tuple

import cv2
import numpy as np

from homography import compute_homography, default_image_points, pitch_corner_points_meters


def sample_player_feet_uv(
    model,
    video_path: str,
    *,
    frame_w: int,
    frame_h: int,
    imgsz: int,
    max_samples: int = 600,
    max_frame_reads: int = 36,
) -> np.ndarray:
    """
    Run lightweight person detection on scattered frames; collect feet (u,v) in
    native video resolution coordinates.
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return np.zeros((0, 2), dtype=np.float32)

    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 120
    step = max(1, n_frames // max_frame_reads)
    feet: List[Tuple[float, float]] = []

    idx = 0
    reads = 0
    while reads < max_frame_reads and len(feet) < max_samples:
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(idx, n_frames - 1))
        ret, frame = cap.read()
        if not ret:
            break
        fh, fw = frame.shape[:2]
        scale_x = frame_w / max(fw, 1)
        scale_y = frame_h / max(fh, 1)
        # Predict on frame; boxes are in this frame's pixel space — scale to match track space if needed
        res = model.predict(frame, classes=[0], conf=0.22, verbose=False, imgsz=imgsz)[0]
        if res.boxes is None or len(res.boxes) == 0:
            idx += step
            reads += 1
            continue
        xyxy = res.boxes.xyxy.cpu().numpy()
        for row in xyxy:
            x1, y1, x2, y2 = row
            u = 0.5 * (x1 + x2) * scale_x
            v = float(y2) * scale_y
            u = float(np.clip(u, 0, frame_w - 1))
            v = float(np.clip(v, 0, frame_h - 1))
            feet.append((u, v))
        idx += step
        reads += 1

    cap.release()
    if not feet:
        return np.zeros((0, 2), dtype=np.float32)
    return np.array(feet, dtype=np.float32)


def build_image_quad_from_feet(width: int, height: int, feet_uv: np.ndarray) -> np.ndarray:
    """
    Build TL,TR,BR,BL image quadrilateral from feet distribution (per-upload).
    Falls back to default trapezoid if too few samples.
    """
    if feet_uv.shape[0] < 10:
        return default_image_points(width, height)

    u = feet_uv[:, 0]
    v = feet_uv[:, 1]
    u_lo, u_hi = np.percentile(u, [4, 96])
    v_lo, v_hi = np.percentile(v, [10, 94])
    margin_u = 0.05 * width
    margin_v = 0.05 * height
    u_lo = max(4.0, float(u_lo - margin_u))
    u_hi = min(float(width - 4), float(u_hi + margin_u))
    v_hi = min(float(height - 4), float(v_hi + margin_v))
    v_top = max(6.0, float(v_lo))
    cx = 0.5 * (u_lo + u_hi)
    span_bot = max(u_hi - u_lo, 40.0)
    half_top = min(span_bot * 0.28, (u_hi - u_lo) * 0.35)
    tl = (cx - half_top, v_top)
    tr = (cx + half_top, v_top)
    br = (u_hi, v_hi)
    bl = (u_lo, v_hi)
    return np.array([tl, tr, br, bl], dtype=np.float32)


def compute_homography_from_quad(
    image_shape: Tuple[int, int],
    img_pts: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Same as compute_homography but with explicit image quadrilateral."""
    h, w = image_shape[:2]
    pitch_pts = pitch_corner_points_meters()
    H, _ = cv2.findHomography(img_pts.astype(np.float32), pitch_pts, method=cv2.RANSAC)
    if H is None:
        H = np.eye(3, dtype=np.float64)
    return H.astype(np.float64), img_pts, pitch_pts


def calibrate_homography_for_video(
    model,
    video_path: str,
    frame_w: int,
    frame_h: int,
    imgsz: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    If user did not set HOMOGRAPHY_IMG_POINTS, derive quad from this clip's players.
    """
    if os.environ.get("HOMOGRAPHY_IMG_POINTS", "").strip():
        return compute_homography((frame_h, frame_w))

    uv = sample_player_feet_uv(
        model,
        video_path,
        frame_w=frame_w,
        frame_h=frame_h,
        imgsz=imgsz,
    )
    quad = build_image_quad_from_feet(frame_w, frame_h, uv)
    return compute_homography_from_quad((frame_h, frame_w), quad)
