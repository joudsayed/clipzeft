"""Finding the streamer's facecam automatically, so split clips work without drawing boxes.

How it works:
  1. Grab about a dozen small frames spread across the video.
  2. Find faces in each frame (OpenCV's YuNet detector; its small model ships in assets/models).
  3. Keep the face that sits in the same place in most frames: that's the facecam.
     A face that fills the middle of the frame is a full-camera stream, not a facecam,
     so those videos keep the centre crop.
  4. Grow the face box into the facecam box and snap its sides to the facecam's
     border (overlays have a frame or a hard edge against the gameplay).
  5. Gameplay is the middle of the frame, cut to fit the bottom panel.

Everything here is best effort: if OpenCV isn't installed or nothing is found, the
caller keeps its current layout.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from . import media

SAMPLE_W = 640              # frames are analysed at this width (fast, plenty for faces)
SAMPLES = 14
MIN_HIT_SHARE = 0.3         # the facecam face must show up in at least this share of frames
FULLCAM_FACE_W = 0.2        # a face wider than this share of the frame means a full-camera stream
SPLIT_MIN, SPLIT_MAX = 0.32, 0.45
OUT_W, OUT_H = 1080, 1920


def available() -> bool:
    try:
        import cv2
    except ImportError:
        return False
    return hasattr(cv2, "FaceDetectorYN") and MODEL.exists()


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------

def sample_times(duration: float, n: int = SAMPLES) -> list[float]:
    """Evenly spaced times, skipping the first and last 5% (intros, end screens)."""
    if duration <= 0:
        return [0.0]
    a, b = duration * 0.05, duration * 0.95
    if n == 1 or b <= a:
        return [duration / 2]
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def grab_frame(path: Path, t: float, sw: int, sh: int) -> np.ndarray | None:
    """One frame at time t as an RGB array SAMPLE_W wide."""
    h = int(round(SAMPLE_W * sh / sw / 2)) * 2
    cmd = [media.ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path),
           "-frames:v", "1", "-vf", f"scale={SAMPLE_W}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode != 0 or len(out.stdout) != SAMPLE_W * h * 3:
        return None
    return np.frombuffer(out.stdout, dtype=np.uint8).reshape(h, SAMPLE_W, 3)


# ---------------------------------------------------------------------------
# Faces
# ---------------------------------------------------------------------------

MODEL = Path(__file__).resolve().parent.parent / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
_DETECTOR = None


def _detector(w: int, h: int):
    """OpenCV's YuNet face detector (a 230 KB model shipped in assets/models)."""
    global _DETECTOR
    import cv2
    if _DETECTOR is None:
        _DETECTOR = cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.6, 0.3, 50)
    _DETECTOR.setInputSize((w, h))
    return _DETECTOR


def faces_in(frame: np.ndarray) -> list[tuple[float, float, float, float]]:
    """Face boxes (x, y, w, h) as fractions of the frame (BGR input)."""
    fh, fw = frame.shape[:2]
    _, found = _detector(fw, fh).detect(np.ascontiguousarray(frame))
    if found is None:
        return []
    out = []
    for row in found:
        x, y, w, h = (float(v) for v in row[:4])
        if w < 8 or h < 8:
            continue
        out.append((max(0.0, x / fw), max(0.0, y / fh), w / fw, h / fh))
    return out


def cluster_faces(per_frame: list[list[tuple]], radius: float = 0.07) -> list[dict]:
    """Group face boxes from many frames by position. Biggest group (most frames) first."""
    groups: list[dict] = []
    for fi, boxes in enumerate(per_frame):
        for b in boxes:
            cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
            for g in groups:
                if abs(g["cx"] - cx) < radius and abs(g["cy"] - cy) < radius:
                    g["boxes"].append(b)
                    g["frames"].add(fi)
                    n = len(g["boxes"])
                    g["cx"] += (cx - g["cx"]) / n
                    g["cy"] += (cy - g["cy"]) / n
                    break
            else:
                groups.append({"cx": cx, "cy": cy, "boxes": [b], "frames": {fi}})
    for g in groups:
        arr = np.array(g["boxes"])
        g["box"] = tuple(float(v) for v in np.median(arr, axis=0))
        g["hits"] = len(g["frames"])
    groups.sort(key=lambda g: (-g["hits"], -g["box"][2]))
    return groups


