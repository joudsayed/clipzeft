"""SQLite storage for sources (videos), clips, jobs, exports and the post log.

The database lives at ~/Clipzeft/library.db. Columns ending in _json hold
JSON text; row() / rows() decode them into Python objects automatically.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,              -- 'file' | 'upload' | 'youtube'
    url TEXT,                        -- YouTube link when kind = youtube
    path TEXT,                       -- the video file we read from
    preview_path TEXT,               -- browser-playable copy, if the original isn't
    channel TEXT,
    duration REAL, width INTEGER, height INTEGER, fps REAL,
    fingerprint TEXT,
    campaign_id TEXT,
    layout_id TEXT,
    prompt TEXT DEFAULT '',
    clip_count INTEGER, min_len REAL, max_len REAL,
    use_chat INTEGER DEFAULT 1,
    section_start REAL, section_end REAL,
    status TEXT DEFAULT 'queued',    -- queued | working | ready | error
    error TEXT,
    transcript_key TEXT,
    word_edits_json TEXT DEFAULT '{}',   -- {word_index: "new text" | ""(hidden)}
    meta_json TEXT DEFAULT '{}',         -- warnings, upload date, chat info, ...
    created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    rank INTEGER,
    start REAL, end REAL,
    ai_start REAL, ai_end REAL,
    score INTEGER,
    heading TEXT, reason TEXT, caption TEXT,
    status TEXT DEFAULT 'pending',   -- pending | approved | rejected
    emojis_json TEXT DEFAULT '{}',   -- {word_index: "emoji"}
    style_json TEXT DEFAULT '{}',    -- per-clip layout / caption / heading choices
    created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS clips_source ON clips(source_id);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- process | analyze | export | model
    source_id TEXT,
    payload_json TEXT DEFAULT '{}',
    status TEXT DEFAULT 'queued',    -- queued | running | done | error | cancelled
    stage TEXT, progress REAL DEFAULT 0, message TEXT, error TEXT,
    priority INTEGER DEFAULT 5,
    created_at REAL, started_at REAL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS exports (
    id TEXT PRIMARY KEY,
    clip_id TEXT, source_id TEXT, campaign_id TEXT,
    path TEXT, text_path TEXT, poster_path TEXT,
    heading TEXT, post_text TEXT,
    duration REAL,
    scheduled_at REAL,               -- when you plan to post it (the calendar on the Library page)
    schedule_notified INTEGER DEFAULT 0,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    export_id TEXT, clip_id TEXT, campaign_id TEXT,
    platform TEXT, url TEXT DEFAULT '',
    posted_at REAL, submit_by REAL, submitted_at REAL,
    reminders_sent INTEGER DEFAULT 0,
    notes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS autopilot_seen (
    key TEXT PRIMARY KEY,            -- campaign_id:video_id
    campaign_id TEXT, channel_url TEXT, video_id TEXT, title TEXT,
    seen_at REAL, taken INTEGER DEFAULT 0, source_id TEXT
);
"""


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(config.db_path(), check_same_thread=False, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA foreign_keys=OFF")
            _conn.executescript(SCHEMA)
            _migrate(_conn)
        return _conn


def _migrate(c: sqlite3.Connection) -> None:
    """Add columns that newer versions need to databases made by older versions."""
    cols = {r["name"] for r in c.execute("PRAGMA table_info(exports)")}
    if "scheduled_at" not in cols:
        c.execute("ALTER TABLE exports ADD COLUMN scheduled_at REAL")
    if "schedule_notified" not in cols:
        c.execute("ALTER TABLE exports ADD COLUMN schedule_notified INTEGER DEFAULT 0")
    if "autopilot" not in cols:  # made and scheduled by Autopilot
        c.execute("ALTER TABLE exports ADD COLUMN autopilot INTEGER DEFAULT 0")
    if "autopost_json" not in cols:  # {platform: {status, url, error, ...}}
        c.execute("ALTER TABLE exports ADD COLUMN autopost_json TEXT DEFAULT '{}'")
    # Clipzeft no longer records which social account a clip was posted from.
    if "account" in {r["name"] for r in c.execute("PRAGMA table_info(posts)")}:
        c.execute("ALTER TABLE posts DROP COLUMN account")


def new_id(prefix: str = "") -> str:
    return prefix + secrets.token_hex(5)


def now() -> float:
    return time.time()


def _decode(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in list(d):
        if k.endswith("_json"):
            try:
                d[k[:-5]] = json.loads(d.pop(k) or "{}")
            except json.JSONDecodeError:
                d[k[:-5]] = {}
    return d


def _encode(values: dict) -> dict:
    """Turn {'meta': {...}} into {'meta_json': '...'} for JSON columns."""
    out = {}
    for k, v in values.items():
        if k in ("meta", "word_edits", "emojis", "style", "payload", "autopost"):
            out[k + "_json"] = json.dumps(v, ensure_ascii=False)
        else:
            out[k] = v
    return out


def rows(sql: str, params=()) -> list[dict]:
    with _lock:
        return [_decode(r) for r in conn().execute(sql, params).fetchall()]


def row(sql: str, params=()) -> dict | None:
    with _lock:
        return _decode(conn().execute(sql, params).fetchone())


def execute(sql: str, params=()) -> None:
    with _lock:
        conn().execute(sql, params)


def insert(table: str, values: dict) -> None:
    values = _encode(values)
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))


def update(table: str, item_id: str, values: dict) -> None:
    if not values:
        return
    values = _encode(values)
    if table in ("sources", "clips"):
        values["updated_at"] = now()
    sets = ", ".join(f"{k} = ?" for k in values)
    execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), item_id))


# Convenience getters ---------------------------------------------------------

def source(sid: str) -> dict | None:
    return row("SELECT * FROM sources WHERE id = ?", (sid,))


def clip(cid: str) -> dict | None:
    return row("SELECT * FROM clips WHERE id = ?", (cid,))


def clips_for(sid: str) -> list[dict]:
    return rows("SELECT * FROM clips WHERE source_id = ? ORDER BY score DESC, start", (sid,))


def job(jid: str) -> dict | None:
    return row("SELECT * FROM jobs WHERE id = ?", (jid,))
