"""Loading cached transcripts and signals for a source (kept in a small memory cache)."""
from __future__ import annotations

import json
import threading
from collections import OrderedDict
from pathlib import Path

from . import config

_lock = threading.Lock()
_mem: "OrderedDict[str, object]" = OrderedDict()


def transcript_path(key: str) -> Path:
    return config.cache_dir("transcripts") / f"{key}.json"


def signals_path(source_id: str) -> Path:
    return config.projects_dir() / source_id / "signals.json"


def _cached_json(path: Path):
    k = f"{path}:{path.stat().st_mtime if path.exists() else 0}"
    with _lock:
        if k in _mem:
            _mem.move_to_end(k)
            return _mem[k]
    data = json.loads(path.read_text()) if path.exists() else None
    with _lock:
        _mem[k] = data
        while len(_mem) > 6:
            _mem.popitem(last=False)
    return data


def words(source: dict) -> list[list]:
    key = source.get("transcript_key")
    if not key:
        return []
    data = _cached_json(transcript_path(key))
    return (data or {}).get("words", [])


def signals(source: dict) -> dict:
    return _cached_json(signals_path(source["id"])) or {}