# ---------------------------------------------------------------------------
# Facecam box
# ---------------------------------------------------------------------------

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def estimate_cam_box(face: tuple[float, float, float, float], frame_aspect: float) -> tuple[float, float, float, float]:
    """A first guess at the facecam rectangle around a face (fractions of the frame).

    Webcam shots are usually a head-and-shoulders view: the face is roughly a third of
    the cam's width and sits a little above its middle.
    """
    fx, fy, fw, fh = face
    cx, cy = fx + fw / 2, fy + fh / 2
    w = fw * 3.0
    h = w * frame_aspect / (16 / 9)          # a 16:9 cam, in frame fractions
    h = max(h, fh * 2.6)
    x, y = cx - w / 2, cy - h * 0.45
    x, y = _clamp(x, 0.0, 1.0 - min(w, 1.0)), _clamp(y, 0.0, 1.0 - min(h, 1.0))
    return x, y, min(w, 1.0 - x), min(h, 1.0 - y)


def _edge_profiles(still: np.ndarray, motion: np.ndarray):
    """Edge strength per column (vertical lines) and per row (horizontal lines)."""
    s = still.astype(np.float32)
    gx = np.abs(np.diff(s, axis=1))
    gy = np.abs(np.diff(s, axis=0))
    m = motion.astype(np.float32)
    mx = np.abs(np.diff(m, axis=1))
    my = np.abs(np.diff(m, axis=0))
    return gx + mx, gy + my


def snap_box(box, still: np.ndarray, motion: np.ndarray, face, search: float = 0.6):
    """Move each side of the guessed box to the strongest straight edge nearby.

    `still` is the median frame (fixed overlay borders stand out, gameplay blurs away);
    `motion` is how much each pixel changes over time (the cam and the gameplay move
    differently, so their boundary shows even without a drawn border).
    A side within 4% of the frame's edge snaps to the edge.
    """
    hgt, wid = still.shape
    gx, gy = _edge_profiles(still, motion)
    x, y, w, h = box
    fx, fy, fw, fh = face
    x0, x1, y0, y1 = x * wid, (x + w) * wid, y * hgt, (y + h) * hgt
    rows = slice(int(max(0, y0)), int(min(hgt, y1)))
    cols = slice(int(max(0, x0)), int(min(wid - 1, x1)))

    def best_line(profile: np.ndarray, lo: float, hi: float, default: float, size: int):
        lo, hi = int(_clamp(lo, 0, size - 2)), int(_clamp(hi, 0, size - 2))
        if hi <= lo:
            return default, 0.0
        seg = profile[lo:hi + 1]
        k = int(np.argmax(seg))
        base = float(np.median(profile)) + 1e-3
        return float(lo + k + 1), float(seg[k] / base)

    col_strength = gx[rows, :].mean(axis=0) if rows.stop > rows.start else gx.mean(axis=0)
    row_strength = gy[:, cols].mean(axis=1) if cols.stop > cols.start else gy.mean(axis=1)
    sx, sy = search * w * wid, search * h * hgt
    face_l, face_r = fx * wid, (fx + fw) * wid
    face_t, face_b = fy * hgt, (fy + fh) * hgt

    found = {}
    for side, (prof, lo, hi, cur, size) in {
        "left": (col_strength, x0 - sx, min(x0 + sx, face_l - 2), x0, wid),
        "right": (col_strength, max(x1 - sx, face_r + 2), x1 + sx, x1, wid),
        "top": (row_strength, y0 - sy, min(y0 + sy, face_t - 2), y0, hgt),
        "bottom": (row_strength, max(y1 - sy, face_b + 2), y1 + sy, y1, hgt),
    }.items():
        found[side] = (*best_line(prof, lo, hi, cur, size), cur)
    # A real border is one of the strongest lines around the cam; a weaker line is usually
    # something inside the webcam picture (a collar, a chair), so it doesn't count.
    # Compare each side with the opposite one (rows and columns have different textures).
    pair = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
    snapped = {side: st >= max(3.0, 0.4 * max(st, found[pair[side]][1])) for side, (_, st, _) in found.items()}
    out = {side: (pos if snapped[side] else cur) for side, (pos, _, cur) in found.items()}

    # Sides close to the frame's edge belong on it (corner cams are flush with the frame). A side
    # with no clear line of its own goes to the frame's edge from further away.
    def near(side, _):
        return 0.04 if snapped[side] else 0.1

    if out["left"] < near("left", 0) * wid:
        out["left"] = 0.0
    if out["right"] > (1 - near("right", 0)) * wid:
        out["right"] = float(wid)
    if out["top"] < near("top", 0) * hgt:
        out["top"] = 0.0
    if out["bottom"] > (1 - near("bottom", 0)) * hgt:
        out["bottom"] = float(hgt)
    nx, ny = out["left"] / wid, out["top"] / hgt
    nw, nh = (out["right"] - out["left"]) / wid, (out["bottom"] - out["top"]) / hgt
    # never accept a snap that loses the face or makes a silly shape
    if nw < fw * 1.3 or nh < fh * 1.3 or nx > fx or ny > fy or nx + nw < fx + fw or ny + nh < fy + fh:
        return box
    return nx, ny, nw, nh


