"""
analytics.py — Stats Computation (Fixed)
-----------------------------------------
ROOT CAUSE of broken stats:
  1. Speed was in pixels/frame — never converted to m/s
  2. Distance was in pixels — never converted to meters
  3. Per-player stats accumulated only from CURRENT frame's detections
     (not across all frames), so most players showed 0 values
  4. JSON serialization failed on numpy types (int64, float32)

FIXES:
  1. PIXELS_PER_METER calibration from homography scale
  2. Cumulative stats accumulated across frames (not reset)
  3. Kick detection: ball speed spike > threshold = kick event
  4. Safe JSON serializer for numpy types
"""

import json
import math
import numpy as np
from typing import Dict, List, Optional, Any
from collections import defaultdict

from homography import SCALE   # pixels per meter on eagle view canvas

# ── Calibration ──────────────────────────────────────────────────────────────
# On the eagle-view canvas, SCALE px = 1 meter.
# Speed: eagle-view displacement (px/frame) ÷ SCALE × FPS = m/s
PIXELS_PER_METER = float(SCALE)   # = 8 by default

# Kick detection: ball speed > KICK_THRESHOLD m/s in a single frame
KICK_THRESHOLD_MS = 8.0


# ── Per-player accumulator ────────────────────────────────────────────────────

class PlayerStats:
    def __init__(self, pid: int):
        self.pid             = pid
        self.total_dist_m    = 0.0
        self.speeds_ms: List[float] = []
        self.positions: List[tuple]  = []   # (eagle_x, eagle_y)
        self.prev_eagle: Optional[tuple] = None

    def update(self, eagle_x: int, eagle_y: int, fps: float):
        self.positions.append((eagle_x, eagle_y))
        if self.prev_eagle is not None:
            dx = eagle_x - self.prev_eagle[0]
            dy = eagle_y - self.prev_eagle[1]
            dist_px = math.hypot(dx, dy)
            dist_m  = dist_px / PIXELS_PER_METER
            speed_ms = dist_m * fps
            self.total_dist_m += dist_m
            self.speeds_ms.append(speed_ms)
        self.prev_eagle = (eagle_x, eagle_y)

    def summary(self) -> dict:
        if not self.speeds_ms:
            return {
                "player_id": self.pid,
                "total_distance_m": round(self.total_dist_m, 2),
                "avg_speed_ms": 0.0,
                "max_speed_ms": 0.0,
                "avg_speed_kmh": 0.0,
                "max_speed_kmh": 0.0,
                "frames_tracked": len(self.positions),
            }
        avg = float(np.mean(self.speeds_ms))
        mx  = float(np.max(self.speeds_ms))
        return {
            "player_id":        self.pid,
            "total_distance_m": round(self.total_dist_m, 2),
            "avg_speed_ms":     round(avg, 2),
            "max_speed_ms":     round(mx,  2),
            "avg_speed_kmh":    round(avg * 3.6, 2),
            "max_speed_kmh":    round(mx  * 3.6, 2),
            "frames_tracked":   len(self.positions),
        }


# ── Ball accumulator ──────────────────────────────────────────────────────────

