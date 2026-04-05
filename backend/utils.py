"""
utils.py — Shared Backend Utilities
-------------------------------------
Helpers used across the pipeline:
  - Frame iterator with skip + resize
  - Unique color generator for N player IDs
  - Video writer factory
  - Frame timestamp → readable string
  - OpenCV font drawing helper
"""

import cv2
import numpy as np
from typing import Generator, Tuple, Optional


# ── Frame iterator ─────────────────────────────────────────────────────────────

def iter_frames(
    cap: cv2.VideoCapture,
    skip: int = 1,
    resize_w: Optional[int] = None,
    max_frames: Optional[int] = None,
) -> Generator[Tuple[int, np.ndarray], None, None]:
    """
    Yield (frame_index, frame_bgr) from an open VideoCapture.

    Parameters:
        cap        — already-opened cv2.VideoCapture
        skip       — yield every Nth frame (1 = every frame)
        resize_w   — if set, resize to this width (maintaining aspect ratio)
        max_frames — stop after this many frames (None = all)

    Usage:
        for idx, frame in iter_frames(cap, skip=2, resize_w=960):
            ...
    """
    idx = 0
    yielded = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if idx % skip == 0:
            if resize_w is not None:
                h, w = frame.shape[:2]
                scale = resize_w / w
                new_h = int(h * scale)
                frame = cv2.resize(frame, (resize_w, new_h),
                                   interpolation=cv2.INTER_LINEAR)
            yield idx, frame
            yielded += 1
            if max_frames and yielded >= max_frames:
                break

        idx += 1


# ── Color generator ────────────────────────────────────────────────────────────

# Visually distinct BGR palette (15 colors, cycling)
_PALETTE_BGR = [
    (255,  80,  80),   # blue-ish red
    ( 80, 255,  80),   # green
    ( 80,  80, 255),   # red
    (255, 200,  80),   # cyan-yellow
    ( 80, 255, 200),   # green-cyan
    (200,  80, 255),   # violet
    (255, 140,  40),   # sky blue
    ( 40, 200, 255),   # orange
    (200, 255,  40),   # lime
    (255,  40, 200),   # magenta
    ( 40, 255, 140),   # mint
    (140,  40, 255),   # purple
    (255, 255,  80),   # pale cyan
    ( 80, 255, 255),   # pale yellow
    (255,  80, 255),   # pink
]


def id_to_color(player_id: int) -> Tuple[int, int, int]:
    """Return a consistent BGR color for a given integer player ID."""
    return _PALETTE_BGR[int(player_id) % len(_PALETTE_BGR)]


def build_color_map(player_ids) -> dict:
    """Build {player_id: bgr_color} for a collection of IDs."""
    return {pid: id_to_color(pid) for pid in player_ids}


# ── Video writer ───────────────────────────────────────────────────────────────

def make_video_writer(
    path: str,
    width: int,
    height: int,
    fps: float,
    codec: str = "mp4v",
) -> cv2.VideoWriter:
    """
    Create a cv2.VideoWriter.
    codec options:
      'mp4v' — MP4 (broadest compatibility)
      'avc1' — H.264 (smaller file, needs ffmpeg codec installed)
      'XVID' — AVI container
    """
    fourcc = cv2.VideoWriter_fourcc(*codec)
    writer = cv2.VideoWriter(path, fourcc, fps, (width, height))
    if not writer.isOpened():
        # Fallback codec
        fourcc = cv2.VideoWriter_fourcc(*"XVID")
        path   = path.replace(".mp4", ".avi")
        writer = cv2.VideoWriter(path, fourcc, fps, (width, height))
    return writer


# ── Overlay text ──────────────────────────────────────────────────────────────

def put_text(
    frame: np.ndarray,
    text: str,
    pos: Tuple[int, int],
    color: Tuple[int, int, int] = (255, 255, 255),
    scale: float = 0.55,
    thickness: int = 1,
    shadow: bool = True,
) -> np.ndarray:
    """
    Draw text on frame with optional drop shadow for readability.
    Returns the same frame (mutated in-place).
    """
    font = cv2.FONT_HERSHEY_SIMPLEX
    if shadow:
        # Dark shadow offset
        cv2.putText(frame, text, (pos[0] + 1, pos[1] + 1),
                    font, scale, (0, 0, 0), thickness + 1, cv2.LINE_AA)
    cv2.putText(frame, text, pos, font, scale, color, thickness, cv2.LINE_AA)
    return frame


def put_hud(
    frame: np.ndarray,
    frame_idx: int,
    fps: float,
    n_players: int,
    ball_detected: bool,
    ball_speed_ms: float = 0.0,
) -> np.ndarray:
    """
    Draw a small HUD overlay in the top-right corner of the frame.
    Shows: frame number, timestamp, player count, ball status.
    """
    h, w = frame.shape[:2]
    ts   = frame_idx / max(fps, 1)
    mins = int(ts // 60)
    secs = ts % 60

    lines = [
        f"F:{frame_idx:05d}  {mins:02d}:{secs:05.2f}",
        f"Players: {n_players}",
        f"Ball: {'ON' if ball_detected else 'off'}  {ball_speed_ms:.1f} m/s",
    ]

    x_base = w - 220
    y_base = 18
    for i, line in enumerate(lines):
        put_text(frame, line, (x_base, y_base + i * 18),
                 color=(180, 255, 180) if ball_detected else (160, 160, 160),
                 scale=0.42, shadow=True)

    return frame


# ── Timestamp helpers ─────────────────────────────────────────────────────────

def frame_to_timestamp(frame_idx: int, fps: float) -> str:
    """Convert frame index to 'MM:SS.cc' string."""
    t    = frame_idx / max(fps, 1)
    mins = int(t // 60)
    secs = t % 60
    return f"{mins:02d}:{secs:05.2f}"


# ── Geometry ──────────────────────────────────────────────────────────────────

def bbox_center(bbox) -> Tuple[int, int]:
    """Return (cx, cy) integer center of [x1, y1, x2, y2] bbox."""
    x1, y1, x2, y2 = bbox
    return (x1 + x2) // 2, (y1 + y2) // 2


def bbox_foot(bbox) -> Tuple[int, int]:
    """
    Return bottom-center of bbox — better than center for player
    ground-position projection (the feet touch the ground, not the torso).
    """
    x1, y1, x2, y2 = bbox
    return (x1 + x2) // 2, y2


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))
