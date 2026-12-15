"""What each job does. Every step checks for existing results first, so re-running
or resuming never repeats a download, a transcript or a Claude call."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from . import analyze, config, db, facecam, jobs, media, render, signals, transcripts, youtube
from .config import REPO_DIR, WHISPER_MODELS


# ---------------------------------------------------------------------------
# Whisper model
# ---------------------------------------------------------------------------

def model_repo(settings: dict) -> str:
    key = settings["transcription"].get("model", "large-v3-turbo")
    return (WHISPER_MODELS.get(key) or WHISPER_MODELS["large-v3-turbo"])["repo"]


def model_ready(repo: str) -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    cfg = try_to_load_from_cache(repo, "config.json")
    weights = try_to_load_from_cache(repo, "weights.safetensors") or try_to_load_from_cache(repo, "weights.npz")
    return isinstance(cfg, str) and isinstance(weights, str)


def download_model(repo: str, ctx=None) -> None:
    if model_ready(repo):
        return
    from huggingface_hub import snapshot_download

    state = {"total": 0, "done": 0}

    class Bar:  # progress hook for huggingface_hub
        def __init__(self, *a, total=None, **k):
            self.total = total or 0
            state["total"] += self.total
            self.n = 0

        def update(self, n=1):
            self.n += n
            state["done"] += n
            if ctx and state["total"] > 1e6:
                ctx.progress(state["done"] / state["total"],
                             f"Downloading the Whisper model ({state['done'] / 1e6:.0f} of {state['total'] / 1e6:.0f} MB)")
            if ctx:
                ctx.check_cancel()

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def set_description(self, *a, **k):
            pass

        def refresh(self, *a, **k):
            pass

    try:
        snapshot_download(repo, tqdm_class=Bar)
    except jobs.JobCancelled:
        raise
    except Exception as e:
        raise media.MediaError(f"Couldn't download the Whisper model ({repo}). Check your internet "
                               f"connection and try again. ({e.__class__.__name__})") from e


@jobs.handler("model")
def job_model(job: dict, ctx: jobs.JobContext):
    repo = (job.get("payload") or {}).get("repo") or model_repo(config.load_settings())
    ctx.stage("Downloading model", "Downloading the Whisper model")
    download_model(repo, ctx)
    ctx.progress(1.0, "Whisper model ready", force=True)


# ---------------------------------------------------------------------------
# Processing a new source
# ---------------------------------------------------------------------------

def _transcribe(src: dict, pcm: Path, out: Path, ctx: jobs.JobContext, settings: dict) -> None:
    camp = config.campaign(settings, src.get("campaign_id"))
    work = config.cache_dir("transcripts") / (out.stem + ".parts")
    cmd = [sys.executable, "-m", "app.transcribe", "--pcm", str(pcm), "--out", str(out), "--work", str(work),
           "--model", model_repo(settings), "--language", settings["transcription"].get("language", "en"),
           "--prompt", camp.get("vocabulary") or ""]
    proc = subprocess.Popen(cmd, cwd=REPO_DIR, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    ctx.register(proc)
    err_tail: list[str] = []

    def drain():
        for line in proc.stderr:
            err_tail.append(line.rstrip())
            del err_tail[:-30]

    t = threading.Thread(target=drain, daemon=True)
    t.start()
    for line in proc.stdout:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "progress" in msg:
            ctx.progress(msg["progress"], msg.get("message"))
    proc.wait()
    t.join(timeout=2)
    ctx.unregister(proc)
    ctx.check_cancel()
    if proc.returncode != 0 or not out.exists():
        tail = "\n".join(err_tail[-5:])
        if "memory" in tail.lower():
            raise media.MediaError("Transcription ran out of memory. In Settings, switch to a smaller "
                                   "Whisper model (Small is best for 8 GB Macs) and retry.")
        raise media.MediaError("Transcription failed.\n" + tail)


def _apply_vocabulary(out: Path, vocabulary: str) -> None:
    """Fix the capitalisation of names listed in the campaign (e.g. 'valorant' -> 'Valorant')."""
    vocab = {v.strip().lower(): v.strip() for v in (vocabulary or "").split(",") if v.strip() and " " not in v.strip()}
    if not vocab:
        return
    data = json.loads(out.read_text())
    changed = False
    for w in data["words"]:
        core = w[2].strip(".,!?;:\"'")
        fix = vocab.get(core.lower())
        if fix and core != fix:
            w[2] = w[2].replace(core, fix)
            changed = True
    if changed:
        out.write_text(json.dumps(data))


@jobs.handler("process")
def job_process(job: dict, ctx: jobs.JobContext):
    sid = job["source_id"]
    src = db.source(sid)
    if not src:
        raise media.MediaError("This video was removed.")
    settings = config.load_settings()
    folder = media.project_dir(sid)
    db.update("sources", sid, {"status": "working", "error": None})
    meta = dict(src.get("meta") or {})
    chat_thread = None

    # 1. Download (YouTube)
    if src["kind"] == "youtube":
        if not src.get("path") or not Path(src["path"]).exists():
            ctx.stage("Downloading", "Reading the YouTube link")
            yi = youtube.info(src["url"])
            camp = config.campaign(settings, src.get("campaign_id"))
            if camp.get("approved_creators") and not youtube.creator_matches(yi["channel"], camp["approved_creators"]):
                meta.setdefault("warnings", [])
                warn = (f"The channel \"{yi['channel']}\" isn't on the {camp['name']} approved creators list. "
                        f"Only clip approved footage.")
                if warn not in meta["warnings"]:
                    meta["warnings"].append(warn)
            meta.update({"youtube": yi})
            title = yi["title"] if src["title"] in ("", "YouTube video", "Untitled video") else src["title"]
            db.update("sources", sid, {"title": title, "channel": yi["channel"], "meta": meta})
            if src.get("use_chat") and yi.get("has_chat"):
                chat_thread = youtube.download_chat_async(src["url"], folder, ctx)
            section = None
            expected = yi.get("size") or 0
            if src.get("section_start") is not None or src.get("section_end") is not None:
                a = float(src.get("section_start") or 0)
                b = float(src.get("section_end") or yi["duration"] or a + 3600)
                if yi["duration"]:
                    b = min(b, yi["duration"])
                    expected = expected * (b - a) / yi["duration"]
                section = (a, b)
            ctx.stage("Downloading", "Downloading from YouTube")
            try:
                path = youtube.download_video(src["url"], folder, section, ctx, expected)
            except youtube.Cancelled:
                raise jobs.JobCancelled()
            db.update("sources", sid, {"path": str(path)})
        elif src.get("use_chat") and (meta.get("youtube") or {}).get("has_chat") and not youtube.chat_file(folder):
            chat_thread = youtube.download_chat_async(src["url"], folder, ctx)
        src = db.source(sid)
    ctx.check_cancel()

    # 2. Probe
    path = media.source_media_path(src)
    if not src.get("width") or not src.get("fingerprint"):
        ctx.stage("Reading video", "Reading the video file")
        info = media.probe(path)
        meta["has_audio"] = info["has_audio"]
        meta["codecs"] = f"{info['vcodec']}/{info['acodec']}"
        db.update("sources", sid, {"duration": info["duration"], "width": info["width"], "height": info["height"],
                                   "fps": info["fps"], "fingerprint": media.fingerprint(path), "meta": meta})
        src = db.source(sid)
        if not info["has_audio"]:
            raise media.MediaError("This video has no audio track, so there's nothing to transcribe.")
        # Pick a saved layout for this channel automatically.
        if not src.get("layout_id"):
            for lay in settings["layouts"]:
                if src.get("channel") and youtube.creator_matches(src["channel"], lay.get("channels") or []):
                    db.update("sources", sid, {"layout_id": lay["id"]})
                    break
        # Thumbnail for the library list.
        try:
            media.grab_frame(path, min(src["duration"] * 0.2, 600), folder / "thumb.jpg", width=480)
        except media.MediaError:
            pass
    # No saved layout for this channel: look for a facecam and use a split layout when there is one.
    camp = config.campaign(settings, src.get("campaign_id"))
    if (not src.get("layout_id") and settings.get("auto_facecam", True) and not camp.get("layout")
            and not (src.get("meta") or {}).get("facecam")):
        ctx.stage("Finding facecam", "Looking for the streamer's facecam")
        try:
            auto_layout(src, ctx)
        except jobs.JobCancelled:
            raise
        except Exception as e:  # a layout guess is a bonus; never fail the video over it
            print(f"Facecam detection skipped: {e}", file=sys.stderr)
        src = db.source(sid)
    info = media.probe(path) if not src.get("preview_path") else None

    # 3. Browser-playable copy if needed
    if info:
        mode = media.needs_preview(info)
        if mode:
            ctx.stage("Preparing preview", "Making a copy your browser can play")
            prev = media.make_preview(path, folder / "preview.mp4", info, mode, ctx)
            db.update("sources", sid, {"preview_path": str(prev)})
    src = db.source(sid)
    ctx.check_cancel()

    # 4. Transcript (cached by file fingerprint + model + language)
    tkey = f"{src['fingerprint']}-{settings['transcription'].get('model')}-{settings['transcription'].get('language', 'en')}"
    tpath = transcripts.transcript_path(tkey)
    sig_path = transcripts.signals_path(sid)
    pcm = config.cache_dir("audio") / f"{src['fingerprint']}.pcm"
    if not tpath.exists() or not sig_path.exists():
        repo = model_repo(settings)
        if not tpath.exists() and not model_ready(repo):
            ctx.stage("Downloading model", "Downloading the Whisper model (one time only)")
            download_model(repo, ctx)
        ctx.stage("Extracting audio", "Extracting audio")
        media.extract_audio_pcm(path, pcm, src["duration"], ctx)
    if not tpath.exists():
        ctx.stage("Transcribing", "Transcribing on your Mac")
        _transcribe(src, pcm, tpath, ctx, settings)
        _apply_vocabulary(tpath, config.campaign(settings, src.get("campaign_id")).get("vocabulary", ""))
    if src.get("transcript_key") != tkey:
        db.update("sources", sid, {"transcript_key": tkey, "word_edits": {}})
    ctx.check_cancel()

    # 5. Signals (loudness now, chat when it arrives)
    if chat_thread is not None and chat_thread.is_alive():
        ctx.stage("Reading chat", "Waiting for the live chat replay")
        chat_thread.join(timeout=240)
    chat = youtube.chat_file(folder)
    if not sig_path.exists() or (chat and not json.loads(sig_path.read_text()).get("chat")):
        ctx.stage("Measuring energy", "Measuring loudness" + (" and chat activity" if chat else ""))
        if not pcm.exists():
            media.extract_audio_pcm(path, pcm, src["duration"], ctx)
        data = signals.build(pcm, chat, float(src.get("section_start") or 0), src["duration"])
        sig_path.write_text(json.dumps(data))
    pcm.unlink(missing_ok=True)  # ~115 MB per hour; everything we need from it is cached now
    ctx.check_cancel()

    # 6. Find clips
    _find_clips(sid, ctx, job.get("payload") or {})
    db.update("sources", sid, {"status": "ready", "error": None})
    _autopilot_pick(sid)


def auto_layout(src: dict, ctx=None) -> dict:
    """Detect the facecam and point the video at a matching split layout.

    Reuses a saved split layout when one already puts the facecam in practically the same
    place; otherwise saves a new "Auto split" layout (tied to the channel, so the next VOD
    from the same streamer skips detection). Returns what detection found, with layout_id.
    """
    res = facecam.detect(media.source_media_path(src), float(src.get("duration") or 0),
                         int(src["width"]), int(src["height"]), ctx)
    meta = dict(src.get("meta") or {})
    meta["facecam"] = {"found": res["found"], "reason": res.get("reason", ""), "checked_at": db.now()}
    out = {"found": res["found"], "reason": res.get("reason", ""), "layout_id": None}
    if res["found"] == "facecam":
        lay = res["layout"]
        holder: dict = {}

        def add(s: dict):
            for existing in s["layouts"]:
                if facecam.same_layout(existing, lay):
                    holder["id"] = existing["id"]
                    if src.get("channel") and existing.get("auto"):
                        chans = existing.setdefault("channels", [])
                        if not youtube.creator_matches(src["channel"], chans):
                            chans.append(src["channel"])
                    return
            who = src.get("channel") or (src.get("title") or "video")[:24]
            item = {"id": f"auto-{media.slug(who, 16)}-{db.new_id()[:4]}", "name": f"Auto split: {who}",
                    "auto": True, "channels": [src["channel"]] if src.get("channel") else [], **lay}
            s["layouts"].append(item)
            holder["id"] = item["id"]

        config.update_settings(add)
        out["layout_id"] = holder["id"]
        meta["facecam"]["layout_id"] = holder["id"]
        db.update("sources", src["id"], {"layout_id": holder["id"], "meta": meta})
    else:
        db.update("sources", src["id"], {"meta": meta})
    return out


def _find_clips(sid: str, ctx: jobs.JobContext, payload: dict) -> int:
    src = db.source(sid)
    settings = config.load_settings()
    ctx.stage("Finding clips", "Asking Claude for clips")
    prompt = payload.get("prompt", src.get("prompt") or "")
    count = int(payload.get("count") or src.get("clip_count") or settings["clip_defaults"]["count"])
    min_len = float(payload.get("min_len") or src.get("min_len") or settings["clip_defaults"]["min_len"])
    max_len = float(payload.get("max_len") or src.get("max_len") or settings["clip_defaults"]["max_len"])
    existing = db.clips_for(sid)
    found = analyze.find_clips(src, transcripts.words(src), transcripts.signals(src), settings, prompt, count,
                               min_len, max_len, [c for c in existing if c["status"] != "rejected"], ctx)
    next_rank = max([c.get("rank") or 0 for c in existing] + [0]) + 1
    for i, c in enumerate(found):
        db.insert("clips", {
            "id": db.new_id("c"), "source_id": sid, "rank": next_rank + i, "start": c["start"], "end": c["end"],
            "ai_start": c["ai_start"], "ai_end": c["ai_end"], "score": c["score"], "heading": c["heading"],
            "reason": c["reason"], "caption": c["caption"], "status": "pending", "emojis": c["emojis"],
            "style": {}, "created_at": db.now(), "updated_at": db.now(),
        })
    ctx.progress(1.0, f"Found {len(found)} clip{'s' if len(found) != 1 else ''}", force=True)
    return len(found)


@jobs.handler("analyze")
def job_analyze(job: dict, ctx: jobs.JobContext):
    sid = job["source_id"]
    payload = job.get("payload") or {}
    if payload.get("prompt") is not None:
        db.update("sources", sid, {"prompt": payload["prompt"]})
    db.update("sources", sid, {"status": "working", "error": None})
    _find_clips(sid, ctx, payload)
    db.update("sources", sid, {"status": "ready"})
    _autopilot_pick(sid)


def _autopilot_pick(sid: str) -> None:
    from . import autopilot
    try:
        autopilot.after_clips(sid)
    except Exception as e:  # never fail the job over autopilot
        print(f"autopilot: couldn't pick clips for {sid}: {e}")


@jobs.handler("export")
def job_export(job: dict, ctx: jobs.JobContext):
    ids = (job.get("payload") or {}).get("clip_ids") or []
    done = []
    for k, cid in enumerate(ids):
        ctx.stage("Exporting", f"Exporting clip {k + 1} of {len(ids)}")

        class Sub:  # map one clip's progress into the whole batch
            def progress(self, frac=None, message=None, force=False):
                f = None if frac is None else (k + frac) / len(ids)
                ctx.progress(f, f"Clip {k + 1} of {len(ids)}: {message or ''}".strip(": "))

            register, unregister, check_cancel, cancelled = ctx.register, ctx.unregister, ctx.check_cancel, ctx.cancelled

        row = render.export_clip(cid, Sub())
        done.append(row["id"])
    db.update("jobs", job["id"], {"payload": {**(job.get("payload") or {}), "export_ids": done}})
    if (job.get("payload") or {}).get("autopilot"):
        from . import autopilot
        autopilot.schedule(done)
    ctx.progress(1.0, f"Exported {len(done)} clip{'s' if len(done) != 1 else ''}", force=True)


@jobs.handler("preview")
def job_preview(job: dict, ctx: jobs.JobContext):
    cid = (job.get("payload") or {}).get("clip_id")
    ctx.stage("Rendering preview", "Rendering an exact preview")
    render.quick_preview(cid, ctx)
    ctx.progress(1.0, "Preview ready", force=True)
