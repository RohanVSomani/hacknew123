"""
trajectory.py — Trajectory Rendering + Side View (Fixed)
----------------------------------------------------------
ROOT CAUSE of broken trajectories:
  1. Raw pixel positions plotted → jagged, noisy lines
  2. Speed normalization done globally (all-time max) → all lines green
  3. Side view used wrong time variable (didn't reset per kick)
  4. Projectile parabola drawn as single curve, not incrementally

FIXES:
  1. Savitzky-Golay smoothing on trajectory points
  2. Per-window speed normalization (rolling 30-frame window)
  3. Side view: bbox-area-change as height proxy (reliable from 2D video)
  4. Speed color uses dynamic percentile normalization (p10–p90)
"""

import cv2
import numpy as np
from collections import deque
from typing import Dict, List, Tuple, Optional
from scipy.signal import savgol_filter   # pip install scipy

from homography import VIEW_W, VIEW_H, draw_pitch_canvas, SCALE, PITCH_LENGTH_M

# ─────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────

TRAIL_LENGTH   = 60        # frames of trail to keep per object
SMOOTH_WINDOW  = 9         # Savitzky-Golay window (must be odd, >= poly+1)
SMOOTH_POLY    = 3         # polynomial order

# Side-view canvas
SV_W = 900
SV_H = 400
SV_PAD_X = 60
SV_PAD_Y = 40

# Speed color thresholds (m/s) — tune to your clip's speed range
SPEED_SLOW_MS   = 2.0
SPEED_MEDIUM_MS = 6.0
SPEED_FAST_MS   = 12.0


# ─────────────────────────────────────────────────
# TrajectoryStore — rolling buffer per track ID
# ─────────────────────────────────────────────────

class TrajectoryStore:
    """
    Maintains per-ID rolling position history.
    Stores both image-space and eagle-view-space positions.
    """

    def __init__(self, max_len: int = TRAIL_LENGTH):
        self.max_len = max_len
        # player_id → deque of (image_x, image_y, eagle_x, eagle_y, speed_ms)
        self._data: Dict[int, deque] = {}
        # ball → deque of (image_x, image_y, eagle_x, eagle_y, speed_ms, bbox_area)
        self._ball: deque = deque(maxlen=max_len)

    def add_player(self, pid: int, ix: int, iy: int,
                   ex: int, ey: int, speed_ms: float):
        if pid not in self._data:
            self._data[pid] = deque(maxlen=self.max_len)
        self._data[pid].append((ix, iy, ex, ey, speed_ms))

    def add_ball(self, ix: int, iy: int, ex: int, ey: int,
                 speed_ms: float, bbox_area: int):
        self._ball.append((ix, iy, ex, ey, speed_ms, bbox_area))

    def get_player_trail(self, pid: int) -> List[Tuple]:
        return list(self._data.get(pid, []))

    def get_ball_trail(self) -> List[Tuple]:
        return list(self._ball)

    def all_player_ids(self) -> List[int]:
        return list(self._data.keys())


# ─────────────────────────────────────────────────
# Speed → Color mapping
# ─────────────────────────────────────────────────

def speed_to_color(speed_ms: float,
                   p10: float = SPEED_SLOW_MS,
                   p90: float = SPEED_FAST_MS) -> Tuple[int, int, int]:
    """
    Map speed (m/s) to BGR color:
      slow   → green  (0,200,0)
      medium → yellow (0,200,200)
      fast   → red    (0,0,255)
    Uses a soft gradient rather than hard thresholds.
    """
    t = (speed_ms - p10) / max(p90 - p10, 1e-3)
    t = float(np.clip(t, 0.0, 1.0))

    if t < 0.5:
        # green → yellow
        r = int(255 * t * 2)
        g = 200
        b = 0
    else:
        # yellow → red
        r = 200
        g = int(200 * (1 - (t - 0.5) * 2))
        b = 0

    return (b, g, r)   # BGR


