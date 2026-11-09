"""Turning a clip into a finished 1080x1920 MP4 (and the overlays for the live preview).

Pipeline for one clip:
  1. Work out which parts of the source to keep (dead-air trimming is optional).
  2. Lay the video out in 9:16: split (facecam over gameplay), centre crop, or
     fit-with-blurred-background. Optional punch-in zooms on big reactions.
  3. Overlay the caption PNG sequence and the heading PNG (see captions.py).
  4. Encode with the Mac's hardware H.264 encoder (VideoToolbox), AAC audio.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import captions, config, db, edit, media, transcripts

W, H = 1080, 1920
ZOOM_AMOUNT = 0.14
ZOOM_RISE, ZOOM_HOLD, ZOOM_FALL = 0.18, 1.3, 0.35


# ---------------------------------------------------------------------------
# Style resolution
# ---------------------------------------------------------------------------

def resolve(clip: dict, source: dict, settings: dict | None = None) -> dict:
    """Combine clip choices, source/campaign defaults and global defaults into one style."""
    settings = settings or config.load_settings()
    camp = config.campaign(settings, source.get("campaign_id"))
    st = clip.get("style") or {}
    layout = (config.find(settings["layouts"], st.get("layout"), False)
              or config.find(settings["layouts"], source.get("layout_id"), False)
              or config.find(settings["layouts"], camp.get("layout"), False)
              or config.find(settings["layouts"], "center", False)
              or settings["layouts"][0])
    cap = dict(config.find(settings["caption_styles"], st.get("caption_style") or camp.get("caption_style")))
    cap.update(st.get("caption_overrides") or {})
    cap["censor"] = bool(camp.get("censor_captions", False))
    head = dict(config.find(settings["heading_styles"], st.get("heading_style") or camp.get("heading_style")))
    head.update(st.get("heading_overrides") or {})
    ed = settings["edit_defaults"]
    return {
        "campaign": camp,
        "layout": layout,
        "caption": cap,
        "heading": head,
        "captions_on": st.get("captions_on", True),
        "trim_silence": bool(st.get("trim_silence", ed.get("trim_silence", False))),
        "silence_gap": float(st.get("silence_gap", ed.get("silence_gap", 0.7))),
        "auto_zoom": bool(st.get("auto_zoom", ed.get("auto_zoom", False))),
        "zooms": st.get("zooms"),          # None = automatic
        "emoji_sfx": st.get("emoji_sfx", ed.get("emoji_sfx", "")),
    }


def plan(clip: dict, source: dict, settings: dict | None = None) -> dict:
    """Everything needed to preview or export a clip, in output time."""
    settings = settings or config.load_settings()
    r = resolve(clip, source, settings)
    words = transcripts.words(source)
    edits = source.get("word_edits") or {}
    pieces = edit.keep_pieces(words, clip["start"], clip["end"], r["trim_silence"], r["silence_gap"], edits=edits)
    duration = edit.output_duration(pieces)
    cap_words = edit.caption_words(words, pieces, edits, clip.get("emojis") or {}) if r["captions_on"] else []
    if not r["caption"].get("emoji"):
        for w in cap_words:
            w["emoji"] = ""
    zooms: list[float] = []
    if r["auto_zoom"]:
        if r["zooms"] is not None:
            zooms = [z for z in r["zooms"] if 0 <= z < duration]
        else:
            sig = transcripts.signals(source)
            zooms = edit.reaction_moments(sig.get("loud"), sig.get("loud_step", 0.5),
                                          clip["start"], clip["end"], pieces)
    return {**r, "pieces": pieces, "duration": duration, "words": cap_words, "zooms": zooms}


# ---------------------------------------------------------------------------
# Geometry (mirrored in static/js/compose.js for the live preview)
# ---------------------------------------------------------------------------

def fit_aspect(x, y, w, h, aspect):
    """Shrink a rectangle around its centre until it has the given aspect (w/h)."""
    if w / h > aspect:
        nw = h * aspect
        return x + (w - nw) / 2, y, nw, h
    nh = w / aspect
    return x, y + (h - nh) / 2, w, nh


def _even(v):
    return int(v) // 2 * 2


def panels(layout: dict, sw: int, sh: int) -> dict:
    """Source crop rectangles (pixels) and where they go on the 1080x1920 canvas."""
    kind = layout.get("kind", "center")
    if kind == "split":
        top = _even(H * float(layout.get("split", 0.4)))
        out = {"kind": "split", "parts": []}
        for key, dst in (("facecam", (0, 0, W, top)), ("gameplay", (0, top, W, H - top))):
            b = layout.get(key) or {"x": 0, "y": 0, "w": 1, "h": 1}
            x, y, w, h = b["x"] * sw, b["y"] * sh, max(16, b["w"] * sw), max(16, b["h"] * sh)
            x, y, w, h = fit_aspect(x, y, w, h, dst[2] / dst[3])
            out["parts"].append({"name": key, "src": (x, y, w, h), "dst": dst})
        return out
    if kind == "blur":
        zoom = max(1.0, float(layout.get("fg_zoom", 1.0)))
        fw = sw / zoom
        fx = (sw - fw) / 2
        fg_h = _even(W * sh / fw)
        fg_y = int(float(layout.get("fg_y", 0.5)) * H - fg_h / 2)
        bg = fit_aspect(0, 0, sw, sh, W / H)
        return {"kind": "blur", "bg": bg, "fg": {"src": (fx, 0, fw, sh), "dst": (0, fg_y, W, fg_h)}}
    # centre crop
    zoom = max(1.0, float(layout.get("zoom", 1.0)))
    h = sh / zoom
    w = h * W / H
    if w > sw:
        w = sw
        h = w * H / W
    cx = float(layout.get("offset_x", 0.5)) * sw
    x = min(max(0, cx - w / 2), sw - w)
    y = (sh - h) / 2
    return {"kind": "center", "parts": [{"name": "frame", "src": (x, y, w, h), "dst": (0, 0, W, H)}]}


def _crop(src) -> str:
    x, y, w, h = src
    return f"crop={_even(w)}:{_even(h)}:{_even(x)}:{_even(y)}"


def _zoom_expr(zooms: list[float], fps: float) -> str | None:
    """ffmpeg expression for the zoom factor at frame `in` (perspective filter)."""
    if not zooms:
        return None
    T = f"(in/{fps:.4f})"
    envs = []
    for t0 in zooms:
        up = f"clip(({T}-{t0:.3f})/{ZOOM_RISE},0,1)"
        down = f"clip(({t0 + ZOOM_RISE + ZOOM_HOLD + ZOOM_FALL:.3f}-{T})/{ZOOM_FALL},0,1)"
        e = f"min({up},{down})"
        envs.append(f"({e}*{e}*(3-2*{e}))")
    env = envs[0]
    for e in envs[1:]:
        env = f"max({env},{e})"
    return f"(1+{ZOOM_AMOUNT}*{env})"


def _perspective(zooms, fps) -> str:
    z = _zoom_expr(zooms, fps)
    if not z:
        return ""
    ox, oy = f"W*(1-1/{z})/2", f"H*(1-1/{z})/2"
    return (f",perspective=x0='{ox}':y0='{oy}':x1='W-{ox}':y1='{oy}':x2='{ox}':y2='H-{oy}'"
            f":x3='W-{ox}':y3='H-{oy}':interpolation=linear:eval=frame")


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def output_fps(source: dict, settings: dict) -> float:
    src_fps = float(source.get("fps") or 30)
    if settings["export"].get("fps") == "30":
        return 30.0
    return 60.0 if src_fps > 50 else (src_fps if src_fps >= 23 else 30.0)


def video_encoder_args(fps: float, quality: str) -> list[str]:
    mbps = 14 if fps > 40 else 10
    if quality == "smaller":
        mbps = int(mbps * 0.6)
    if media.tool("ffmpeg") and _has_videotoolbox():
        return ["-c:v", "h264_videotoolbox", "-b:v", f"{mbps}M", "-maxrate", f"{int(mbps * 1.5)}M",
                "-bufsize", f"{mbps * 2}M", "-profile:v", "high", "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p"]


_VT: bool | None = None


def _has_videotoolbox() -> bool:
    global _VT
    if _VT is None:
        out = subprocess.run([media.ffmpeg(), "-hide_banner", "-encoders"], capture_output=True, text=True)
        _VT = "h264_videotoolbox" in out.stdout
    return _VT


def _write_concat(overlays: list[captions.Overlay], blank: Path, duration: float, path: Path) -> None:
    lines = ["ffconcat version 1.0"]
    t = 0.0

    def add(p: Path, d: float):
        lines.append(f"file '{p.as_posix()}'")
        lines.append(f"duration {max(0.001, d):.4f}")

    for ov in overlays:
        if ov.t0 > t + 0.0005:
            add(blank, ov.t0 - t)
        add(ov.path, ov.t1 - ov.t0)
        t = ov.t1
    if duration > t:
        add(blank, duration - t + 0.5)
    lines.append(f"file '{blank.as_posix()}'")  # concat demuxer needs the last file twice
    path.write_text("\n".join(lines) + "\n")


def build_command(source: dict, p: dict, src_path: Path, work: Path, fps: float, settings: dict,
                  out_path: Path, scale: float = 1.0) -> list[str]:
    info_w, info_h = int(source["width"]), int(source["height"])
    pieces = p["pieces"]
    a0, b0 = pieces[0][0], pieces[-1][1]
    duration = p["duration"]
    has_audio = (source.get("meta") or {}).get("has_audio", True)
    ow, oh = _even(W * scale), _even(H * scale)

    inputs = ["-hwaccel", "videotoolbox", "-ss", f"{a0:.3f}", "-t", f"{b0 - a0 + 0.5:.3f}", "-i", str(src_path)]
    n_in = 1
    if not has_audio:
        inputs += ["-f", "lavfi", "-t", f"{b0 - a0 + 0.5:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        audio_label = f"{n_in}:a"
        n_in += 1
    else:
        audio_label = "0:a"

    f: list[str] = []
    # 1) cut + join pieces
    rel = [(a - a0, b - a0) for a, b in pieces]
    if len(rel) == 1:
        a, b = rel[0]
        f.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,fps={fps:g}[vcat]")
        f.append(f"[{audio_label}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,aresample=48000[acat]")
    else:
        n = len(rel)
        f.append(f"[0:v]split={n}" + "".join(f"[vs{i}]" for i in range(n)))
        f.append(f"[{audio_label}]aresample=48000,asplit={n}" + "".join(f"[as{i}]" for i in range(n)))
        for i, (a, b) in enumerate(rel):
            d = b - a
            f.append(f"[vs{i}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
            f.append(f"[as{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d=0.015,afade=t=out:st={max(0, d - 0.015):.3f}:d=0.015[a{i}]")
        f.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vc0][acat]")
        f.append(f"[vc0]fps={fps:g}[vcat]")

    # 2) layout
    geo = panels(p["layout"], info_w, info_h)
    zoom = _perspective(p["zooms"], fps)
    sx = lambda v: _even(v * scale)  # noqa: E731
    if geo["kind"] == "split":
        fc, gp = geo["parts"]
        f.append("[vcat]split=2[fa][ga]")
        f.append(f"[fa]{_crop(fc['src'])},scale={sx(fc['dst'][2])}:{sx(fc['dst'][3])}:flags=lanczos,setsar=1{zoom}[fp]")
        f.append(f"[ga]{_crop(gp['src'])},scale={sx(gp['dst'][2])}:{oh - sx(fc['dst'][3])}:flags=lanczos,setsar=1[gp]")
        f.append("[fp][gp]vstack=inputs=2[base]")
    elif geo["kind"] == "blur":
        fg = geo["fg"]
        f.append("[vcat]split=2[ba][fa]")
        f.append(f"[ba]{_crop(geo['bg'])},scale={_even(ow / 4)}:{_even(oh / 4)},gblur=sigma=18,"
                 f"scale={ow}:{oh},eq=brightness=-0.10:saturation=1.1,setsar=1[bg]")
        f.append(f"[fa]{_crop(fg['src'])},scale={sx(fg['dst'][2])}:{sx(fg['dst'][3])}:flags=lanczos,setsar=1{zoom}[fg]")
        f.append(f"[bg][fg]overlay=0:{int(fg['dst'][1] * scale)}[base]")
    else:
        part = geo["parts"][0]
        f.append(f"[vcat]{_crop(part['src'])},scale={ow}:{oh}:flags=lanczos,setsar=1{zoom}[base]")

    # 3) overlays
    cur = "base"
    if p.get("caption_list"):
        inputs += ["-f", "concat", "-safe", "0", "-i", str(p["caption_list"])]
        f.append(f"[{n_in}:v]format=rgba[capin]")
        f.append(f"[{cur}][capin]overlay=0:{p['caption_y']}:eof_action=pass:format=auto[v_cap]")
        cur = "v_cap"
        n_in += 1
    if p.get("heading_png"):
        inputs += ["-i", str(p["heading_png"])]
        hd = float(p["heading"].get("duration") or 0)
        enable = f":enable='lte(t,{hd:.2f})'" if hd > 0 else ""
        f.append(f"[{n_in}:v]format=rgba[hin]")
        f.append(f"[{cur}][hin]overlay={p['heading_x']}:{p['heading_y']}:format=auto{enable}[v_head]")
        cur = "v_head"
        n_in += 1
    f.append(f"[{cur}]format=yuv420p[vout]")

    # 4) optional sound effect on emoji hits (your own files from ~/Clipzeft/SFX)
    aout = "acat"
    sfx_file = p.get("sfx_path")
    hits = [w["start"] for w in p["words"] if w.get("emoji")] if sfx_file else []
    if hits:
        inputs += ["-i", str(sfx_file)]
        f.append(f"[{n_in}:a]aresample=48000,asplit={len(hits)}" + "".join(f"[sx{i}]" for i in range(len(hits))))
        for i, t in enumerate(hits):
            ms = int(t * 1000)
            f.append(f"[sx{i}]adelay={ms}|{ms},volume=0.8[sd{i}]")
        f.append("[acat]" + "".join(f"[sd{i}]" for i in range(len(hits)))
                 + f"amix=inputs={len(hits) + 1}:normalize=0:duration=first[amixed]")
        aout = "amixed"
        n_in += 1

    enc = video_encoder_args(fps, settings["export"].get("quality", "high")) if scale >= 1 else \
        ["-c:v", "h264_videotoolbox", "-b:v", "3M", "-pix_fmt", "yuv420p"]
    graph = ";".join(f)
    (work / "filter.txt").write_text(";\n".join(f))  # kept for debugging; passed inline below
    # Inline -filter_complex works on every ffmpeg version (-filter_complex_script was removed in ffmpeg 9).
    return [*inputs, "-filter_complex", graph, "-map", "[vout]", "-map", f"[{aout}]",
            *enc, "-r", f"{fps:g}", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-t", f"{duration:.3f}", "-movflags", "+faststart", str(out_path)]


def prepare_overlays(p: dict, work: Path, fps: float, scale: float = 1.0) -> None:
    """Render caption + heading images for an export and add their paths to the plan."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if p["words"]:
        overlays = captions.render_caption_overlays(p["words"], p["caption"], p["duration"], work / "caps",
                                                    scale=scale, fps=fps)
        if overlays:
            from PIL import Image
            blank = work / "caps" / "blank.png"
            Image.new("RGBA", (overlays[0].w, overlays[0].h), (0, 0, 0, 0)).save(blank)
            lst = work / "captions.ffconcat"
            _write_concat(overlays, blank, p["duration"], lst)
            p["caption_list"] = lst
            p["caption_y"] = overlays[0].y
    hd = captions.render_heading(p.get("heading_text", ""), p["heading"], scale)
    if hd:
        img, x, y = hd
        path = work / "heading.png"
        img.save(path)
        p["heading_png"], p["heading_x"], p["heading_y"] = path, x, y


