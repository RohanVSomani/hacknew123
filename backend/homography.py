
import cv2
import numpy as np
PITCH_LENGTH_M = 105
PITCH_WIDTH_M = 68
PITCH_LENGTH = 105
PITCH_WIDTH = 68
SCALE = 8

VIEW_W = int(PITCH_LENGTH * SCALE)
VIEW_H = int(PITCH_WIDTH * SCALE)

class HomographyMapper:
    def __init__(self):
        self.H = None
        self.history = []
        self.max_history = 6

    def update_homography(self, frame):
        lines = self._detect_lines(frame)

        if lines is None:
            return

        corners = self._get_corners(lines)

        if corners is None:
            return

        dst = np.array([
            [0, 0],
            [VIEW_W, 0],
            [VIEW_W, VIEW_H],
            [0, VIEW_H]
        ], dtype=np.float32)

        H, _ = cv2.findHomography(corners, dst, cv2.RANSAC, 5.0)

        if H is not None:
            self.history.append(H)
            if len(self.history) > self.max_history:
                self.history.pop(0)

            self.H = np.mean(self.history, axis=0)

    def project(self, x, y):
        if self.H is None:
            return int(x), int(y)

        pt = np.array([[[x, y]]], dtype=np.float32)
        proj = cv2.perspectiveTransform(pt, self.H)[0][0]

        ex = int(np.clip(proj[0], 0, VIEW_W))
        ey = int(np.clip(proj[1], 0, VIEW_H))

        return ex, ey

    def inverse_project(self, ex, ey):
        if self.H is None:
            return int(ex), int(ey)
            
        try:
            H_inv = np.linalg.inv(self.H)
        except np.linalg.LinAlgError:
            return int(ex), int(ey)

        pt = np.array([[[ex, ey]]], dtype=np.float32)
        proj = cv2.perspectiveTransform(pt, H_inv)[0][0]

        return int(proj[0]), int(proj[1])

    def _detect_lines(self, frame):
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

        green = cv2.inRange(hsv, (35, 40, 40), (85, 255, 255))
        white = cv2.inRange(hsv, (0, 0, 200), (180, 50, 255))

        mask = cv2.bitwise_and(white, green)

        edges = cv2.Canny(mask, 50, 150)

        lines = cv2.HoughLinesP(
            edges,
            1,
            np.pi/180,
            threshold=80,
            minLineLength=100,
            maxLineGap=20
        )

        return lines

    def _get_corners(self, lines):
        pts = []

        for l in lines:
            x1, y1, x2, y2 = l[0]
            pts.append((x1, y1))
            pts.append((x2, y2))

        pts = np.array(pts)

        if len(pts) < 4:
            return None

        tl = pts[np.argmin(pts[:,0] + pts[:,1])]
        br = pts[np.argmax(pts[:,0] + pts[:,1])]
        tr = pts[np.argmin(pts[:,0] - pts[:,1])]
        bl = pts[np.argmax(pts[:,0] - pts[:,1])]

        return np.array([tl, tr, br, bl], dtype=np.float32)


def draw_pitch_canvas():
    canvas = np.zeros((VIEW_H, VIEW_W, 3), dtype=np.uint8)
    canvas[:] = (30, 100, 30)

    cv2.rectangle(canvas, (0, 0), (VIEW_W-1, VIEW_H-1), (255,255,255), 2)
    cv2.line(canvas, (VIEW_W//2, 0), (VIEW_W//2, VIEW_H), (255,255,255), 2)

    return canvas
