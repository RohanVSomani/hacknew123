import cv2
from collections import deque
from homography import draw_pitch_canvas

class BirdViewRenderer:
    def __init__(self, trail_len=20):
        self.ball_trail = deque(maxlen=trail_len)

    def update(self, mapper, players, ball):
        canvas = draw_pitch_canvas()

        # ✅ If no players → return empty pitch
        if not players:
            self.ball_trail.clear()
            return canvas

        # ── Draw players (ONLY current positions) ──
        for p in players:
            foot_x = p["cx"]
            foot_y = p["cy"] + (p.get("h", 0) // 2)  # safe access

            ex, ey = mapper.project(foot_x, foot_y)

            pid = p.get("id", -1)
            color = p.get("color", (0, 255, 255))

            # circle
            cv2.circle(canvas, (ex, ey), 7, color, -1)

            # label
            cv2.putText(canvas, str(pid),
                        (ex + 5, ey - 5),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, color, 2)

        # ── Ball handling with fallback ──
        last_ball = None

        if ball:
            ex, ey = mapper.project(ball["cx"], ball["cy"])
            self.ball_trail.append((ex, ey))
            last_ball = (ex, ey)
        else:
            if self.ball_trail:
                last_ball = self.ball_trail[-1]

        # ── Draw ball trajectory ──
        for i in range(1, len(self.ball_trail)):
            cv2.line(canvas,
                     self.ball_trail[i - 1],
                     self.ball_trail[i],
                     (0, 0, 255), 2)

        # ── Draw current ball ──
        if last_ball:
            cv2.circle(canvas, last_ball, 6, (0, 140, 255), -1)

        return canvas