def post_text(caption: str, campaign: dict) -> str:
    text = (caption or "").strip()
    present = {t.lower() for t in text.split() if t.startswith("#")}
    tags = []
    for t in campaign.get("hashtags") or []:
        t = t.strip()
        if not t:
            continue
        t = t if t.startswith("#") else "#" + t
        if t.lower() not in present:
            tags.append(t)
    return (text + ("\n\n" if text and tags else "") + " ".join(tags)).strip()


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 999):
        cand = path.with_name(f"{path.stem}-{i}{path.suffix}")
        if not cand.exists():
            return cand
    return path


def export_clip(clip_id: str, ctx=None) -> dict:
    clip = db.clip(clip_id)
    if not clip:
        raise media.MediaError("That clip no longer exists.")
    source = db.source(clip["source_id"])
    settings = config.load_settings()
    src_path = media.source_media_path(source)
    p = plan(clip, source, settings)
    p["heading_text"] = clip.get("heading") or ""
    fps = output_fps(source, settings)
    if p["emoji_sfx"]:
        sfx = config.sfx_dir() / p["emoji_sfx"]
        p["sfx_path"] = sfx if sfx.exists() else None

    work = config.cache_dir("render") / clip_id
    if ctx:
        ctx.progress(0.02, "Drawing captions")
    prepare_overlays(p, work, fps)

    camp = p["campaign"]
    folder = config.export_dir() / f"{datetime.now():%Y-%m-%d} {camp['name']}"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{media.slug(source['title'], 28)}_{int(clip.get('rank') or 0):02d}_{media.slug(clip.get('heading') or 'clip', 40)}"
    out = _unique(folder / f"{name}.mp4")
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = build_command(source, p, src_path, work, fps, settings, tmp)
    try:
        media.run_ffmpeg(cmd, p["duration"], ctx, "Rendering")
    except media.MediaError:
        if "-hwaccel" in cmd:  # retry without hardware decoding, which some files dislike
            i = cmd.index("-hwaccel")
            del cmd[i:i + 2]
            media.run_ffmpeg(cmd, p["duration"], ctx, "Rendering")
        else:
            raise
    tmp.replace(out)

    text = post_text(clip.get("caption") or "", camp)
    txt = out.with_suffix(".txt")
    txt.write_text(text + "\n")
    poster = config.cache_dir("posters") / f"{out.stem}-{db.new_id()}.jpg"
    try:
        media.grab_frame(out, min(1.0, p["duration"] / 3), poster, width=360)
    except media.MediaError:
        poster = None
    row = {
        "id": db.new_id("x"), "clip_id": clip_id, "source_id": source["id"], "campaign_id": camp["id"],
        "path": str(out), "text_path": str(txt), "poster_path": str(poster) if poster else None,
        "heading": clip.get("heading") or "", "post_text": text, "duration": p["duration"],
        "created_at": db.now(),
    }
    db.insert("exports", row)
    shutil.rmtree(work, ignore_errors=True)
    return row


