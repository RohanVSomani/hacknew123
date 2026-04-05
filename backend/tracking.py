"""
tracking.py — ByteTrack-based Player Tracking (Fixed)
------------------------------------------------------
Uses supervision's ByteTrack wrapper (part of roboflow/supervision library).
ByteTrack outperforms DeepSORT for football because:
  - No re-ID feature extractor needed (faster)
  - Better under occlusion (players blocking each other)
  - Tracks low-confidence detections using a second association step

Installation:
  pip install supervision ultralytics

Key fix: stable track IDs across frames; resolves the "ID-swap corrupts stats" bug.
"""

import numpy as np
import supervision as sv
from typing import List, Dict, Tuple

class PlayerTracker:
    def __init__(self, track_thresh: float = 0.45,
                 track_buffer: int = 30,
                 match_thresh: float = 0.85):

        # ✅ FIX: ByteTracker → ByteTrack
        self.tracker = sv.ByteTrack(
            track_activation_threshold=track_thresh,
            lost_track_buffer=track_buffer,
            minimum_matching_threshold=match_thresh,
            minimum_consecutive_frames=1,
        )

        self._color_map: Dict[int, Tuple[int, int, int]] = {}
        self._color_palette = [
            (255, 80, 80), (80, 255, 80), (80, 80, 255),
            (255, 200, 80), (80, 255, 200), (200, 80, 255),
        ]
        self._color_idx = 0

    def _get_color(self, track_id: int):
        if track_id not in self._color_map:
            self._color_map[track_id] = self._color_palette[
                self._color_idx % len(self._color_palette)
            ]
            self._color_idx += 1
        return self._color_map[track_id]
    @property
    def color_map(self):
        return self._color_map
    def update(self, detections: dict, frame_wh):

        persons = detections.get("persons", [])
        if not persons:
            return detections

        xyxy = np.array([p["bbox"] for p in persons], dtype=float)
        conf = np.array([p["conf"] for p in persons], dtype=float)
        cls = np.zeros(len(persons), dtype=int)

        sv_dets = sv.Detections(
            xyxy=xyxy,
            confidence=conf,
            class_id=cls,
        )

        # ✅ ByteTrack update works same
        tracked = self.tracker.update_with_detections(sv_dets)

        tracked_ids = tracked.tracker_id
        tracked_xyxy = tracked.xyxy

        id_map = _match_by_iou(xyxy, tracked_xyxy, tracked_ids)

        for i, p in enumerate(persons):
            track_id = id_map.get(i)
            p["id"] = track_id

            if track_id is not None:
                p["color"] = self._get_color(track_id)
            else:
                p["color"] = (0, 255, 0)  # default color

        return detections
def _match_by_iou(src_xyxy: np.ndarray,
                  tracked_xyxy: np.ndarray,
                  tracked_ids: np.ndarray) -> Dict[int, int]:
    """
    Match each source detection to the closest tracked detection by IoU.
    Returns dict: {src_index → track_id}
    """
    if tracked_ids is None or len(tracked_ids) == 0:
        return {}

    id_map: Dict[int, int] = {}
    for ti, t_box in enumerate(tracked_xyxy):
        best_iou = 0.0
        best_si  = -1
        for si, s_box in enumerate(src_xyxy):
            iou = _iou(s_box, t_box)
            if iou > best_iou:
                best_iou = iou
                best_si  = si
        if best_si >= 0 and best_iou > 0.3:
            id_map[best_si] = int(tracked_ids[ti])

    return id_map


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    """Compute IoU between two [x1,y1,x2,y2] boxes."""
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter == 0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / (area_a + area_b - inter)
