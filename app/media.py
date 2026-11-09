"""ffmpeg / ffprobe helpers: probing, audio extraction, preview copies, frames.

Everything streams through ffmpeg, so even multi-hour VODs never have to be
loaded into memory (important on 8 GB Macs).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import config


class MediaError(Exception):
    """A problem with a video file, explained in plain English."""


def tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for base in ("/opt/homebrew/bin", "/usr/local/bin"):
        p = Path(base) / name
        if p.exists():
            return str(p)
    return None


def ffmpeg() -> str:
    exe = tool("ffmpeg")
    if not exe:
        raise MediaError("ffmpeg isn't installed. Run: bash setup.sh (or brew install ffmpeg).")
    return exe


def ffprobe() -> str:
    exe = tool("ffprobe")
    if not exe:
        raise MediaError("ffprobe isn't installed. Run: bash setup.sh (or brew install ffmpeg).")
    return exe


def fingerprint(path: Path) -> str:
    """Fast, stable ID for a file: size + first and last 4 MB. Used as a cache key."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(4 << 20))
        if size > 8 << 20:
            f.seek(-(4 << 20), os.SEEK_END)
            h.update(f.read(4 << 20))
    return h.hexdigest()[:16]


def probe(path: Path) -> dict:
    try:
        out = subprocess.run(
            [ffprobe(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=120,
        )
    except subprocess.TimeoutExpired as e:
        raise MediaError(f"ffprobe timed out reading {path.name}.") from e
    if out.returncode != 0:
        raise MediaError(f"This file doesn't look like a video ffmpeg can read: {path.name}")
    data = json.loads(out.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"
              and s.get("disposition", {}).get("attached_pic") != 1), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise MediaError(f"{path.name} has no video track.")
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = (v.get(key) or "0/0").partition("/")
        try:
            if float(den or 0) > 0 and float(num) > 0:
                fps = float(num) / float(den)
                break
        except ValueError:
            pass
    duration = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    width, height = int(v.get("width") or 0), int(v.get("height") or 0)
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(sd["rotation"])) % 180
    if rot == 90:
        width, height = height, width
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "vcodec": v.get("codec_name"),
        "acodec": a.get("codec_name") if a else None,
        "sample_rate": int(a.get("sample_rate") or 48000) if a else 48000,
        "container": data.get("format", {}).get("format_name", ""),
        "has_audio": a is not None,
    }


def _parse_progress(line: str, total: float) -> float | None:
    m = re.match(r"out_time_us=(\d+)", line) or re.match(r"out_time_ms=(\d+)", line)
    if m and total > 0:
        return min(1.0, int(m.group(1)) / 1e6 / total)
    return None


def run_ffmpeg(args: list[str], total_seconds: float, ctx=None, label: str = "") -> None:
    """Run ffmpeg with progress reporting. ctx is a jobs.JobContext (optional)."""
    cmd = [ffmpeg(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    if ctx:
        ctx.register(proc)
    err_tail: list[str] = []

    import threading

    def drain_err():
        for line in proc.stderr:  # keep the last lines for error messages
            err_tail.append(line.rstrip())
            del err_tail[:-25]

    t = threading.Thread(target=drain_err, daemon=True)
    t.start()
    for line in proc.stdout:
        frac = _parse_progress(line.strip(), total_seconds)
        if frac is not None and ctx:
            ctx.progress(frac, label)
    proc.wait()
    t.join(timeout=2)
    if ctx:
        ctx.unregister(proc)
        ctx.check_cancel()
    if proc.returncode != 0:
        detail = "\n".join(err_tail[-6:])
        raise MediaError(f"ffmpeg failed{(' while ' + label.lower()) if label else ''}.\n{detail}")


def extract_audio_pcm(src: Path, dest: Path, duration: float, ctx=None) -> Path:
    """16 kHz mono 16-bit PCM (raw, no header). ~115 MB per hour of video."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(".part")
    run_ffmpeg(["-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-acodec", "pcm_s16le", str(tmp)],
               duration, ctx, "Extracting audio")
    tmp.replace(dest)
    return dest


BROWSER_VCODECS = {"h264", "hevc"}
REMUX_VCODECS = {"h264", "hevc", "vp9", "av1"}
BROWSER_ACODECS = {"aac", "mp3", None}


def needs_preview(info: dict) -> str | None:
    """None if the browser can play the file directly, else 'remux' or 'transcode'."""
    is_mp4 = "mp4" in info["container"] or "mov" in info["container"]
    if is_mp4 and info["vcodec"] in BROWSER_VCODECS and info["acodec"] in BROWSER_ACODECS:
        return None
    if info["vcodec"] in REMUX_VCODECS:
        return "remux"
    return "transcode"


def make_preview(src: Path, dest: Path, info: dict, mode: str, ctx=None) -> Path:
    """A browser-playable MP4 for the review screen (the original is still used for export)."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(".part.mp4")
    if mode == "remux":
        vtag = ["-tag:v", "hvc1"] if info["vcodec"] == "hevc" else []
        args = ["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", *vtag,
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(tmp)]
        label = "Making a playable copy"
    else:
        args = ["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:720",
                "-c:v", "h264_videotoolbox", "-b:v", "3M", "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart", str(tmp)]
        label = "Making a preview copy"
    run_ffmpeg(args, info["duration"], ctx, label)
    tmp.replace(dest)
    return dest


def grab_frame(src: Path, t: float, dest: Path, width: int = 960) -> Path:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part.jpg")
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", str(src),
           "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", str(tmp)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if out.returncode != 0 or not tmp.exists():
        raise MediaError("Couldn't read a frame from the video at that time.")
    tmp.replace(dest)
    return dest


def free_space_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / (1024 ** 3)
    except OSError:
        return 0.0


def slug(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text or "").strip("-").lower()
    return (s[:max_len].rstrip("-")) or "clip"


def source_media_path(src_row: dict) -> Path:
    p = Path(src_row["path"] or "")
    if not p.exists():
        raise MediaError(
            f"The video file is missing: {p}. If you moved or renamed it, add it again."
        )
    return p


def playable_path(src_row: dict) -> Path:
    if src_row.get("preview_path") and Path(src_row["preview_path"]).exists():
        return Path(src_row["preview_path"])
    return source_media_path(src_row)


def project_dir(sid: str) -> Path:
    p = config.projects_dir() / sid
    p.mkdir(parents=True, exist_ok=True)
    return p
