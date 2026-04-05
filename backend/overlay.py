"""Draw stabilized boxes and labels on BGR frames (replaces result.plot())."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from utils import id_color


def draw_tracked_frame(
    img_bgr: np.ndarray,
    players: List[Dict[str, Any]],
    ball: Optional[Dict[str, Any]],
    *,
    line_thickness: int = 2,
) -> np.ndarray:
    out = img_bgr.copy()
    for p in players:
        x1, y1, x2, y2 = [int(round(v)) for v in p["xyxy"]]
        sid = int(p["stable_id"])
        col = id_color(sid)
        cv2.rectangle(out, (x1, y1), (x2, y2), col, line_thickness)
        label = str(sid)
        cv2.putText(
            out,
            label,
            (x1, max(18, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
    if ball is not None:
        x1, y1, x2, y2 = [int(round(v)) for v in ball["xyxy"]]
        col = (0, 165, 255)
        cv2.rectangle(out, (x1, y1), (x2, y2), col, line_thickness)
        cv2.putText(
            out,
            "ball",
            (x1, max(18, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            col,
            2,
            cv2.LINE_AA,
        )
    return out