class BallStats:
    def __init__(self):
        self.total_dist_m   = 0.0
        self.speeds_ms: List[float] = []
        self.kick_events: List[dict] = []
        self.positions: List[tuple]  = []
        self.prev_eagle: Optional[tuple] = None
        self.prev_speed: float = 0.0
        self.frame_count   = 0
        self.heights_m: List[float] = []

    def update(self, eagle_x: int, eagle_y: int,
               height_m: float, fps: float, frame_idx: int):
        self.positions.append((eagle_x, eagle_y))
        self.heights_m.append(height_m)
        self.frame_count = frame_idx

        speed_ms = 0.0
        if self.prev_eagle is not None:
            dx = eagle_x - self.prev_eagle[0]
            dy = eagle_y - self.prev_eagle[1]
            dist_px  = math.hypot(dx, dy)
            dist_m   = dist_px / PIXELS_PER_METER
            speed_ms = dist_m * fps
            self.total_dist_m += dist_m
            self.speeds_ms.append(speed_ms)

            # Kick detection: sudden speed spike
            if (speed_ms > KICK_THRESHOLD_MS
                    and speed_ms > self.prev_speed * 2.5):
                angle_rad = math.atan2(-dy, dx)   # -dy because y increases downward
                angle_deg = math.degrees(angle_rad)
                self.kick_events.append({
                    "frame":        frame_idx,
                    "kick_speed_ms": round(speed_ms, 2),
                    "kick_speed_kmh": round(speed_ms * 3.6, 2),
                    "angle_deg":    round(angle_deg, 1),
                    "eagle_x":      eagle_x,
                    "eagle_y":      eagle_y,
                })

        self.prev_eagle  = (eagle_x, eagle_y)
        self.prev_speed  = speed_ms

    def summary(self) -> dict:
        if not self.speeds_ms:
            return {
                "total_distance_m": round(self.total_dist_m, 2),
                "avg_speed_ms": 0.0,
                "max_speed_ms": 0.0,
                "avg_speed_kmh": 0.0,
                "max_speed_kmh": 0.0,
                "max_height_m": 0.0,
                "avg_height_m": 0.0,
                "kick_events": [],
                "total_kicks": 0,
            }
        spds = np.array(self.speeds_ms)
        hgts = np.array(self.heights_m) if self.heights_m else np.array([0.0])
        return {
            "total_distance_m": round(self.total_dist_m, 2),
            "avg_speed_ms":     round(float(np.mean(spds)), 2),
            "max_speed_ms":     round(float(np.max(spds)),  2),
            "avg_speed_kmh":    round(float(np.mean(spds)) * 3.6, 2),
            "max_speed_kmh":    round(float(np.max(spds))  * 3.6, 2),
            "max_height_m":     round(float(np.max(hgts)),  2),
            "avg_height_m":     round(float(np.mean(hgts)), 2),
            "kick_events":      self.kick_events,
            "total_kicks":      len(self.kick_events),
        }


# ── Frame-level data store ─────────────────────────────────────────────────────

class AnalyticsEngine:
    """
    Central analytics accumulator. Call .update() each frame.
    Call .export() to get the full stats.json payload.
    """

    def __init__(self, fps: float = 25.0):
        self.fps             = fps
        self.frame_records: List[dict] = []
        self.player_stats: Dict[int, PlayerStats] = {}
        self.ball_stats      = BallStats()
        self.frame_idx       = 0

    def update(self, detections: dict, eagle_ball: Optional[dict] = None):
        """
        Call once per processed frame.
        detections: output of detection.py (with 'eagle_x', 'eagle_y' added)
        eagle_ball: dict with 'eagle_x', 'eagle_y', 'height_m'
        """
        record = {
            "frame":   self.frame_idx,
            "players": [],
            "ball":    None,
        }

        # Players
        for p in detections.get("persons", []):
            pid = p.get("id")
            ex  = p.get("eagle_x")
            ey  = p.get("eagle_y")
            if pid is None or ex is None or ey is None:
                continue

            if pid not in self.player_stats:
                self.player_stats[pid] = PlayerStats(pid)
            self.player_stats[pid].update(ex, ey, self.fps)

            record["players"].append({
                "id": int(pid),
                "x":  int(ex),
                "y":  int(ey),
            })

        # Ball
        if eagle_ball and eagle_ball.get("eagle_x") is not None:
            bx = eagle_ball["eagle_x"]
            by = eagle_ball["eagle_y"]
            h  = eagle_ball.get("height_m", 0.0)
            self.ball_stats.update(bx, by, h, self.fps, self.frame_idx)
            record["ball"] = {
                "x":        int(bx),
                "y":        int(by),
                "height_m": round(float(h), 2),
            }

        self.frame_records.append(record)
        self.frame_idx += 1

    def export(self) -> dict:
        """Build and return complete stats dict (JSON-safe)."""
        player_summaries = [
            ps.summary() for ps in self.player_stats.values()
        ]
        # Sort by total distance descending
        player_summaries.sort(key=lambda x: x["total_distance_m"], reverse=True)

        return {
            "meta": {
                "total_frames":    self.frame_idx,
                "fps":             self.fps,
                "duration_s":      round(self.frame_idx / self.fps, 2),
                "players_tracked": len(self.player_stats),
            },
            "ball":    self.ball_stats.summary(),
            "players": player_summaries,
            "frames":  self.frame_records,   # per-frame positional data
        }

    def save_json(self, path: str):
        data = self.export()
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=_json_safe)
        return path


def _json_safe(obj):
    """Convert numpy types to native Python for JSON serialization."""
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"Not JSON serializable: {type(obj)}")
