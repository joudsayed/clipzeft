"""A one-at-a-time job queue (fanless MacBook Airs throttle if we run heavy jobs in parallel).

Jobs live in the database, so the queue survives restarts: anything that was
running when the app stopped goes back to "queued" and resumes, reusing every
step that already finished (download, transcript, ...).

Priority: lower runs first. Quick previews (0) and exports (1) jump ahead of
processing new videos (5), because posting fast matters.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback

from . import db

log = logging.getLogger("clipzeft.jobs")

PRIORITY = {"preview": 0, "export": 1, "model": 2, "analyze": 4, "process": 5}


class JobCancelled(Exception):
    pass


class JobContext:
    def __init__(self, job_id: str):
        self.id = job_id
        self._cancel = threading.Event()
        self._procs: set = set()
        self._last_write = 0.0
        self._frac = 0.0
        self._msg = ""

    # progress -------------------------------------------------------------
    def progress(self, frac: float | None = None, message: str | None = None, force: bool = False):
        if frac is not None:
            self._frac = max(0.0, min(1.0, float(frac)))
        if message:
            self._msg = message
        now = time.time()
        if force or now - self._last_write > 0.4:
            self._last_write = now
            db.update("jobs", self.id, {"progress": self._frac, "message": self._msg})

    def stage(self, name: str, message: str = ""):
        self._frac = 0.0
        self._msg = message or name
        db.update("jobs", self.id, {"stage": name, "progress": 0.0, "message": self._msg})

    # cancellation ------------------------------------------------------------
    def register(self, proc):
        self._procs.add(proc)
        if self.cancelled():
            proc.kill()

    def unregister(self, proc):
        self._procs.discard(proc)

    def register_any(self, proc):
        """Register a process, or pass None when it has finished."""
        if proc is None:
            self._procs.clear()
        else:
            self.register(proc)

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancel(self):
        if self.cancelled():
            raise JobCancelled()

    def cancel(self):
        self._cancel.set()
        for p in list(self._procs):
            try:
                p.kill()
            except Exception:
                pass
        from .youtube import kill_child_ffmpeg
        kill_child_ffmpeg()  # a YouTube section download runs ffmpeg we didn't start ourselves


_handlers: dict = {}
_current: JobContext | None = None
_wake = threading.Event()
_started = False


def handler(kind: str):
    def deco(fn):
        _handlers[kind] = fn
        return fn
    return deco


def enqueue(kind: str, source_id: str | None = None, payload: dict | None = None) -> str:
    jid = db.new_id("j")
    db.insert("jobs", {
        "id": jid, "kind": kind, "source_id": source_id, "payload": payload or {},
        "status": "queued", "stage": "Waiting", "progress": 0, "message": "Waiting in the queue",
        "priority": PRIORITY.get(kind, 5), "created_at": db.now(),
    })
    _wake.set()
    return jid


def cancel(job_id: str) -> None:
    j = db.job(job_id)
    if not j:
        return
    if j["status"] == "queued":
        db.update("jobs", job_id, {"status": "cancelled", "finished_at": db.now(), "message": "Cancelled"})
    elif j["status"] == "running" and _current and _current.id == job_id:
        _current.cancel()


def retry(job_id: str) -> str | None:
    j = db.job(job_id)
    if not j or j["status"] not in ("error", "cancelled"):
        return None
    db.update("jobs", job_id, {"status": "queued", "error": None, "progress": 0, "message": "Waiting in the queue",
                               "stage": "Waiting", "finished_at": None})
    _wake.set()
    return job_id


_paused = threading.Event()


def pause() -> None:
    """Stop picking up new jobs (the running one, if any, carries on)."""
    _paused.set()


def resume() -> None:
    _paused.clear()
    _wake.set()


def current_id() -> str | None:
    return _current.id if _current else None


def _next_job() -> dict | None:
    return db.row("SELECT * FROM jobs WHERE status = 'queued' ORDER BY priority, created_at LIMIT 1")


def _run_one(job: dict) -> None:
    global _current
    ctx = JobContext(job["id"])
    _current = ctx
    db.update("jobs", job["id"], {"status": "running", "started_at": db.now(), "error": None})
    try:
        fn = _handlers[job["kind"]]
        fn(job, ctx)
        db.update("jobs", job["id"], {"status": "done", "progress": 1.0, "finished_at": db.now(),
                                      "message": ctx._msg or "Done"})
    except JobCancelled:
        db.update("jobs", job["id"], {"status": "cancelled", "finished_at": db.now(), "message": "Cancelled"})
        _on_fail(job, "Cancelled")
    except Exception as e:  # every failure becomes a readable message in the UI
        from .ai import AIError
        from .media import MediaError
        if ctx.cancelled():
            db.update("jobs", job["id"], {"status": "cancelled", "finished_at": db.now(), "message": "Cancelled"})
            _on_fail(job, "Cancelled")
        else:
            if isinstance(e, (AIError, MediaError)):
                msg = str(e)
            else:
                log.error("Job %s failed:\n%s", job["id"], traceback.format_exc())
                msg = f"Something unexpected went wrong: {e.__class__.__name__}: {e}. Details are in the terminal window."
            db.update("jobs", job["id"], {"status": "error", "error": msg, "finished_at": db.now()})
            _on_fail(job, msg)
    finally:
        _current = None


def _on_fail(job: dict, msg: str) -> None:
    if job.get("source_id") and job["kind"] in ("process", "analyze"):
        src = db.source(job["source_id"])
        if not src or src["status"] == "ready":
            return
        has_clips = db.row("SELECT 1 x FROM clips WHERE source_id = ?", (job["source_id"],))
        if job["kind"] == "analyze" and has_clips:
            # "Find more clips" failed, but the clips you already have are fine.
            db.update("sources", job["source_id"], {"status": "ready", "error": None})
        else:
            db.update("sources", job["source_id"], {"status": "error", "error": msg})


def _loop():
    while True:
        if _paused.is_set():
            time.sleep(0.5)
            continue
        try:
            job = _next_job()
        except Exception:
            log.exception("queue read failed")
            job = None
        if not job:
            _wake.wait(1.5)
            _wake.clear()
            continue
        _run_one(job)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    # Anything left "running" by a previous session goes back in the queue.
    db.execute("UPDATE jobs SET status = 'queued', message = 'Resuming after restart' WHERE status = 'running'")
    threading.Thread(target=_loop, daemon=True, name="job-worker").start()