def split_for(cam_box, sw: int, sh: int) -> float:
    """Top-panel share that shows the facecam with little cropping (kept between 32% and 45%)."""
    _, _, w, h = cam_box
    aspect = (w * sw) / max(1.0, h * sh)
    return round(_clamp(OUT_W / aspect / OUT_H, SPLIT_MIN, SPLIT_MAX), 3)


def gameplay_box(split: float, sw: int, sh: int) -> dict:
    """The middle of the frame (where the action and crosshair are), cut to the bottom panel's shape."""
    panel_aspect = OUT_W / (OUT_H * (1 - split))
    w = _clamp(panel_aspect * sh / sw, 0.05, 1.0)
    return {"x": round((1 - w) / 2, 4), "y": 0.0, "w": round(w, 4), "h": 1.0}


def layout_from(face, cam_box, sw: int, sh: int) -> dict:
    split = split_for(cam_box, sw, sh)
    x, y, w, h = cam_box
    return {
        "kind": "split", "split": split,
        "facecam": {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)},
        "gameplay": gameplay_box(split, sw, sh),
    }


def analyse_frames(frames: list[np.ndarray], sw: int, sh: int) -> dict:
    """Decide from sample frames: {'found': 'facecam'|'fullcam'|'none', 'layout': {...}, ...}."""
    frames = [f for f in frames if f is not None]
    if not frames:
        return {"found": "none", "reason": "Couldn't read frames from the video."}
    per_frame = [faces_in(f) for f in frames]
    groups = cluster_faces(per_frame)
    need = max(2, int(np.ceil(len(frames) * MIN_HIT_SHARE)))
    steady = [g for g in groups if g["hits"] >= need]
    if not steady:
        return {"found": "none", "reason": "No face stays in one place, so there's no facecam to split out.",
                "frames": len(frames)}
    g = steady[0]
    face = g["box"]
    cx, cy = face[0] + face[2] / 2, face[1] + face[3] / 2
    if face[2] >= FULLCAM_FACE_W or (abs(cx - 0.5) < 0.15 and abs(cy - 0.5) < 0.2 and face[2] > 0.1):
        return {"found": "fullcam", "reason": "The streamer fills the frame, so the centre crop fits best.",
                "face": face, "frames": len(frames)}
    gray = [f.mean(axis=2) if f.ndim == 3 else f for f in frames]
    stack = np.stack(gray).astype(np.float32)
    still = np.median(stack, axis=0)
    motion = stack.std(axis=0)
    guess = estimate_cam_box(face, sw / sh)
    cam = snap_box(guess, still, motion, face)
    cam = snap_box(cam, still, motion, face, search=0.25)  # second pass measures lines over the better box
    return {"found": "facecam", "face": face, "cam": cam, "hits": g["hits"], "frames": len(frames),
            "layout": layout_from(face, cam, sw, sh)}


def detect(path: Path, duration: float, sw: int, sh: int, ctx=None) -> dict:
    """Look through the video and return what analyse_frames finds."""
    if not available():
        return {"found": "none", "reason": "Facecam detection needs OpenCV. Run bash setup.sh again to install it."}
    frames = []
    times = sample_times(duration)
    for i, t in enumerate(times):
        frames.append(grab_frame(path, t, sw, sh))
        if ctx:
            ctx.progress((i + 1) / len(times), "Looking for the streamer's facecam")
            ctx.check_cancel()
    return analyse_frames(frames, sw, sh)


def same_layout(a: dict, b: dict, tol: float = 0.03) -> bool:
    """True when two split layouts put the facecam in practically the same place."""
    if a.get("kind") != "split" or b.get("kind") != "split":
        return False
    fa, fb = a.get("facecam") or {}, b.get("facecam") or {}
    return all(abs(float(fa.get(k, 0)) - float(fb.get(k, 0))) <= tol for k in ("x", "y", "w", "h"))
