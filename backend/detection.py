"""
detection.py — YOLOv8 ONNX Detection (No PyTorch)
---------------------------------------------------
Uses onnxruntime for inference — NO torch dependency.

The ONNX model is exported once on first run (requires ultralytics installed
with the lightweight CPU-only build, OR you can export separately and copy
the .onnx file).

If you already have yolov8s.onnx in the backend dir, it's used directly.
Export command (run once, from backend/):
    python -c "from ultralytics import YOLO; YOLO('yolov8s.pt').export(format='onnx', imgsz=640)"

COCO class IDs:
  person      → 0
  sports ball → 32
"""

import cv2
import numpy as np
import onnxruntime as ort
from pathlib import Path

# COCO class IDs (Standard) / Custom
PERSON_CLASS_ID = 0
BALL_CLASS_ID   = 32
# If using a custom model, define the class ID for the soccer net/goal post here
NET_CLASS_ID    = 33

# Per-class confidence thresholds
PERSON_CONF = 0.45
BALL_CONF   = 0.25
NET_CONF    = 0.35

# Input size expected by YOLOv8 ONNX
INFER_SIZE  = 640


# ── Model loader ──────────────────────────────────────────────────────────────

def load_model(weights: str = "yolov8s.pt") -> ort.InferenceSession:
    """
    Load a YOLOv8 ONNX model via onnxruntime.

    Priority:
      1. <weights_stem>.onnx  (e.g. yolov8s.onnx) — use directly
      2. <weights_stem>.pt    (e.g. yolov8s.pt)    — auto-export to ONNX via ultralytics
         (ultralytics is only needed for this one-time export step)

    After the .onnx file exists, ultralytics / torch are never imported again.
    """
    onnx_path = Path(weights).with_suffix(".onnx")

    if not onnx_path.exists():
        print(f"[detection] ONNX model not found at {onnx_path}. Exporting from {weights}…")
        _export_onnx(weights, str(onnx_path))

    print(f"[detection] Loading ONNX model: {onnx_path}")
    providers = _select_providers()
    sess = ort.InferenceSession(str(onnx_path), providers=providers)
    return sess


def _export_onnx(pt_path: str, onnx_out: str):
    """Export .pt → .onnx using ultralytics (one-time, then torch not needed)."""
    try:
        from ultralytics import YOLO          # type: ignore
        model = YOLO(pt_path)
        exported = model.export(format="onnx", imgsz=INFER_SIZE, dynamic=False,
                                simplify=True)
        # ultralytics puts the onnx next to the .pt — move if needed
        exported_path = Path(str(exported))
        if exported_path.exists() and str(exported_path) != onnx_out:
            import shutil
            shutil.move(str(exported_path), onnx_out)
        print(f"[detection] Exported ONNX → {onnx_out}")
    except ImportError:
        raise RuntimeError(
            "ultralytics not installed and no .onnx file found.\n"
            "Either:\n"
            "  pip install ultralytics   (one-time export)\n"
            "  OR copy yolov8s.onnx into the backend directory."
        )


def _select_providers():
    available = ort.get_available_providers()
    if "CUDAExecutionProvider" in available:
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


# ── Inference helpers ─────────────────────────────────────────────────────────

def _letterbox(img: np.ndarray, new_size: int = INFER_SIZE):
    """Resize with letterboxing to new_size × new_size, keeping aspect ratio."""
    h, w = img.shape[:2]
    scale = new_size / max(h, w)
    nh, nw = int(h * scale), int(w * scale)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((new_size, new_size, 3), 114, dtype=np.uint8)
    pad_top  = (new_size - nh) // 2
    pad_left = (new_size - nw) // 2
    canvas[pad_top:pad_top + nh, pad_left:pad_left + nw] = resized
    return canvas, scale, pad_left, pad_top


def _preprocess(img: np.ndarray):
    """BGR → float32 NCHW tensor, [0,1]."""
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    tensor = rgb.astype(np.float32) / 255.0
    tensor = tensor.transpose(2, 0, 1)[np.newaxis]   # HWC → CHW → NCHW
    return np.ascontiguousarray(tensor)