# ─────────────────────────────────────────────────
# Smooth trajectory
# ─────────────────────────────────────────────────

def smooth_points(pts: List[Tuple[int, int]],
                  window: int = SMOOTH_WINDOW,
                  poly: int = SMOOTH_POLY) -> List[Tuple[int, int]]:
    """
    Apply Savitzky-Golay filter to a list of (x, y) points.
    Returns smoothed list. Falls back to original if too short.
    """
    if len(pts) < window:
        return pts
    xs = np.array([p[0] for p in pts], dtype=float)
    ys = np.array([p[1] for p in pts], dtype=float)
    # window must be odd and <= len
    w = min(window, len(pts) if len(pts) % 2 == 1 else len(pts) - 1)
    w = max(w, poly + 1)
    if w % 2 == 0:
        w -= 1
    if w < 3:
        return pts
    xs_s = savgol_filter(xs, w, poly)
    ys_s = savgol_filter(ys, w, poly)
    return [(int(x), int(y)) for x, y in zip(xs_s, ys_s)]


# ─────────────────────────────────────────────────
# Eagle View Renderer
# ─────────────────────────────────────────────────

def render_eagle_view(store: TrajectoryStore,
                      player_colors: Dict[int, Tuple[int, int, int]],
                      current_players: List[dict],
                      current_ball: Optional[dict]) -> np.ndarray:
    """
    Render the top-down eagle view frame.

    Draws:
      - Pitch canvas (white lines on green)
      - Smoothed player trajectories (color by ID, speed-tinted)
      - Current player dots (labeled)
      - Ball trajectory (yellow, speed-tinted)
      - Current ball dot
    """
    canvas = draw_pitch_canvas()

    # --- Player trails ---
    for pid in store.all_player_ids():
        trail = store.get_player_trail(pid)
        if len(trail) < 2:
            continue

        # Extract eagle-view positions and speeds
        pts  = [(t[2], t[3]) for t in trail]
        spds = [t[4] for t in trail]

        # Dynamic speed normalization using this trail's range
        spd_arr = np.array(spds)
        p10 = float(np.percentile(spd_arr, 10))
        p90 = float(np.percentile(spd_arr, 90))

        # Smooth positions
        smoothed = smooth_points(pts)

        # Draw speed-colored segments
        base_color = player_colors.get(pid, (0, 255, 255))
        for i in range(1, len(smoothed)):
            color = speed_to_color(spds[i], p10, p90)
            # Blend with player's base color for identity
            blended = tuple(int(0.4 * c + 0.6 * s)
                            for c, s in zip(base_color, color))
            cv2.line(canvas, smoothed[i - 1], smoothed[i], blended, 2)

    # --- Ball trail ---
    ball_trail = store.get_ball_trail()
    if len(ball_trail) >= 2:
        ball_pts  = [(t[2], t[3]) for t in ball_trail]
        ball_spds = [t[4] for t in ball_trail]
        spd_arr   = np.array(ball_spds)
        p10 = float(np.percentile(spd_arr, 10))
        p90 = float(np.percentile(spd_arr, 90))

        smoothed_ball = smooth_points(ball_pts)
        for i in range(1, len(smoothed_ball)):
            color = speed_to_color(ball_spds[i], p10, p90)
            cv2.line(canvas, smoothed_ball[i - 1], smoothed_ball[i], color, 2)

    # --- Current player dots ---
    for p in current_players:
        pid = p.get("id")
        if pid is None:
            continue
        ex, ey = p.get("eagle_x", -1), p.get("eagle_y", -1)
        if ex < 0 or ey < 0:
            continue
        color = player_colors.get(pid, (0, 255, 255))
        cv2.circle(canvas, (ex, ey), 7, color, -1)
        cv2.circle(canvas, (ex, ey), 7, (255, 255, 255), 1)
        cv2.putText(canvas, str(pid), (ex + 8, ey - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1)

    # --- Current ball dot ---
    if current_ball and current_ball.get("eagle_x") is not None:
        bx, by = current_ball["eagle_x"], current_ball["eagle_y"]
        cv2.circle(canvas, (bx, by), 8, (0, 215, 255), -1)
        cv2.circle(canvas, (bx, by), 8, (255, 255, 255), 2)

    return canvas


# ─────────────────────────────────────────────────



# ─────────────────────────────────────────────────
# Image Space View Renderer (Replaces Eagle View)
# ─────────────────────────────────────────────────

def render_image_space_view(frame: np.ndarray,
                            store: TrajectoryStore,
                            player_colors: Dict[int, Tuple[int, int, int]],
                            current_players: list,
                            current_ball: dict,
                            nets: list = None,
                            mapper=None) -> np.ndarray:
    """
    Render ONLY the ball trajectory and player symbols on the real video frame.
    """
    canvas = frame.copy()

    # --- Current player dots (Symbols with labels) ---
    for p in current_players:
        pid = p.get("id")
        if pid is None:
            continue
        # Bottom center is usually precise, or center of bounding box
        px_cx, px_cy = p.get("cx", 0), p.get("cy", 0)
        
        color = player_colors.get(pid, (0, 255, 255))
        
        # Draw a symbol (e.g., triangle or circle)
        cv2.circle(canvas, (px_cx, px_cy), 7, color, -1)
        cv2.circle(canvas, (px_cx, px_cy), 8, (255, 255, 255), 1)
        
        # Label with ID
        cv2.putText(canvas, f"P{pid}", (px_cx + 8, px_cy - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)

    # --- Soccer Nets / Goals ---
    if nets:
        for net in nets:
            nx1, ny1, nx2, ny2 = net.get("bbox", [0, 0, 0, 0])
            # Draw semi-transparent background for the net
            overlay = canvas.copy()
            cv2.rectangle(overlay, (nx1, ny1), (nx2, ny2), (255, 255, 255), -1)
            cv2.addWeighted(overlay, 0.1, canvas, 0.9, 0, canvas)
            # Draw border
            cv2.rectangle(canvas, (nx1, ny1), (nx2, ny2), (200, 200, 200), 2)
            cv2.putText(canvas, "GOAL", (nx1, ny1 - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 2)

    # --- Ball trail ---
    full_ball_trail = store.get_ball_trail()
    # "instead do for 15 frame"
    ball_trail = full_ball_trail[-15:]
    
    if len(ball_trail) >= 2:
        ball_pts = []
        for t in ball_trail:
            if mapper is not None and getattr(mapper, 'H', None) is not None:
                # t[2], t[3] are eagle x, y. Reproject them onto current frame space.
                ix, iy = mapper.inverse_project(t[2], t[3])
                ball_pts.append((ix, iy))
            else:
                ball_pts.append((t[0], t[1]))
                
        ball_spds = [t[4] for t in ball_trail]
        
        spd_arr = np.array(ball_spds)
        p10 = float(np.percentile(spd_arr, 10))
        p90 = float(np.percentile(spd_arr, 90))

        # Check for false lines (if pixel distance > 150, it's likely a false detection jump)
        for i in range(1, len(ball_pts)):
            p1 = ball_pts[i-1]
            p2 = ball_pts[i]
            dist = np.hypot(p2[0] - p1[0], p2[1] - p1[1])
            if dist < 150:
                color = speed_to_color(ball_spds[i], p10, p90)
                cv2.line(canvas, p1, p2, color, 16)
                cv2.line(canvas, p1, p2, (255, 255, 255), 4)
            
    # Mark current ball position
    if current_ball:
        bcx, bcy = current_ball.get("cx"), current_ball.get("cy")
        if bcx is not None and bcy is not None:
            cv2.circle(canvas, (bcx, bcy), 8, (0, 215, 255), -1)
            cv2.circle(canvas, (bcx, bcy), 9, (255, 255, 255), 2)

    return canvas

