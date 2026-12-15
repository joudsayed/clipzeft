"""Clipzeft web server (FastAPI). Only listens on 127.0.0.1: nothing is exposed
to your network. Start it with `bash start.sh`, which also opens the browser."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (ai, autopilot, captions, config, db, edit, facecam, health, jobs, media, pipeline, posts, render, social,
               transcripts, update)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(_app):
    _startup()
    yield


app = FastAPI(title="Clipzeft", docs_url=None, redoc_url=None, lifespan=lifespan)
# Only answer requests addressed to this Mac (blocks DNS-rebinding tricks from other websites).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.mount("/fonts", StaticFiles(directory=config.FONTS_DIR), name="fonts")

@app.middleware("http")
async def _fresh_app_files(request: Request, call_next):
    """After an update the browser must load the new scripts, not yesterday's cached copy.
    no-cache still lets it reuse a file when it hasn't changed (a quick 304)."""
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".ts", ".flv"}


def _startup():
    db.conn()
    jobs.start()
    posts.start()
    autopilot.start()
    update.start()
    # Old preview overlays pile up; clear ones not touched for a week.
    cutoff = time.time() - 7 * 86400
    for d in config.cache_dir("overlays").iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def err(status: int, msg: str):
    raise HTTPException(status_code=status, detail=msg)


@app.exception_handler(media.MediaError)
async def _media_err(_, e: media.MediaError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(ai.AIError)
async def _ai_err(_, e: ai.AIError):
    return JSONResponse({"detail": str(e), "code": e.code}, status_code=400)


@app.get("/", response_class=HTMLResponse)
def index():
    return (config.STATIC_DIR / "index.html").read_text()


# ---------------------------------------------------------------------------
# App state (polled by the UI every ~1.5 s)
# ---------------------------------------------------------------------------

def _job_view(j: dict) -> dict:
    src = db.source(j["source_id"]) if j.get("source_id") else None
    title = src["title"] if src else ""
    if j["kind"] in ("export", "preview"):
        ids = (j.get("payload") or {}).get("clip_ids") or [(j.get("payload") or {}).get("clip_id")]
        c = db.clip(ids[0]) if ids and ids[0] else None
        if c:
            s2 = db.source(c["source_id"])
            title = (s2 or {}).get("title", "")
            j["source_id"] = c["source_id"]
    return {k: j.get(k) for k in ("id", "kind", "source_id", "status", "stage", "progress", "message", "error",
                                   "created_at", "started_at", "finished_at", "payload")} | {"title": title}


@app.get("/api/state")
def state():
    recent = db.rows(
        "SELECT * FROM jobs WHERE status IN ('queued','running') OR finished_at > ? "
        "ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, priority, created_at DESC LIMIT 30",
        (time.time() - 600,))
    errors = db.rows("SELECT * FROM jobs WHERE status = 'error' AND finished_at > ? ORDER BY finished_at DESC LIMIT 10",
                     (time.time() - 86400,))
    seen = {j["id"] for j in recent}
    timers = db.rows("SELECT * FROM posts WHERE submitted_at IS NULL AND submit_by > ? ORDER BY submit_by",
                     (time.time() - 3600,))
    return {"jobs": [_job_view(j) for j in recent + [e for e in errors if e["id"] not in seen]],
            "timers": timers, "now": time.time()}


# ---------------------------------------------------------------------------
# Settings + reference data
# ---------------------------------------------------------------------------

# Account secrets never go to the browser; Settings shows whether each one is set.
SECRETS = {"instagram": ("token",), "tiktok": ("client_secret", "access_token", "refresh_token")}
# Filled in by connecting an account, never by the Settings form.
MANAGED = {"instagram": ("user_id", "username", "refreshed_at", "expires_at"),
           "tiktok": ("open_id", "expires_at", "refresh_expires_at")}


def _public_settings(s: dict) -> dict:
    s = json.loads(json.dumps(s))
    key = s["ai"].get("api_key") or ""
    s["ai"]["api_key"] = ""
    s["ai"]["api_key_set"] = bool(key)
    s["ai"]["api_key_hint"] = ("…" + key[-4:]) if key else ""
    for group, keys in SECRETS.items():
        g = s.setdefault(group, {})
        for k in keys:
            g[k + "_set"] = bool(g.get(k))
            g[k] = ""
    return s


def _keep_secrets(new: dict, old: dict) -> None:
    """A blank secret from the browser means 'unchanged', unless clear_<key> is set."""
    for group, keys in SECRETS.items():
        g = new.setdefault(group, {})
        for k in keys:
            if g.pop("clear_" + k, False):
                g[k] = ""
            elif not g.get(k):
                g[k] = (old.get(group) or {}).get(k, "")
            g.pop(k + "_set", None)
        for k in MANAGED[group]:
            g[k] = (old.get(group) or {}).get(k, g.get(k))


@app.get("/api/settings")
def get_settings():
    return _public_settings(config.load_settings())


@app.put("/api/settings")
def put_settings(new: dict = Body(...)):
    old = config.load_settings()
    ai_new = new.get("ai") or {}
    if not ai_new.get("api_key"):
        ai_new["api_key"] = "" if ai_new.get("clear_api_key") else old["ai"].get("api_key", "")
    ai_new.pop("api_key_set", None)
    ai_new.pop("api_key_hint", None)
    ai_new.pop("clear_api_key", None)
    new["ai"] = ai_new
    _keep_secrets(new, old)
    for key in ("campaigns", "caption_styles", "heading_styles", "layouts"):
        items = new.get(key) or []
        if not items:
            err(400, f"You need at least one item in {key.replace('_', ' ')}.")
        for it in items:
            if not it.get("id"):
                it["id"] = media.slug(it.get("name") or key, 24) + "-" + db.new_id()[:4]
    return _public_settings(config.save_settings(new))


@app.get("/api/meta")
def meta():
    sfx = sorted(p.name for p in config.sfx_dir().iterdir()
                 if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".aiff"))
    return {
        "fonts": captions.font_list(),
        "whisper_models": [{"id": k, **v} for k, v in config.WHISPER_MODELS.items()],
        "sfx": sfx,
        "paths": {"library": str(config.library_dir()), "exports": str(config.export_dir()), "sfx": str(config.sfx_dir())},
        "ram_gb": round(config.mac_ram_gb()),
        "campaign_template": config.CAMPAIGN_TEMPLATE,
    }