# ---------------------------------------------------------------------------
# Preview overlays (half scale, cached by content hash)
# ---------------------------------------------------------------------------

PREVIEW_SCALE = 0.5


def preview_manifest(clip: dict, source: dict) -> dict:
    settings = config.load_settings()
    p = plan(clip, source, settings)
    fps = 30.0
    key = captions.style_hash(p["words"], p["caption"], p["heading"], clip.get("heading"), round(p["duration"], 2), 4)
    folder = config.cache_dir("overlays") / key
    manifest_path = folder / "manifest.json"
    geo = panels(p["layout"], int(source["width"]), int(source["height"]))
    base = {
        "duration": p["duration"], "pieces": p["pieces"], "zooms": p["zooms"], "zoom_amount": ZOOM_AMOUNT,
        "zoom_timing": [ZOOM_RISE, ZOOM_HOLD, ZOOM_FALL], "layout": p["layout"], "geometry": geo,
        "source_size": [source["width"], source["height"]], "scale": PREVIEW_SCALE,
    }
    if manifest_path.exists():
        return {**json.loads(manifest_path.read_text()), **base}
    folder.mkdir(parents=True, exist_ok=True)
    caps = []
    if p["words"]:
        for ov in captions.render_caption_overlays(p["words"], p["caption"], p["duration"], folder,
                                                   scale=PREVIEW_SCALE, fps=fps, animate=False):
            caps.append({"t0": round(ov.t0, 3), "t1": round(ov.t1, 3), "file": ov.path.name,
                         "x": ov.x, "y": ov.y, "w": ov.w, "h": ov.h})
    heading = None
    hd = captions.render_heading(clip.get("heading") or "", p["heading"], PREVIEW_SCALE)
    if hd:
        img, x, y = hd
        img.save(folder / "heading.png")
        dur = float(p["heading"].get("duration") or 0)
        heading = {"file": "heading.png", "x": x, "y": y, "w": img.width, "h": img.height,
                   "t1": dur if dur > 0 else None}
    data = {"key": key, "captions": caps, "heading": heading}
    manifest_path.write_text(json.dumps(data))
    return {**data, **base}


def quick_preview(clip_id: str, ctx=None) -> Path:
    """Exact low-res render (540x960) of a clip, for checking before the real export."""
    clip = db.clip(clip_id)
    source = db.source(clip["source_id"])
    settings = config.load_settings()
    p = plan(clip, source, settings)
    p["heading_text"] = clip.get("heading") or ""
    fps = 30.0
    work = config.cache_dir("render") / f"preview-{clip_id}"
    prepare_overlays(p, work, fps, scale=PREVIEW_SCALE)
    out = config.cache_dir("previews") / f"{clip_id}.mp4"
    tmp = out.with_suffix(".part.mp4")
    cmd = build_command(source, p, media.source_media_path(source), work, fps, settings, tmp, scale=PREVIEW_SCALE)
    media.run_ffmpeg(cmd, p["duration"], ctx, "Rendering preview")
    tmp.replace(out)
    return out

