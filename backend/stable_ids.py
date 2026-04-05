"""
Stable player IDs: Hungarian assignment with IoU + foot distance (not greedy).

ByteTrack IDs swap after occlusion; we match each frame's person boxes to
persistent slots so labels stay consistent when geometry allows.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

BALL_STABLE_ID = 0
PLAYER_ID_START = 1

LARGE = 1e6
# Prefer matching an existing slot over spawning when cost is below this
BIRTH_COST = 0.82


def _feet_center(xyxy: List[float]) -> Tuple[float, float]:
    x1, y1, x2, y2 = xyxy
    return (0.5 * (x1 + x2), float(y2))


def _bbox_center(xyxy: List[float]) -> Tuple[float, float]:
    x1, y1, x2, y2 = xyxy
    return (0.5 * (x1 + x2), 0.5 * (y1 + y2))


def _diag(xyxy: List[float]) -> float:
    x1, y1, x2, y2 = xyxy
    return float(np.hypot(x2 - x1, y2 - y1))


def _iou_xyxy(a: List[float], b: List[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    x1 = max(ax1, bx1)
    y1 = max(ay1, by1)
    x2 = min(ax2, bx2)
    y2 = min(ay2, by2)
    iw = max(0.0, x2 - x1)
    ih = max(0.0, y2 - y1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    aa = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    bb = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = aa + bb - inter
    return float(inter / union) if union > 0 else 0.0


@dataclass
class _PlayerSlot:
    stable_id: int
    last_xyxy: List[float]
    last_feet: Tuple[float, float]
    missed: int = 0


class PlayerIdStabilizer:
    def __init__(
        self,
        max_miss: int = 45,
        iou_weight: float = 0.5,
        dist_weight: float = 0.5,
    ) -> None:
        self._slots: List[_PlayerSlot] = []
        self._next_id = PLAYER_ID_START
        self.max_miss = max_miss
        self.iou_weight = iou_weight
        self.dist_weight = dist_weight

    def _gate_px(self, xyxy: List[float]) -> float:
        return float(np.clip(0.55 * _diag(xyxy), 70.0, 320.0))

    def _match_cost(self, det: Dict[str, Any], slot: _PlayerSlot) -> float:
        xyxy = det["xyxy"]
        feet = _feet_center(xyxy)
        gate = self._gate_px(xyxy)
        d = float(np.hypot(feet[0] - slot.last_feet[0], feet[1] - slot.last_feet[1]))
        if d > gate:
            return LARGE
        iou = _iou_xyxy(xyxy, slot.last_xyxy)
        iou_loss = 1.0 - iou
        dist_loss = min(1.0, d / max(gate, 1e-6))
        return self.iou_weight * iou_loss + self.dist_weight * dist_loss

    def update(self, persons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not persons:
            for s in self._slots:
                s.missed += 1
            self._slots = [s for s in self._slots if s.missed <= self.max_miss * 2]
            return []

        active_idx = [j for j, s in enumerate(self._slots) if s.missed <= self.max_miss]
        N = len(persons)
        S = len(active_idx)

        # cost matrix: N rows (detections) x (S + N) cols (slots + birth columns)
        cols = S + N
        cost = np.full((N, cols), LARGE, dtype=np.float64)
        for i, p in enumerate(persons):
            for j_local, j_slot in enumerate(active_idx):
                cost[i, j_local] = self._match_cost(p, self._slots[j_slot])
            cost[i, S + i] = BIRTH_COST

        row_ind, col_ind = linear_sum_assignment(cost)

        slot_assigned: Dict[int, int] = {}  # global slot index -> det row
        det_to_slot_global: Dict[int, int] = {}  # det row -> global slot index

        for r, c in zip(row_ind, col_ind):
            if c < S:
                j_global = active_idx[c]
                if cost[r, c] < BIRTH_COST:
                    det_to_slot_global[r] = j_global
                    slot_assigned[j_global] = r

        out: List[Dict[str, Any]] = []
        for i, p in enumerate(persons):
            raw = dict(p)
            raw["track_id"] = int(p.get("id", -1))

            if i in det_to_slot_global:
                j = det_to_slot_global[i]
                slot = self._slots[j]
                slot.last_xyxy = list(p["xyxy"])
                slot.last_feet = _feet_center(p["xyxy"])
                slot.missed = 0
                raw["stable_id"] = slot.stable_id
            else:
                sid = self._next_id
                self._next_id += 1
                self._slots.append(
                    _PlayerSlot(
                        stable_id=sid,
                        last_xyxy=list(p["xyxy"]),
                        last_feet=_feet_center(p["xyxy"]),
                        missed=0,
                    )
                )
                raw["stable_id"] = sid

            out.append(raw)

        for j, slot in enumerate(self._slots):
            if j in active_idx and j not in slot_assigned:
                slot.missed += 1

        self._slots = [s for s in self._slots if s.missed <= self.max_miss * 2]
        return out


class BallIdStabilizer:
    """Single logical ball: confidence + proximity to last frame."""

    def __init__(self, max_jump_frac: float = 0.35) -> None:
        self._last_center: Optional[Tuple[float, float]] = None
        self._last_xyxy: Optional[List[float]] = None
        self.max_jump_frac = max_jump_frac

    def update(self, balls: List[Dict[str, Any]], frame_w: int, frame_h: int) -> Optional[Dict[str, Any]]:
        if not balls:
            return None
        diag = float(np.hypot(frame_w, frame_h))
        max_jump = self.max_jump_frac * diag

        def dist_to_last(b: Dict[str, Any]) -> float:
            c = _bbox_center(b["xyxy"])
            return float(np.hypot(c[0] - self._last_center[0], c[1] - self._last_center[1]))

        if self._last_center is None:
            best = max(balls, key=lambda b: b["conf"])
        else:
            closest = min(balls, key=dist_to_last)
            if dist_to_last(closest) <= max_jump:
                best = closest
            else:
                best = max(balls, key=lambda b: b["conf"])

        c = _bbox_center(best["xyxy"])
        self._last_center = c
        self._last_xyxy = best["xyxy"]
        out = dict(best)
        out["track_id"] = int(best.get("id", -1))
        out["stable_id"] = BALL_STABLE_ID
        return out