def _same_origin(request: Request) -> None:
    """Refuse requests sent by other websites (a browser always adds Origin to a cross-site POST)."""
    origin = request.headers.get("origin")
    if origin and origin.split("://", 1)[-1].split(":")[0] not in ("127.0.0.1", "localhost"):
        err(403, "Not allowed.")


@app.get("/api/update")
def update_status():
    return update.status()


@app.post("/api/update/check")
async def update_check(request: Request):
    _same_origin(request)
    return await asyncio.to_thread(update.check, True)


@app.post("/api/update/apply")
async def update_apply(request: Request):
    _same_origin(request)
    try:
        return await asyncio.to_thread(update.apply)
    except RuntimeError as e:
        err(409, str(e))


@app.post("/api/open-folder")
def open_folder(body: dict = Body(...)):
    which = body.get("which")
    path = {"exports": config.export_dir(), "sfx": config.sfx_dir(), "library": config.library_dir()}.get(which)
    if not path:
        err(400, "Unknown folder.")
    subprocess.run(["open", str(path)])
    return {"ok": True}


async def _osascript(script: list[str]) -> str:
    proc = await asyncio.create_subprocess_exec("osascript", *sum((["-e", s] for s in script), []),
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    return out.decode().strip() if proc.returncode == 0 else ""


@app.post("/api/pick-file")
async def pick_file():
    """Opens a native macOS file dialog, so local videos are used in place (no copying)."""
    out = await _osascript([
        'activate',  # bring the dialog in front of the browser
        'set fs to choose file with prompt "Choose stream videos to clip" of type {"public.movie"} '
        'with multiple selections allowed',
        'set out to ""',
        'repeat with f in fs',
        'set out to out & POSIX path of f & linefeed',
        'end repeat',
        'return out'])
    return {"paths": [p for p in out.splitlines() if p.strip()]}


@app.post("/api/pick-folder")
async def pick_folder():
    out = await _osascript(['activate', 'return POSIX path of (choose folder with prompt "Choose the export folder")'])
    return {"path": out}


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/api/health")
def get_health():
    return {"checks": health.run()}


@app.post("/api/health/test-claude")
def test_claude():
    try:
        return ai.test_prompt()
    except ai.AIError as e:
        return JSONResponse({"ok": False, "detail": str(e), "code": e.code}, status_code=200)


@app.post("/api/health/download-model")
def download_model_job():
    repo = pipeline.model_repo(config.load_settings())
    existing = db.row("SELECT id FROM jobs WHERE kind='model' AND status IN ('queued','running')")
    return {"job_id": existing["id"] if existing else jobs.enqueue("model", payload={"repo": repo})}


# ---------------------------------------------------------------------------
# Sources (videos)
# ---------------------------------------------------------------------------

def _new_source(kind: str, title: str, opts: dict, **extra) -> dict:
    s = config.load_settings()
    sid = time.strftime("%y%m%d") + "-" + db.new_id()[:6]
    camp = opts.get("campaign_id") or s.get("active_campaign")
    cd = s["clip_defaults"]
    sec_a = opts.get("section_start")
    sec_b = opts.get("section_end")
    row = {
        "id": sid, "title": title.strip()[:200] or "Untitled video", "kind": kind, "campaign_id": camp,
        "layout_id": opts.get("layout_id") or None,
        "prompt": (opts.get("prompt") or "").strip()[:500],
        "clip_count": int(opts.get("count") or cd["count"]),
        "min_len": float(opts.get("min_len") or cd["min_len"]),
        "max_len": float(opts.get("max_len") or cd["max_len"]),
        "use_chat": 1 if opts.get("use_chat", cd.get("use_chat", True)) else 0,
        "section_start": float(sec_a) if sec_a not in (None, "") else None,
        "section_end": float(sec_b) if sec_b not in (None, "") else None,
        "status": "queued", "meta": {}, "word_edits": {}, "created_at": db.now(), "updated_at": db.now(), **extra,
    }
    if row["min_len"] >= row["max_len"]:
        err(400, "The shortest clip length must be less than the longest.")
    db.insert("sources", row)
    jobs.enqueue("process", sid)
    if camp and camp != s.get("active_campaign"):
        config.update_settings(lambda st: st.__setitem__("active_campaign", camp))
    return db.source(sid)


def parse_time(v) -> float | None:
    """'1:02:03', '62:03', '3723' -> seconds."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    parts = [p for p in str(v).strip().split(":")]
    try:
        total = 0.0
        for p in parts:
            total = total * 60 + float(p)
        return total
    except ValueError:
        err(400, f"Couldn't read the time \"{v}\". Use h:mm:ss, like 1:05:00.")


@app.post("/api/sources/youtube")
def add_youtube(body: dict = Body(...)):
    url = (body.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        err(400, "Paste a full link that starts with https://")
    body["section_start"] = parse_time(body.get("section_start"))
    body["section_end"] = parse_time(body.get("section_end"))
    if body["section_start"] is not None and body["section_end"] is not None and body["section_end"] <= body["section_start"]:
        err(400, "The section's end time must be after its start time.")
    return _new_source("youtube", body.get("title") or "YouTube video", body, url=url)


@app.post("/api/sources/path")
def add_path(body: dict = Body(...)):
    added = []
    for raw in body.get("paths") or [body.get("path")]:
        p = Path((raw or "").strip().strip("'\"")).expanduser()
        if not p.exists() or not p.is_file():
            err(400, f"No file at {p}")
        if p.suffix.lower() not in VIDEO_EXTS:
            err(400, f"{p.name} doesn't look like a video (mp4, mov, mkv, …).")
        added.append(_new_source("file", p.stem, body, path=str(p)))
    return {"sources": added}


@app.put("/api/sources/upload")
async def upload(request: Request, name: str, opts: str = "{}"):
    """Drag-and-drop: the browser streams the file here; we write it straight to disk."""
    options = json.loads(opts or "{}")
    safe = re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "video.mp4"
    if Path(safe).suffix.lower() not in VIDEO_EXTS:
        err(400, f"{safe} doesn't look like a video (mp4, mov, mkv, …).")
    folder = config.sub("uploads")
    dest = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}"
    tmp = dest.with_suffix(dest.suffix + ".part")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                size += len(chunk)
    except Exception:
        tmp.unlink(missing_ok=True)
        err(400, "The upload was interrupted. Try again, or use Choose file… to add it without copying.")
    if size == 0:
        tmp.unlink(missing_ok=True)
        err(400, "The uploaded file was empty.")
    tmp.replace(dest)
    return _new_source("upload", Path(safe).stem, options, path=str(dest))


def _source_summary(s: dict) -> dict:
    counts = db.row("SELECT COUNT(*) n, SUM(status='approved') a, SUM(status='pending') p FROM clips WHERE source_id=?",
                    (s["id"],)) or {}
    exported = db.row("SELECT COUNT(DISTINCT clip_id) n FROM exports WHERE source_id=?", (s["id"],)) or {}
    job = db.row("SELECT * FROM jobs WHERE source_id=? AND kind IN ('process','analyze') ORDER BY created_at DESC LIMIT 1",
                 (s["id"],))
    thumb = config.projects_dir() / s["id"] / "thumb.jpg"
    out = {k: s.get(k) for k in ("id", "title", "kind", "url", "channel", "duration", "width", "height", "fps",
                                 "campaign_id", "layout_id", "prompt", "clip_count", "min_len", "max_len", "status",
                                 "error", "created_at", "path", "section_start", "section_end")}
    out.update({"clips": counts.get("n") or 0, "approved": counts.get("a") or 0, "pending": counts.get("p") or 0,
                "exported": exported.get("n") or 0, "thumb": thumb.exists(),
                "warnings": (s.get("meta") or {}).get("warnings", []),
                "job": _job_view(job) if job else None})
    return out


@app.get("/api/sources")
def list_sources():
    return {"sources": [_source_summary(s) for s in db.rows("SELECT * FROM sources ORDER BY created_at DESC")]}


def _source_or_404(sid: str) -> dict:
    s = db.source(sid)
    if not s:
        err(404, "That video isn't in your library any more.")
    return s


@app.get("/api/sources/{sid}")
def get_source(sid: str):
    s = _source_or_404(sid)
    return {"source": _source_summary(s), "clips": db.clips_for(sid),
            "has_transcript": bool(s.get("transcript_key"))}


@app.patch("/api/sources/{sid}")
def patch_source(sid: str, body: dict = Body(...)):
    _source_or_404(sid)
    allowed = {k: body[k] for k in ("title", "campaign_id", "layout_id", "prompt") if k in body}
    db.update("sources", sid, allowed)
    return _source_summary(db.source(sid))


@app.post("/api/sources/{sid}/facecam")
def detect_facecam(sid: str):
    """Look for the facecam again and switch this video to a matching split layout if one is found."""
    s = _source_or_404(sid)
    if not s.get("width") or not s.get("duration"):
        err(400, "This video is still being read. Try again once it has finished processing.")
    if not facecam.available():
        err(400, "Facecam detection needs OpenCV. Close Clipzeft, run bash setup.sh, then start it again.")
    try:
        found = pipeline.auto_layout(s)
    except media.MediaError as e:
        err(400, str(e))
    return {**found, "source": _source_summary(db.source(sid))}


@app.delete("/api/sources/{sid}")
def delete_source(sid: str):
    s = _source_or_404(sid)
    for j in db.rows("SELECT id FROM jobs WHERE source_id=? AND status IN ('queued','running')", (sid,)):
        jobs.cancel(j["id"])
    db.execute("DELETE FROM clips WHERE source_id=?", (sid,))
    db.execute("DELETE FROM sources WHERE id=?", (sid,))
    shutil.rmtree(config.projects_dir() / sid, ignore_errors=True)
    if s["kind"] == "upload" and s.get("path"):  # our own copy; the original stays where it was
        Path(s["path"]).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/sources/{sid}/analyze")
def reanalyze(sid: str, body: dict = Body(default={})):
    s = _source_or_404(sid)
    if not s.get("transcript_key"):
        err(400, "This video hasn't been transcribed yet.")
    return {"job_id": jobs.enqueue("analyze", sid, body)}


@app.post("/api/sources/{sid}/reprocess")
def reprocess(sid: str):
    _source_or_404(sid)
    db.update("sources", sid, {"status": "queued", "error": None})
    return {"job_id": jobs.enqueue("process", sid)}


@app.get("/api/sources/{sid}/video")
def source_video(sid: str):
    return FileResponse(media.playable_path(_source_or_404(sid)), media_type="video/mp4")


@app.get("/api/sources/{sid}/thumb")
def source_thumb(sid: str):
    p = config.projects_dir() / sid / "thumb.jpg"
    if not p.exists():
        err(404, "No thumbnail yet.")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/sources/{sid}/frame")
def source_frame(sid: str, t: float = 0.0):
    s = _source_or_404(sid)
    t = round(max(0.0, min(t, float(s.get("duration") or t))), 1)
    dest = config.cache_dir("frames") / f"{sid}-{t:.1f}.jpg"
    media.grab_frame(media.source_media_path(s), t, dest, width=1280)
    return FileResponse(dest, media_type="image/jpeg")


@app.get("/api/sources/{sid}/words")
def source_words(sid: str, start: float, end: float):
    s = _source_or_404(sid)
    words = transcripts.words(s)
    edits = s.get("word_edits") or {}
    out = []
    for i, w in edit.words_in(words, start, end):
        cur = edits.get(str(i))
        out.append({"i": i, "s": w[0], "e": w[1], "o": w[2], "t": w[2] if cur is None else cur,
                    "hidden": cur == "", "edited": cur is not None and cur != ""})
    return {"words": out}


@app.patch("/api/sources/{sid}/words")
def patch_words(sid: str, body: dict = Body(...)):
    s = _source_or_404(sid)
    edits = dict(s.get("word_edits") or {})
    for k, v in (body.get("edits") or {}).items():
        if v is None:
            edits.pop(str(k), None)
        else:
            edits[str(k)] = str(v).strip()[:60]
    db.update("sources", sid, {"word_edits": edits})
    return {"ok": True, "count": len(edits)}


@app.post("/api/sources/{sid}/replace")
def replace_words(sid: str, body: dict = Body(...)):
    """Find & replace a word everywhere in this video's transcript (keeps punctuation)."""
    s = _source_or_404(sid)
    find = (body.get("find") or "").strip()
    repl = (body.get("replace") or "").strip()
    if not find:
        err(400, "Type the word to find.")
    words = transcripts.words(s)
    edits = dict(s.get("word_edits") or {})
    pat = re.compile(r"^(\W*)" + re.escape(find) + r"(\W*)$", re.I)
    n = 0
    for i, w in enumerate(words):
        cur = edits.get(str(i), w[2])
        m = pat.match(cur or "")
        if m:
            edits[str(i)] = f"{m.group(1)}{repl}{m.group(2)}" if repl else ""
            n += 1
    db.update("sources", sid, {"word_edits": edits})
    return {"replaced": n}


@app.get("/api/sources/{sid}/signals")
def source_signals(sid: str, start: float, end: float):
    s = _source_or_404(sid)
    sig = transcripts.signals(s)
    step = sig.get("loud_step", 0.5)
    loud = sig.get("loud") or []
    i0, i1 = max(0, int(start / step)), min(len(loud), int(end / step) + 1)
    return {"step": step, "start": i0 * step, "loud": loud[i0:i1]}


# ---------------------------------------------------------------------------
# Clips
# ---------------------------------------------------------------------------

def _clip_or_404(cid: str) -> dict:
    c = db.clip(cid)
    if not c:
        err(404, "That clip no longer exists.")
    return c


@app.patch("/api/clips/{cid}")
def patch_clip(cid: str, body: dict = Body(...)):
    c = _clip_or_404(cid)
    vals = {}
    for k in ("status", "heading", "caption"):
        if k in body:
            vals[k] = body[k]
    if "status" in vals and vals["status"] not in ("pending", "approved", "rejected"):
        err(400, "Unknown status.")
    if "start" in body or "end" in body:
        src = db.source(c["source_id"])
        s = float(body.get("start", c["start"]))
        e = float(body.get("end", c["end"]))
        s = max(0.0, s)
        e = min(float(src.get("duration") or e), e)
        if e - s < 1.0:
            err(400, "A clip needs to be at least 1 second long.")
        vals.update({"start": round(s, 3), "end": round(e, 3)})
    if "style" in body:
        st = dict(c.get("style") or {})
        for k, v in (body["style"] or {}).items():
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
        vals["style"] = st
    if "emojis" in body:
        vals["emojis"] = {str(k): v for k, v in (body["emojis"] or {}).items() if v}
    db.update("clips", cid, vals)
    return db.clip(cid)


@app.post("/api/clips/bulk-style")
def bulk_style(body: dict = Body(...)):
    n = 0
    for cid in body.get("clip_ids") or []:
        c = db.clip(cid)
        if not c:
            continue
        st = dict(c.get("style") or {})
        for k, v in (body.get("style") or {}).items():
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
        db.update("clips", cid, {"style": st})
        n += 1
    return {"updated": n}


@app.post("/api/clips/{cid}/reset-times")
def reset_times(cid: str):
    c = _clip_or_404(cid)
    db.update("clips", cid, {"start": c["ai_start"], "end": c["ai_end"]})
    return db.clip(cid)


@app.get("/api/clips/{cid}/overlays")
def clip_overlays(cid: str):
    c = _clip_or_404(cid)
    s = db.source(c["source_id"])
    return render.preview_manifest(c, s)


@app.get("/api/overlays/{key}/{name}")
def overlay_file(key: str, name: str):
    if not re.fullmatch(r"[a-f0-9]{14}", key) or not re.fullmatch(r"[\w.\-]+\.png", name):
        err(404, "Not found")
    p = config.cache_dir("overlays") / key / name
    if not p.exists():
        err(404, "Not found")
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/clips/{cid}/preview")
def clip_preview(cid: str):
    _clip_or_404(cid)
    return {"job_id": jobs.enqueue("preview", None, {"clip_id": cid})}


@app.get("/api/clips/{cid}/preview.mp4")
def clip_preview_file(cid: str):
    p = config.cache_dir("previews") / f"{cid}.mp4"
    if not p.exists():
        err(404, "No preview rendered yet.")
    return FileResponse(p, media_type="video/mp4")


@app.post("/api/export")
def export(body: dict = Body(...)):
    ids = [i for i in (body.get("clip_ids") or []) if db.clip(i)]
    if not ids:
        err(400, "Pick at least one clip to export.")
    return {"job_id": jobs.enqueue("export", None, {"clip_ids": ids})}


# ---------------------------------------------------------------------------
# Exports + post log
# ---------------------------------------------------------------------------

@app.get("/api/exports")
def list_exports():
    out = []
    for x in db.rows("SELECT * FROM exports ORDER BY created_at DESC LIMIT 300"):
        x["exists"] = Path(x["path"]).exists()
        x["file_name"] = Path(x["path"]).name
        src = db.source(x["source_id"]) if x.get("source_id") else None
        x["source_title"] = (src or {}).get("title", "")
        x["posts"] = db.rows("SELECT * FROM posts WHERE export_id=? ORDER BY posted_at", (x["id"],))
        out.append(x)
    return {"exports": out}


def _export_or_404(xid: str) -> dict:
    x = db.row("SELECT * FROM exports WHERE id=?", (xid,))
    if not x:
        err(404, "That export isn't in the list any more.")
    return x


@app.get("/api/exports/{xid}/video")
def export_video(xid: str):
    x = _export_or_404(xid)
    if not Path(x["path"]).exists():
        err(404, "The exported file was moved or deleted.")
    return FileResponse(x["path"], media_type="video/mp4")


@app.get("/api/exports/{xid}/poster")
def export_poster(xid: str):
    x = _export_or_404(xid)
    if not x.get("poster_path") or not Path(x["poster_path"]).exists():
        err(404, "No poster")
    return FileResponse(x["poster_path"], media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/exports/{xid}/reveal")
def reveal_export(xid: str):
    x = _export_or_404(xid)
    if not Path(x["path"]).exists():
        err(404, "The exported file was moved or deleted.")
    subprocess.run(["open", "-R", x["path"]])
    return {"ok": True}


@app.delete("/api/exports/{xid}")
def delete_export(xid: str, delete_file: bool = False):
    x = _export_or_404(xid)
    if delete_file:
        for k in ("path", "text_path"):
            if x.get(k):
                Path(x[k]).unlink(missing_ok=True)
    db.execute("DELETE FROM exports WHERE id=?", (xid,))
    return {"ok": True}


@app.patch("/api/exports/{xid}")
def patch_export(xid: str, body: dict = Body(...)):
    """Schedule (or unschedule with null) when you plan to post this clip."""
    _export_or_404(xid)
    if "scheduled_at" in body:
        ts = body["scheduled_at"]
        db.update("exports", xid, {"scheduled_at": float(ts) if ts is not None else None, "schedule_notified": 0})
    return db.row("SELECT * FROM exports WHERE id=?", (xid,))


@app.post("/api/exports/{xid}/autopilot-skip")
def autopilot_skip(xid: str):
    """Stop Autopilot posting this clip."""
    _export_or_404(xid)
    autopilot.skip(xid)
    return db.row("SELECT * FROM exports WHERE id=?", (xid,))


# ---------------------------------------------------------------------------
# Autopilot
# ---------------------------------------------------------------------------

@app.get("/api/autopilot")
def autopilot_status():
    return autopilot.status()


@app.post("/api/autopilot/check")
def autopilot_check():
    if not autopilot.ap_settings().get("enabled"):
        err(400, "Switch Autopilot on in Settings first.")
    if not autopilot.active_campaigns():
        err(400, "Switch Autopilot on for at least one campaign and add its creator channels.")
    if autopilot.state["checking"]:
        return {"ok": True, "already": True}
    autopilot.state["checking"] = True
    threading.Thread(target=autopilot.check_channels, daemon=True).start()
    return {"ok": True}


@app.post("/api/autopilot/instagram")
def autopilot_instagram(body: dict = Body(default={})):
    """Save (optionally) and test the Instagram token; remembers which account it posts as."""
    s = config.load_settings()
    ig = {**(s.get("instagram") or {})}
    if body.get("token"):
        ig["token"] = body["token"].strip()
    if body.get("login") in ("instagram", "facebook"):
        ig["login"] = body["login"]
    try:
        who = social.ig_check(ig.get("token", ""), ig.get("login", "instagram"), ig.get("api_version") or "v24.0")
    except social.PostError as e:
        err(400, str(e))
    ig.update(who)
    if body.get("token"):
        ig.update(refreshed_at=time.time(), expires_at=time.time() + 60 * 86400)
    config.update_settings(lambda st: st.__setitem__("instagram", ig))
    return {"username": who["username"], "user_id": who["user_id"]}


@app.post("/api/autopilot/instagram/disconnect")
def autopilot_instagram_off():
    config.update_settings(lambda st: st["instagram"].update(token="", user_id="", username=""))
    return {"ok": True}


@app.get("/api/autopilot/tiktok/connect")
def autopilot_tiktok_connect():
    try:
        return {"url": social.tt_authorize_url()}
    except social.PostError as e:
        err(400, str(e))


@app.get("/api/autopilot/tiktok/callback/", response_class=HTMLResponse)
def autopilot_tiktok_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    import html as _h
    if error or not code:
        msg = f"TikTok didn't connect: {error_description or error or 'no code returned'}"
    else:
        try:
            social.tt_finish_oauth(code, state)
            msg = "TikTok is connected to Clipzeft. You can close this tab."
        except social.PostError as e:
            msg = f"TikTok didn't connect: {e}"
    return f"<!doctype html><meta charset=utf-8><title>Clipzeft</title><p style='font:16px system-ui;margin:40px'>{_h.escape(msg)}</p>"


@app.post("/api/autopilot/tiktok/disconnect")
def autopilot_tiktok_off():
    config.update_settings(lambda st: st["tiktok"].update(access_token="", refresh_token="", open_id=""))
    return {"ok": True}


@app.post("/api/posts")
def add_post(body: dict = Body(...)):
    x = _export_or_404(body.get("export_id", ""))
    now = time.time()
    pid = db.new_id("p")
    db.insert("posts", {
        "id": pid, "export_id": x["id"], "clip_id": x["clip_id"], "campaign_id": x.get("campaign_id"),
        "platform": body.get("platform") or "",
        "url": (body.get("url") or "").strip(), "posted_at": now,
        "submit_by": now + posts.SUBMIT_WINDOW if body.get("timer", True) else None,
        "submitted_at": None, "reminders_sent": 0, "notes": body.get("notes") or "",
    })
    return db.row("SELECT * FROM posts WHERE id=?", (pid,))


@app.patch("/api/posts/{pid}")
def patch_post(pid: str, body: dict = Body(...)):
    p = db.row("SELECT * FROM posts WHERE id=?", (pid,))
    if not p:
        err(404, "Post not found.")
    vals = {k: body[k] for k in ("url", "notes", "platform") if k in body}
    if "submitted" in body:
        vals["submitted_at"] = time.time() if body["submitted"] else None
    db.update("posts", pid, vals)
    return db.row("SELECT * FROM posts WHERE id=?", (pid,))


@app.delete("/api/posts/{pid}")
def delete_post(pid: str):
    db.execute("DELETE FROM posts WHERE id=?", (pid,))
    return {"ok": True}


@app.get("/api/posts")
def list_posts():
    rows = db.rows("SELECT p.*, x.heading, x.path FROM posts p LEFT JOIN exports x ON x.id = p.export_id "
                   "ORDER BY p.posted_at DESC LIMIT 500")
    return {"posts": rows}


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    jobs.cancel(jid)
    return {"ok": True}


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str):
    j = db.job(jid)
    if j and j.get("source_id") and j["kind"] in ("process", "analyze"):
        db.update("sources", j["source_id"], {"status": "queued", "error": None})
    return {"job_id": jobs.retry(jid)}


@app.post("/api/jobs/{jid}/dismiss")
def dismiss_job(jid: str):
    db.update("jobs", jid, {"finished_at": 1})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Style samples for the settings editor
# ---------------------------------------------------------------------------

@app.post("/api/style-sample")
def style_sample(body: dict = Body(...)):
    from PIL import Image
    kind = body.get("kind", "caption")
    style = body.get("style") or {}
    scale = float(body.get("scale", 0.5))
    bg = Image.new("RGBA", (int(1080 * scale), int(560 * scale)), (36, 37, 33, 255))
    if kind == "heading":
        out = captions.render_heading(body.get("text") or "He pulls off the *1v4 clutch*", {**style, "position": 0.06}, scale)
        if out:
            img, x, y = out
            bg.alpha_composite(img, (max(0, x), max(0, y)))
    else:
        text = body.get("text") or "no way he hit that shot"
        ws = text.split()
        words = [{"text": w, "start": i * 0.3, "end": i * 0.3 + 0.3, "emoji": "🔥" if i == 1 and style.get("emoji") else ""}
                 for i, w in enumerate(ws)]
        st = {**style, "position": 0.15}
        r = captions.CaptionRenderer(st, scale)
        pages = captions.paginate(words, st, 10)
        if pages:
            img = r.render_page(pages[0], min(1, len(pages[0].words) - 1),
                                [i for i, w in enumerate(pages[0].words) if w.get("emoji")])
            bg.alpha_composite(img, (0, max(0, int(r.band_top * scale) - 0)))
    buf = io.BytesIO()
    bg.convert("RGB").save(buf, "JPEG", quality=88)
    return Response(buf.getvalue(), media_type="image/jpeg")
