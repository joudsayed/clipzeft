"""YouTube downloads with yt-dlp (only for footage you're allowed to use).

Downloads the best H.264 MP4 up to 1080p (plays everywhere, decodes in
hardware), optionally just a time range, plus the live chat replay when the
video was a livestream (used as a "chat went crazy here" signal).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

from . import media

FORMAT = ("bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/"
          "bv*[height<=1080]+ba/b[height<=1080]/b")


class Cancelled(Exception):
    pass


def _friendly(err: Exception) -> str:
    t = str(err)
    low = t.lower()
    if "private video" in low or "sign in" in low and "age" in low:
        return "YouTube says this video is private or age-restricted, so it can't be downloaded."
    if "video unavailable" in low or "not available" in low:
        return "YouTube says this video is unavailable."
    if "unable to download webpage" in low or "urlopen error" in low or "timed out" in low:
        return "Couldn't reach YouTube. Check your internet connection and try again."
    if "js" in low and ("runtime" in low or "challenge" in low or "deno" in low):
        return ("YouTube needs a JavaScript runtime to download. Install it with `brew install deno` "
                "(bash setup.sh does this), then retry.")
    if "is live" in low or "live event will begin" in low:
        return "This stream is still live. Wait until it's finished and the VOD is available."
    return "yt-dlp couldn't download this link: " + t.split("ERROR:")[-1].strip()[:300]


def info(url: str) -> dict:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "format": FORMAT}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=False)
    except Exception as e:  # yt-dlp raises many types
        raise media.MediaError(_friendly(e)) from e
    size = 0.0
    for f in data.get("requested_formats") or [data]:
        size += float(f.get("filesize") or f.get("filesize_approx") or 0)
    return {
        "size": size,
        "id": data.get("id"),
        "title": data.get("title") or "YouTube video",
        "channel": data.get("channel") or data.get("uploader") or "",
        "duration": float(data.get("duration") or 0),
        "was_live": bool(data.get("was_live") or data.get("live_status") == "was_live"),
        "has_chat": "live_chat" in (data.get("subtitles") or {}),
        "upload_date": data.get("upload_date"),
        "webpage_url": data.get("webpage_url") or url,
    }


def kill_child_ffmpeg() -> None:
    """yt-dlp runs ffmpeg for section downloads; stop it when a job is cancelled."""
    try:
        out = subprocess.run(["pgrep", "-P", str(os.getpid()), "ffmpeg"], capture_output=True, text=True, timeout=5)
        for pid in out.stdout.split():
            os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def download_video(url: str, folder: Path, section: tuple[float, float] | None, ctx=None,
                   expected_bytes: float = 0) -> Path:
    import yt_dlp
    from yt_dlp.utils import download_range_func

    folder.mkdir(parents=True, exist_ok=True)
    existing = folder / "source.mp4"
    if existing.exists() and existing.stat().st_size > 0:
        return existing

    def hook(d):
        if ctx and ctx.cancelled():
            raise Cancelled()
        if d.get("status") == "downloading" and ctx:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            got = d.get("downloaded_bytes") or 0
            speed = d.get("speed") or 0
            msg = "Downloading from YouTube"
            if speed:
                msg += f" ({speed / 1e6:.1f} MB/s)"
            ctx.progress(min(0.99, got / total) if total else None, msg)
        elif d.get("status") == "finished" and ctx:
            ctx.progress(None, "Merging video and audio")

    opts = {
        "format": FORMAT,
        "merge_output_format": "mp4",
        "outtmpl": str(folder / "source.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
        "concurrent_fragment_downloads": 4,
        "retries": 5,
    }
    watcher = None
    stop = threading.Event()
    if section:
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = False
        # ffmpeg does the section download; asking for 10 MB ranges avoids YouTube's
        # per-connection throttling (about 7x faster than one long request).
        opts["external_downloader_args"] = {"ffmpeg_i": ["-request_size", "10000000", "-multiple_requests", "1"]}

        def watch():  # ffmpeg gives no byte progress, so watch the file grow
            while not stop.wait(2):
                got = sum(p.stat().st_size for p in folder.glob("source*") if p.is_file())
                if ctx:
                    if ctx.cancelled():
                        kill_child_ffmpeg()
                        return
                    frac = min(0.97, got / expected_bytes) if expected_bytes else None
                    ctx.progress(frac, f"Downloading from YouTube ({got / 1e6:.0f} MB"
                                       + (f" of about {expected_bytes / 1e6:.0f} MB)" if expected_bytes else ")"))

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Cancelled:
        raise
    except Exception as e:
        if ctx and ctx.cancelled():
            raise Cancelled() from e
        raise media.MediaError(_friendly(e)) from e
    finally:
        stop.set()
    if ctx and ctx.cancelled():
        raise Cancelled()
    found = sorted(folder.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    found = [p for p in found if p.suffix in (".mp4", ".mkv", ".webm", ".mov")]
    if not found:
        raise media.MediaError("The download finished but no video file was found.")
    if found[0].name != "source.mp4" and found[0].suffix == ".mp4":
        shutil.move(found[0], existing)
        return existing
    return found[0]


def download_chat_async(url: str, folder: Path, ctx=None) -> threading.Thread:
    """Fetch the live chat replay in the background (it can take a few minutes on long streams)."""
    import yt_dlp

    result = folder / "chat.live_chat.json"

    def run():
        if result.exists():
            return
        opts = {
            "skip_download": True, "writesubtitles": True, "subtitleslangs": ["live_chat"],
            "outtmpl": str(folder / "chat.%(ext)s"), "quiet": True, "no_warnings": True, "noplaylist": True,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception:
            pass  # chat is optional; analysis works without it

    t = threading.Thread(target=run, daemon=True, name="chat-download")
    t.start()
    return t


def chat_file(folder: Path) -> Path | None:
    p = folder / "chat.live_chat.json"
    return p if p.exists() and p.stat().st_size > 0 else None


def creator_matches(channel: str, approved: list[str]) -> bool:
    norm = lambda s: "".join(ch for ch in (s or "").lower() if ch.isalnum())  # noqa: E731
    c = norm(channel)
    return any(a and (norm(a) in c or c in norm(a)) for a in approved if norm(a))