def _nms(boxes, scores, iou_thresh=0.45):
    """Pure-numpy NMS. boxes: (N,4) xyxy. Returns kept indices."""
    order = scores.argsort()[::-1]
    keep  = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        w   = np.maximum(0, xx2 - xx1)
        h   = np.maximum(0, yy2 - yy1)
        inter  = w * h
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_j = ((boxes[order[1:], 2] - boxes[order[1:], 0]) *
                  (boxes[order[1:], 3] - boxes[order[1:], 1]))
        iou    = inter / (area_i + area_j - inter + 1e-7)
        order  = order[1:][iou < iou_thresh]
    return keep


# ── Main detect function ──────────────────────────────────────────────────────

def detect_frame(model: ort.InferenceSession, frame: np.ndarray) -> dict:
    """
    Run inference on a single BGR frame.

    Returns:
    {
      "persons": [ {"id": None, "bbox": [x1,y1,x2,y2], "conf": float, "cx", "cy",
                    "height_px", "width_px"} ],
      "ball":    {"bbox": ..., "conf", "cx", "cy", "bbox_area", "width_px"} | None,
      "nets":    [ {"bbox": [x1,y1,x2,y2], "conf": float, "cx", "cy", "bottom_y"} ]
    }
    """
    h0, w0 = frame.shape[:2]
    lb, scale, pad_left, pad_top = _letterbox(frame, INFER_SIZE)
    tensor = _preprocess(lb)

    input_name  = model.get_inputs()[0].name
    output_name = model.get_outputs()[0].name
    raw = model.run([output_name], {input_name: tensor})[0]   # (1, 84, 8400)

    # YOLOv8 output layout: (batch, 4+num_classes, num_anchors)
    pred = raw[0]                   # (84, 8400)
    pred = pred.T                   # (8400, 84)

    boxes_cxcywh = pred[:, :4]
    class_scores = pred[:, 4:]      # (8400, 80)

    best_cls  = class_scores.argmax(axis=1)
    best_conf = class_scores.max(axis=1)

    # Filter to person, ball, and net classes with minimum conf
    mask = ((best_cls == PERSON_CLASS_ID) & (best_conf >= PERSON_CONF)) | \
           ((best_cls == BALL_CLASS_ID) & (best_conf >= BALL_CONF)) | \
           ((best_cls == NET_CLASS_ID) & (best_conf >= NET_CONF))

    boxes_cxcywh = boxes_cxcywh[mask]
    best_cls     = best_cls[mask]
    best_conf    = best_conf[mask]

    if len(boxes_cxcywh) == 0:
        return {"persons": [], "ball": None, "nets": []}

    # cx,cy,w,h → x1,y1,x2,y2 (still in letterboxed space)
    cx, cy, bw, bh = boxes_cxcywh[:, 0], boxes_cxcywh[:, 1], \
                     boxes_cxcywh[:, 2], boxes_cxcywh[:, 3]
    x1 = cx - bw / 2
    y1 = cy - bh / 2
    x2 = cx + bw / 2
    y2 = cy + bh / 2
    xyxy_lb = np.stack([x1, y1, x2, y2], axis=1)

    # Rescale from letterboxed space back to original frame coords
    xyxy_orig = _rescale_boxes(xyxy_lb, scale, pad_left, pad_top, w0, h0)

    persons = []
    nets    = []
    ball    = None
    best_ball_conf = 0.0

    for i in range(len(xyxy_orig)):
        cls  = int(best_cls[i])
        conf = float(best_conf[i])
        bx1, by1, bx2, by2 = map(int, xyxy_orig[i])
        # Clamp to frame
        bx1 = max(0, bx1); by1 = max(0, by1)
        bx2 = min(w0, bx2); by2 = min(h0, by2)
        if bx2 <= bx1 or by2 <= by1:
            continue
        bcx = (bx1 + bx2) // 2
        bcy = (by1 + by2) // 2

        if cls == PERSON_CLASS_ID and conf >= PERSON_CONF:
            persons.append({
                "id":        None,
                "bbox":      [bx1, by1, bx2, by2],
                "conf":      round(conf, 3),
                "cx":        bcx,
                "cy":        bcy,
                "height_px": by2 - by1,
                "width_px":  bx2 - bx1,
            })

        elif cls == BALL_CLASS_ID and conf >= (BALL_CONF if not ball else best_ball_conf):
            if conf > best_ball_conf:
                best_ball_conf = conf
                ball = {
                    "bbox":      [bx1, by1, bx2, by2],
                    "conf":      round(conf, 3),
                    "cx":        bcx,
                    "cy":        bcy,
                    "bbox_area": (bx2 - bx1) * (by2 - by1),
                    "width_px":  bx2 - bx1,
                }
                
        elif cls == NET_CLASS_ID and conf >= NET_CONF:
            nets.append({
                "bbox":      [bx1, by1, bx2, by2],
                "conf":      round(conf, 3),
                "cx":        bcx,
                "cy":        bcy,
                "bottom_y":  max(by1, by2)  # the ground contact point
            })

    # NMS on persons
    if len(persons) > 1:
        p_boxes  = np.array([p["bbox"] for p in persons], dtype=float)
        p_confs  = np.array([p["conf"] for p in persons], dtype=float)
        kept = _nms(p_boxes, p_confs, iou_thresh=0.45)
        persons = [persons[k] for k in kept]
        
    # NMS on nets (goalposts)
    if len(nets) > 1:
        n_boxes  = np.array([n["bbox"] for n in nets], dtype=float)
        n_confs  = np.array([n["conf"] for n in nets], dtype=float)
        kept = _nms(n_boxes, n_confs, iou_thresh=0.45)
        nets = [nets[k] for k in kept]

    return {"persons": persons, "ball": ball, "nets": nets}


