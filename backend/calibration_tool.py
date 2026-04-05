"""
calibration_tool.py — Manual Homography Corner Picker
-------------------------------------------------------
Run this ONCE on your input video to get the 4 pitch corner pixel
coordinates for your specific camera angle.

The auto-detection in homography.py works for clean broadcast footage,
but if it fails (you see a wrong/skewed eagle view), use this tool
to manually click the 4 corners.

Usage:
    python calibration_tool.py --video path/to/your/clip.mp4 [--frame 30]

Controls (in the window that opens):
    - Click 4 points clockwise from top-left:
        1st click → top-left corner of pitch
        2nd click → top-right corner of pitch
        3rd click → bottom-right corner of pitch
        4th click → bottom-left corner of pitch
    - Press R to reset and re-click
    - Press S to save coordinates and quit
    - Press Q to quit without saving

Output:
    Prints the Python snippet to paste into main.py's MANUAL_CORNERS variable.
"""

import cv2
import argparse
import numpy as np
import json
from pathlib import Path

# ── CLI ───────────────────────────────────────────────────────────────────────

parser = argparse.ArgumentParser()
parser.add_argument("--video",  required=True, help="Path to input video")
parser.add_argument("--frame",  type=int, default=30, help="Frame to use for calibration (default: 30)")
parser.add_argument("--output", default="corners.json", help="JSON file to save corners")
args = parser.parse_args()

# ── Load frame ───────────────────────────────────────────────────────────────

cap = cv2.VideoCapture(args.video)
cap.set(cv2.CAP_PROP_POS_FRAMES, args.frame)
ret, frame = cap.read()
cap.release()

if not ret:
    print(f"ERROR: Could not read frame {args.frame} from {args.video}")
    exit(1)

# Resize for display if too large
MAX_W = 1280
h, w  = frame.shape[:2]
if w > MAX_W:
    scale  = MAX_W / w
    frame  = cv2.resize(frame, (MAX_W, int(h * scale)))
    h, w   = frame.shape[:2]

# ── Click handler ─────────────────────────────────────────────────────────────

clicks  = []
labels  = ["1: Top-Left", "2: Top-Right", "3: Bottom-Right", "4: Bottom-Left"]
colors  = [
    (0,   255, 100),   # green
    (0,   200, 255),   # yellow
    (0,   100, 255),   # orange
    (0,    50, 255),   # red
]

def on_mouse(event, x, y, flags, param):
    if event == cv2.EVENT_LBUTTONDOWN and len(clicks) < 4:
        clicks.append((x, y))
        print(f"  ✓ Click {len(clicks)}: ({x}, {y})  ← {labels[len(clicks)-1]}")


cv2.namedWindow("Calibration", cv2.WINDOW_NORMAL)
cv2.setMouseCallback("Calibration", on_mouse)

print("\n" + "="*55)
print(" FOOTBALL PITCH CALIBRATION TOOL")
print("="*55)
print(" Click 4 pitch corners CLOCKWISE from TOP-LEFT:")
print("   1 → top-left  (far corner, left side)")
print("   2 → top-right (far corner, right side)")
print("   3 → bottom-right (near corner, right side)")
print("   4 → bottom-left  (near corner, left side)")
print()
print(" R = reset  |  S = save  |  Q = quit")
print("="*55 + "\n")

while True:
    display = frame.copy()

    # Instructions overlay
    cv2.putText(display, "Click 4 pitch corners (top-left first, clockwise)",
                (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 200), 2)
    cv2.putText(display, f"Clicks: {len(clicks)}/4  |  R=reset  S=save  Q=quit",
                (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1)

    # Draw clicks so far
    for i, (cx, cy) in enumerate(clicks):
        color = colors[i]
        cv2.circle(display, (cx, cy), 10, color, -1)
        cv2.circle(display, (cx, cy), 12, (255, 255, 255), 2)
        cv2.putText(display, labels[i], (cx + 14, cy + 5),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

    # Draw polygon when we have ≥ 3 clicks
    if len(clicks) >= 3:
        pts = np.array(clicks, np.int32).reshape(-1, 1, 2)
        cv2.polylines(display, [pts], isClosed=(len(clicks) == 4),
                      color=(255, 255, 100), thickness=2)

    cv2.imshow("Calibration", display)
    key = cv2.waitKey(20) & 0xFF

    if key == ord("r") or key == ord("R"):
        clicks.clear()
        print("  ↺ Reset — click again")

    elif key == ord("s") or key == ord("S"):
        if len(clicks) == 4:
            # Save to JSON
            data = {"corners": clicks, "frame": args.frame, "video": args.video}
            with open(args.output, "w") as f:
                json.dump(data, f, indent=2)
            print(f"\n✅ Saved to {args.output}")
            print("\n── Paste this into your main.py ──────────────────────")
            print("MANUAL_CORNERS = [")
            for p in clicks:
                print(f"    {list(p)},")
            print("]")
            print("─────────────────────────────────────────────────────\n")
            print("Then in main.py, after HomographyMapper() init, add:")
            print("  if not mapper.calibrate_from_frame(small):")
            print("      mapper.set_manual_corners(MANUAL_CORNERS)")
            print()
            break
        else:
            print(f"  ⚠ Need 4 clicks, have {len(clicks)}")

    elif key == ord("q") or key == ord("Q") or key == 27:
        print("  Quit without saving.")
        break

cv2.destroyAllWindows()
