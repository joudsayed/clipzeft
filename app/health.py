"""The health-check screen: is everything this app needs installed and working?"""
from __future__ import annotations

import importlib.util
import platform
import subprocess

from . import ai, config, media, pipeline


def _check(id_, label, ok, detail="", fix="", level=None):
    return {"id": id_, "label": label, "status": level or ("ok" if ok else "error"), "detail": detail, "fix": fix}


def run() -> list[dict]:
    s = config.load_settings()
    checks = []
    arm = platform.machine() == "arm64"
    checks.append(_check("mac", "Apple Silicon Mac", arm and platform.system() == "Darwin",
                         f"{platform.system()} {platform.mac_ver()[0]} on {platform.machine()}, {config.mac_ram_gb():.0f} GB RAM",
                         "This app needs a Mac with an M-series chip (for local transcription)."))

    ff = media.tool("ffmpeg")
    if ff:
        v = subprocess.run([ff, "-hide_banner", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
        enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        checks.append(_check("ffmpeg", "ffmpeg", True, v.replace("ffmpeg version", "Version").split(" Copyright")[0]))
        checks.append(_check("videotoolbox", "Hardware video encoder", "h264_videotoolbox" in enc,
                             "VideoToolbox H.264 is available" if "h264_videotoolbox" in enc else
                             "Not found, exports will use the slower software encoder",
                             "brew reinstall ffmpeg", level=None if "h264_videotoolbox" in enc else "warn"))
    else:
        checks.append(_check("ffmpeg", "ffmpeg", False, "Not installed", "brew install ffmpeg"))
    checks.append(_check("ffprobe", "ffprobe", bool(media.tool("ffprobe")), "Installed" if media.tool("ffprobe") else "Not installed",
                         "brew install ffmpeg"))

    for mod, label, fix in (("mlx_whisper", "Whisper (mlx-whisper)", "bash setup.sh"),
                            ("yt_dlp", "YouTube downloader (yt-dlp)", "bash setup.sh"),
                            ("PIL", "Caption renderer (Pillow)", "bash setup.sh"),
                            ("cv2", "Facecam finder (OpenCV)", "bash setup.sh")):
        ok = importlib.util.find_spec(mod) is not None
        checks.append(_check(mod, label, ok, "Installed" if ok else "Missing", fix))

    deno = media.tool("deno")
    checks.append(_check("deno", "JavaScript runtime for YouTube (deno)", bool(deno),
                         "Installed" if deno else "Missing: YouTube downloads may fail without it",
                         "brew install deno", level=None if deno else "warn"))

    s_ = config.load_settings()
    if (s_.get("autopilot") or {}).get("enabled") and (s_.get("instagram") or {}).get("login", "instagram") == "instagram":
        cf = media.tool("cloudflared")
        checks.append(_check("cloudflared", "Temporary links for Instagram (cloudflared)", bool(cf),
                             "Installed" if cf else "Missing: Autopilot can't post to Instagram without it",
                             "brew install cloudflared", level=None if cf else "warn"))

    key = s["transcription"].get("model")
    info = config.WHISPER_MODELS.get(key) or config.WHISPER_MODELS["large-v3-turbo"]
    ready = pipeline.model_ready(info["repo"])
    checks.append({**_check("model", "Whisper model downloaded", ready,
                            f"{info['label']}" + ("" if ready else ": not downloaded yet"),
                            "Press Download model (or it downloads automatically on your first video).",
                            level=None if ready else "warn"), "action": None if ready else "download_model"})

    st = ai.auth_status()
    if not st.get("installed"):
        checks.append(_check("claude", "Claude Code installed", False, "The `claude` command wasn't found",
                             "curl -fsSL https://claude.ai/install.sh | bash"))
    else:
        checks.append(_check("claude", "Claude Code installed", True, f"Version {st.get('version', '?')}"))
        checks.append({**_check("claude_login", "Claude Code logged in", st.get("logged_in"),
                                (f"Signed in ({st.get('plan')} plan)" if st.get("logged_in") else "Not signed in"),
                                "Open Terminal, run `claude`, sign in, then type /exit."),
                       "action": "test_claude" if st.get("logged_in") else None})

    lib = config.library_dir()
    free = media.free_space_gb(lib)
    checks.append(_check("disk", "Free disk space", free > 10, f"{free:.0f} GB free in {lib}",
                         "Free some space: an hour of 1080p stream is 2–4 GB.", level=None if free > 10 else "warn"))
    try:
        test = config.export_dir() / ".write-test"
        test.write_text("ok")
        test.unlink()
        checks.append(_check("exports", "Export folder", True, str(config.export_dir())))
    except OSError as e:
        checks.append(_check("exports", "Export folder", False, f"Can't write to {config.export_dir()}: {e}",
                             "Pick another export folder in Settings."))
    missing = [f for f, *_ in __import__("app.captions", fromlist=["FONTS"]).FONTS.values()
               if not (config.FONTS_DIR / f).exists()]
    checks.append(_check("fonts", "Caption fonts", not missing, "All present" if not missing else f"Missing: {', '.join(set(missing))}",
                         "Re-clone the repo; fonts live in assets/fonts."))
    return checks