def _rescale_boxes(xyxy_lb, scale, pad_left, pad_top, w0, h0):
    """Undo letterbox padding and scale back to original image coords."""
    xyxy = xyxy_lb.copy().astype(float)
    xyxy[:, 0] = (xyxy[:, 0] - pad_left) / scale
    xyxy[:, 1] = (xyxy[:, 1] - pad_top)  / scale
    xyxy[:, 2] = (xyxy[:, 2] - pad_left) / scale
    xyxy[:, 3] = (xyxy[:, 3] - pad_top)  / scale
    return xyxy


# ── Annotation ────────────────────────────────────────────────────────────────

def annotate_frame(frame: np.ndarray, detections: dict,
                   player_colors: dict = None) -> np.ndarray:
    """
    Draw bounding boxes on the frame.
    - Players: color by ID (or cyan default)
    - Ball:    gold circle
    """
    annotated = frame.copy()

    for p in detections.get("persons", []):
        pid = p.get("id")
        color = (0, 255, 255)          # cyan default
        if player_colors and pid in player_colors:
            color = player_colors[pid]

        x1, y1, x2, y2 = p["bbox"]
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        label = f"P{pid}" if pid is not None else "P?"
        cv2.putText(annotated, label, (x1, y1 - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

    ball = detections.get("ball")
    if ball:
        cx, cy = ball["cx"], ball["cy"]
        r = max(8, ball["width_px"] // 2)
        cv2.circle(annotated, (cx, cy), r, (0, 215, 255), 2)
        cv2.circle(annotated, (cx, cy), 3, (0, 215, 255), -1)
        cv2.putText(annotated, f"ball {ball['conf']:.2f}", (cx + r + 2, cy),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 215, 255), 1)

    # Draw soccer nets
    for net in detections.get("nets", []):
        nx1, ny1, nx2, ny2 = net["bbox"]
        cv2.rectangle(annotated, (nx1, ny1), (nx2, ny2), (255, 255, 255), 3)
        cv2.putText(annotated, f"NET {net['conf']:.2f}", (nx1, ny1 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        # Mark the base of the net mapping
        cv2.circle(annotated, (net["cx"], net["bottom_y"]), 6, (0, 0, 255), -1)

    return annotated
