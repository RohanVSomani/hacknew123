
from birdview import BirdViewRenderer
import os
import cv2
import uuid
import asyncio
import numpy as np
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, UploadFile, File, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from detection  import load_model, detect_frame, annotate_frame
from tracking   import PlayerTracker
from homography import HomographyMapper, VIEW_W, VIEW_H
from trajectory import TrajectoryStore, render_image_space_view

UPLOAD_DIR  = Path("uploads");  UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR  = Path("outputs");  OUTPUT_DIR.mkdir(exist_ok=True)
MODEL_PATH  = "yolov8s.pt"

FRAME_SKIP  = 1
RESIZE_FACTOR = 1.0

app = FastAPI(title="Football Analytics API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/outputs", StaticFiles(directory="outputs"), name="outputs")

_jobs: dict = {}

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/upload")
async def upload_video(background_tasks: BackgroundTasks,
                       file: UploadFile = File(...)):
    if not file.filename.lower().endswith((".mp4", ".avi", ".mov", ".mkv")):
        raise HTTPException(400, "Only video files are accepted.")

    job_id   = str(uuid.uuid4())
    in_path  = UPLOAD_DIR / f"{job_id}_{file.filename}"

    with open(in_path, "wb") as f:
        f.write(await file.read())

    _jobs[job_id] = {"status": "queued", "progress": 0, "results": None, "error": None}
    background_tasks.add_task(_process_video, job_id, str(in_path))

    return {"job_id": job_id}


@app.get("/progress/{job_id}")
async def progress_stream(job_id: str):
    if job_id not in _jobs:
        raise HTTPException(404, "Job not found")

    async def event_gen():
        while True:
            job = _jobs.get(job_id, {})
            if job.get("error"):
                yield f"data: {{\"status\": \"error\", \"message\": \"{job['error']}\"}}\n\n"
                break

            yield f"data: {{\"status\": \"{job['status']}\", \"progress\": {job['progress']}}}\n\n"

            if job["status"] == "done":
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/results/{job_id}")
async def get_results(job_id: str):
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404)
    if job["status"] != "done":
        raise HTTPException(409)
    return JSONResponse(job["results"])


@app.get("/video/{filename}")
async def serve_video(filename: str):
    path = OUTPUT_DIR / filename
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(str(path), media_type="video/mp4")


# ─────────────────────────────────────────────

def _process_video(job_id: str, in_path: str):
    try:
        _update_job(job_id, "loading", 0)

        cap = cv2.VideoCapture(in_path)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        src_fps      = cap.get(cv2.CAP_PROP_FPS) or 25.0
        src_w        = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        src_h        = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

        proc_w = int(src_w * RESIZE_FACTOR)
        proc_h = int(src_h * RESIZE_FACTOR)

        out_proc = _make_writer(OUTPUT_DIR / f"{job_id}_annotated.mp4", proc_w, proc_h, src_fps)
        out_eagle = _make_writer(OUTPUT_DIR / f"{job_id}_eagle.mp4", proc_w, proc_h, src_fps)

        model      = load_model(MODEL_PATH)
        tracker    = PlayerTracker()
        mapper     = HomographyMapper()
        traj_store = TrajectoryStore()

        frame_idx = 0

        while True:
            ret, frame = cap.read()
            if not ret:
                break

            frame_idx += 1
            if frame_idx % FRAME_SKIP != 0:
                continue

            small = cv2.resize(frame, (proc_w, proc_h))

            # 🔥 FIX: stable homography update
            mapper.update_homography(small)

            # Detection + tracking
            dets = detect_frame(model, small)
            dets = tracker.update(dets, frame_wh=(proc_w, proc_h))

            # ── Player projection (FOOT) ──
            for p in dets.get("persons", []):
                x1, y1, x2, y2 = p["bbox"]
                h = y2 - y1

                foot_x = p["cx"]
                foot_y = p["cy"] + (h // 2)

                ex, ey = mapper.project(foot_x, foot_y)
                p["eagle_x"] = ex
                p["eagle_y"] = ey

            # ── Ball projection (CENTER FIXED) ──
            eagle_ball = None
            ball = dets.get("ball")

            if ball:
                ex, ey = mapper.project(ball["cx"], ball["cy"])
                ball["eagle_x"] = ex
                ball["eagle_y"] = ey
                eagle_ball = ball

            # ── Speed + analytics ──
            _compute_speeds(traj_store, dets, eagle_ball, src_fps, FRAME_SKIP)
            
            if eagle_ball:
                eagle_ball["height_m"] = _estimate_height(traj_store.get_ball_trail())

            # ── Render ──
            ann = annotate_frame(small, dets, tracker.color_map)
            out_proc.write(ann)

            eagle_frame = render_image_space_view(
                small,
                traj_store,
                tracker.color_map,
                dets.get("persons", []),
                dets.get("ball"),
                [],
                mapper
            )
            out_eagle.write(eagle_frame)

        cap.release()
        out_proc.release()
        out_eagle.release()

        _update_job(job_id, "done", 100, results={
            "annotated_video": f"/outputs/{job_id}_annotated.mp4",
            "eagle_video": f"/outputs/{job_id}_eagle.mp4",
        })

    except Exception as e:
        import traceback
        _update_job(job_id, "error", 0, error=str(e))
        print(traceback.format_exc())


# ─────────────────────────────────────────────

def _update_job(job_id, status, progress, results=None, error=None):
    _jobs[job_id].update({
        "status": status,
        "progress": progress,
        "results": results,
        "error": error,
    })


def _make_writer(path, w, h, fps):
    # Use avc1 (H.264) for maximum browser compatibility
    return cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"avc1"), fps, (w, h))


def _compute_speeds(store, dets, eagle_ball, fps, skip):
    from homography import SCALE
    eff_fps = fps / skip

    for p in dets.get("persons", []):
        pid = p.get("id")
        ex  = p.get("eagle_x")
        ey  = p.get("eagle_y")
        if pid is None or ex is None:
            continue

        trail = store.get_player_trail(pid)
        speed = 0.0
        if trail:
            prev_ex, prev_ey = trail[-1][2], trail[-1][3]
            dist = np.hypot(ex - prev_ex, ey - prev_ey)
            speed = (dist / SCALE) * eff_fps

        store.add_player(pid, p["cx"], p["cy"], ex, ey, speed)

    if eagle_ball:
        ex = eagle_ball["eagle_x"]
        ey = eagle_ball["eagle_y"]

        trail = store.get_ball_trail()
        speed = 0.0
        if trail:
            prev_ex, prev_ey = trail[-1][2], trail[-1][3]
            dist = np.hypot(ex - prev_ex, ey - prev_ey)
            speed = (dist / SCALE) * eff_fps

        store.add_ball(eagle_ball["cx"], eagle_ball["cy"], ex, ey, speed, 100)


def _estimate_height(ball_trail):
    return 0.0
