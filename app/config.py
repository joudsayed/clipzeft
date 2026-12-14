"""Paths, settings and the built-in presets.

Settings are stored in ``settings.json`` at the repo root. That file is
git-ignored, so your API key, presets and folders never get committed.
Anything missing from the file falls back to DEFAULT_SETTINGS below, so
deleting settings.json simply resets the app to its defaults.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import threading
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_DIR / "app" / "static"
FONTS_DIR = REPO_DIR / "assets" / "fonts"
SETTINGS_PATH = Path(os.environ.get("CLIPZEFT_SETTINGS", REPO_DIR / "settings.json"))

# Whisper models the UI offers. Keys are what settings.json stores.
WHISPER_MODELS = {
    "large-v3-turbo": {
        "repo": "mlx-community/whisper-large-v3-turbo",
        "label": "Large v3 Turbo (best, 1.6 GB, 16 GB Macs)",
        "size_mb": 1620,
    },
    "small.en": {
        "repo": "mlx-community/whisper-small.en-mlx",
        "label": "Small, English only (good on 8 GB Macs, 480 MB)",
        "size_mb": 480,
    },
    "small": {
        "repo": "mlx-community/whisper-small-mlx",
        "label": "Small, any language (480 MB)",
        "size_mb": 480,
    },
    "base": {
        "repo": "mlx-community/whisper-base-mlx",
        "label": "Base (fastest, least accurate, 145 MB)",
        "size_mb": 145,
    },
}


def mac_ram_gb() -> float:
    try:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) / (1024 ** 3)
    except Exception:
        return 16.0


def _default_whisper_model() -> str:
    # 8 GB Macs (like a 2020 M1 Air) get the lighter English model by default.
    return "small.en" if mac_ram_gb() <= 8.5 else "large-v3-turbo"


# Starting checklist for a new campaign. Edit it to match each campaign's real rules.
GENERIC_CHECKLIST = [
    "Footage is from a creator this campaign approves",
    "No other streams or third-party clips are mixed in",
    "Post text includes the campaign's required hashtags",
    "No AI-generated video, AI voiceover, fake reactions, added background noise or slideshows",
    "No logos added and no watermarks removed",
    "Nothing portrays the creator or the brand negatively",
    "I'll submit the post link to the campaign within its deadline",
]

# What "New campaign" in Settings starts from.
CAMPAIGN_TEMPLATE = {
    "name": "New campaign",
    "hashtags": [],
    "caption_style": "zeft-mint",
    "heading_style": "zeft-slab",
    "layout": "",
    "approved_creators": [],
    "vocabulary": "",
    "ai_rules": "Never frame the creator or the brand negatively, mockingly or as failing.",
    "checklist": GENERIC_CHECKLIST,
    "censor_captions": True,
    # Autopilot: channels to watch for new streams, and what to do with the best clips.
    "creator_channels": [],
    "autopilot": {"enabled": False, "per_day": 2, "min_score": 75, "instagram": False, "tiktok": False},
}

# Out of the box there's only "No campaign". Each person adds their own campaigns in
# Settings; those live in their own git-ignored settings.json.
DEFAULT_CAMPAIGNS = [
    {
        "id": "none",
        "name": "No campaign",
        "hashtags": [],
        "caption_style": "zeft-mint",
        "heading_style": "zeft-slab",
        "layout": "",
        "approved_creators": [],
        "vocabulary": "",
        "ai_rules": "Never frame the streamer negatively or mockingly.",
        "checklist": [],
        "censor_captions": False,
    },
]

# Caption styles. Sizes are in pixels on the 1080x1920 canvas.
# highlight: "color" recolours the active word, "box" puts a rounded box behind it.
DEFAULT_CAPTION_STYLES = [
    {
        "id": "zeft-mint", "name": "Zeft Mint",
        "font": "montserrat-black", "size": 82, "uppercase": True, "strip_punctuation": True,
        "color": "#FFFFFF", "active_color": "#00F0B5", "highlight": "color",
        "box_color": "#00F0B5", "box_text_color": "#160F33",
        "stroke_color": "#120B2E", "stroke_width": 9, "shadow": True,
        "max_words": 3, "max_lines": 2, "position": 0.68, "animation": "pop", "emoji": True,
    },
    {
        "id": "box-pop", "name": "Mint Box",
        "font": "poppins-black", "size": 78, "uppercase": True, "strip_punctuation": True,
        "color": "#FFFFFF", "active_color": "#160F33", "highlight": "box",
        "box_color": "#00F0B5", "box_text_color": "#160F33",
        "stroke_color": "#0B0820", "stroke_width": 8, "shadow": True,
        "max_words": 3, "max_lines": 2, "position": 0.68, "animation": "pop", "emoji": True,
    },
    {
        "id": "comic-pop", "name": "Comic Pop",
        "font": "luckiest-guy", "size": 88, "uppercase": True, "strip_punctuation": True,
        "color": "#FFFFFF", "active_color": "#FFD43B", "highlight": "color",
        "box_color": "#FFD43B", "box_text_color": "#111111",
        "stroke_color": "#000000", "stroke_width": 10, "shadow": True,
        "max_words": 2, "max_lines": 2, "position": 0.66, "animation": "pop", "emoji": True,
    },
    {
        "id": "one-word", "name": "One Word",
        "font": "anton", "size": 132, "uppercase": True, "strip_punctuation": True,
        "color": "#FFFFFF", "active_color": "#00F0B5", "highlight": "color",
        "box_color": "#00F0B5", "box_text_color": "#160F33",
        "stroke_color": "#0B0820", "stroke_width": 10, "shadow": True,
        "max_words": 1, "max_lines": 1, "position": 0.64, "animation": "pop", "emoji": True,
    },
    {
        "id": "clean", "name": "Clean",
        "font": "rubik-bold", "size": 66, "uppercase": False, "strip_punctuation": False,
        "color": "#FFFFFF", "active_color": "#00F0B5", "highlight": "color",
        "box_color": "#00F0B5", "box_text_color": "#160F33",
        "stroke_color": "#000000", "stroke_width": 0, "shadow": True,
        "max_words": 5, "max_lines": 2, "position": 0.70, "animation": "none", "emoji": False,
    },
]

# Heading (hook title) styles. Wrap words in *stars* to paint them in accent_color.
DEFAULT_HEADING_STYLES = [
    {
        "id": "zeft-slab", "name": "Zeft Slab",
        "font": "montserrat-extrabold", "size": 60, "uppercase": False,
        "color": "#FFFFFF", "accent_color": "#00F0B5",
        "box": True, "box_color": "#160F33", "box_opacity": 0.94, "radius": 22, "padding": 30,
        "stroke_color": "#000000", "stroke_width": 0,
        "position": 0.12, "max_width": 0.80, "rotate": 0, "duration": 0,
    },
    {
        "id": "white-card", "name": "White Card",
        "font": "montserrat-extrabold", "size": 58, "uppercase": False,
        "color": "#111111", "accent_color": "#6C3BFF",
        "box": True, "box_color": "#FFFFFF", "box_opacity": 1.0, "radius": 20, "padding": 28,
        "stroke_color": "#000000", "stroke_width": 0,
        "position": 0.12, "max_width": 0.80, "rotate": 0, "duration": 0,
    },
    {
        "id": "outline", "name": "Outline",
        "font": "montserrat-black", "size": 68, "uppercase": True,
        "color": "#FFFFFF", "accent_color": "#00F0B5",
        "box": False, "box_color": "#000000", "box_opacity": 0.0, "radius": 0, "padding": 10,
        "stroke_color": "#0B0820", "stroke_width": 10,
        "position": 0.12, "max_width": 0.84, "rotate": 0, "duration": 0,
    },
    {
        "id": "sticker", "name": "Sticker",
        "font": "lilita-one", "size": 70, "uppercase": False,
        "color": "#111111", "accent_color": "#E8175D",
        "box": True, "box_color": "#FFD43B", "box_opacity": 1.0, "radius": 18, "padding": 26,
        "stroke_color": "#000000", "stroke_width": 0,
        "position": 0.12, "max_width": 0.80, "rotate": -2, "duration": 0,
    },
]

# Layouts. Crop boxes are fractions of the source frame (x, y, w, h in 0..1).
DEFAULT_LAYOUTS = [
    {
        "id": "split-default", "name": "Split: cam top-left", "kind": "split",
        "facecam": {"x": 0.0, "y": 0.0, "w": 0.26, "h": 0.33},
        "gameplay": {"x": 0.236, "y": 0.0, "w": 0.527, "h": 1.0},
        "split": 0.4, "channels": [],
    },
    {"id": "center", "name": "Centre crop", "kind": "center", "offset_x": 0.5, "zoom": 1.0, "channels": []},
    {"id": "blur", "name": "Fit + blurred background", "kind": "blur", "fg_zoom": 1.0, "fg_y": 0.5, "channels": []},
]

DEFAULT_SETTINGS = {
    "library_dir": "~/Clipzeft",
    "export_dir": "~/Clipzeft/Exports",
    "port": 8484,
    # Look for a new version on GitHub (a git fetch from the repo you cloned) every few hours.
    "check_updates": True,
    "transcription": {"model": _default_whisper_model(), "language": "en"},
    "ai": {
        # "claude-code" uses your logged-in Claude plan through `claude -p`.
        "claude_model": "sonnet",
        # Thinking effort for clip picking: low | medium | high. Medium is a good speed/quality balance.
        "claude_effort": "medium",
        # After finding candidates, one more call compares them all side by side and keeps the best.
        "rerank": True,
        # Optional fallback through the Anthropic API (billed per token, off by default).
        "api_fallback": False,
        "api_key": "",
        "api_model": "claude-opus-5-5",
    },
    "clip_defaults": {"count": 8, "min_len": 20, "max_len": 60, "use_chat": True},
    # Find the streamer's facecam in new videos and use a split layout (facecam over gameplay) for them.
    "auto_facecam": True,
    "edit_defaults": {"trim_silence": False, "silence_gap": 0.7, "auto_zoom": False, "emoji_sfx": ""},
    "export": {"fps": "source", "quality": "high", "require_checklist": True},
    "platforms": ["TikTok", "Instagram", "YouTube Shorts"],
    "active_campaign": "none",
    "campaigns": DEFAULT_CAMPAIGNS,
    "caption_styles": DEFAULT_CAPTION_STYLES,
    "heading_styles": DEFAULT_HEADING_STYLES,
    "layouts": DEFAULT_LAYOUTS,
    # Autopilot (off until you switch it on). Slot times are on this Mac's clock.
    "autopilot": {"enabled": False, "check_every_min": 60, "slots": ["13:00", "18:00", "21:30"],
                  "jitter_min": 10, "max_per_video": 3, "late_limit_hours": 3},
    # login: "instagram" (Instagram Login token, posts through a temporary link) or
    # "facebook" (Facebook Login token, uploads the file directly).
    "instagram": {"login": "instagram", "token": "", "user_id": "", "username": "", "api_version": "v24.0",
                  "refreshed_at": 0, "expires_at": 0},
    "tiktok": {"client_key": "", "client_secret": "", "access_token": "", "refresh_token": "", "open_id": "",
               "expires_at": 0, "refresh_expires_at": 0},
}

_lock = threading.RLock()
_cache: dict | None = None


def _merge(defaults: dict, saved: dict) -> dict:
    """Overlay saved values on defaults. Nested dicts merge; lists replace."""
    out = copy.deepcopy(defaults)
    for key, value in (saved or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            saved = {}
            if SETTINGS_PATH.exists():
                try:
                    saved = json.loads(SETTINGS_PATH.read_text())
                except json.JSONDecodeError:
                    # Keep a copy of the broken file so nothing is lost, then use defaults.
                    SETTINGS_PATH.rename(SETTINGS_PATH.with_suffix(".broken.json"))
            _cache = _merge(DEFAULT_SETTINGS, saved)
            # Clipzeft doesn't track which social accounts you post from; drop that from older settings files.
            _cache.pop("accounts", None)
            for c in _cache.get("campaigns") or []:
                c.pop("account", None)
            # Never let a preset list end up empty.
            for key in ("campaigns", "caption_styles", "heading_styles", "layouts"):
                if not _cache.get(key):
                    _cache[key] = copy.deepcopy(DEFAULT_SETTINGS[key])
        return copy.deepcopy(_cache)


def save_settings(new: dict) -> dict:
    global _cache
    with _lock:
        merged = _merge(DEFAULT_SETTINGS, new)
        merged.pop("accounts", None)
        for c in merged.get("campaigns") or []:
            c.pop("account", None)
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False))
        tmp.replace(SETTINGS_PATH)
        _cache = merged
        return copy.deepcopy(merged)


def update_settings(fn) -> dict:
    """Load, let fn mutate the dict, save. Returns the saved settings."""
    with _lock:
        s = load_settings()
        fn(s)
        return save_settings(s)


# ---- Library folders -------------------------------------------------------

def library_dir() -> Path:
    p = Path(os.path.expanduser(load_settings()["library_dir"]))
    p.mkdir(parents=True, exist_ok=True)
    return p


def sub(*parts: str) -> Path:
    p = library_dir().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def projects_dir() -> Path:
    return sub("projects")


def cache_dir(kind: str) -> Path:
    return sub("cache", kind)


def export_dir() -> Path:
    p = Path(os.path.expanduser(load_settings()["export_dir"]))
    p.mkdir(parents=True, exist_ok=True)
    return p


def sfx_dir() -> Path:
    return sub("SFX")


def db_path() -> Path:
    return library_dir() / "library.db"


# ---- Preset lookups --------------------------------------------------------

def find(items: list, item_id: str | None, fallback_first: bool = True) -> dict | None:
    for it in items:
        if it.get("id") == item_id:
            return it
    return items[0] if (fallback_first and items) else None


def campaign(settings: dict, cid: str | None) -> dict:
    return find(settings["campaigns"], cid or settings.get("active_campaign")) or DEFAULT_CAMPAIGNS[0]
