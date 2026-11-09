"""Extra signals that help pick moments: loudness spikes, chat spikes, laughter.

- Loudness: RMS level every 0.5 s from the 16 kHz audio (shouting, hype).
- Chat: messages per 5 s from YouTube's live chat replay, when available.
- Laughter: words like "haha"/"lmao" in the transcript.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

SR = 16000
LOUD_STEP = 0.5
CHAT_STEP = 5.0


def loudness(pcm: Path) -> list[float]:
    """dBFS per 0.5 s window, streamed from disk (works for very long videos)."""
    audio = np.memmap(pcm, dtype=np.int16, mode="r")
    win = int(SR * LOUD_STEP)
    n = len(audio) // win
    out = np.empty(n, dtype=np.float32)
    block = 2000  # windows per read
    for b in range(0, n, block):
        e = min(n, b + block)
        seg = np.asarray(audio[b * win:e * win], dtype=np.float32) / 32768.0
        rms = np.sqrt((seg.reshape(e - b, win) ** 2).mean(axis=1) + 1e-10)
        out[b:e] = 20 * np.log10(rms)
    return [round(float(x), 1) for x in out]


def local_excess(values: list[float], step: float, window_s: float = 60.0) -> np.ndarray:
    """How far each value sits above the rolling median of its neighbourhood."""
    arr = np.asarray(values, dtype=np.float32)
    if len(arr) == 0:
        return arr
    half = max(1, int(window_s / step / 2))
    # rolling median via strided blocks (approximate, fast)
    coarse = max(1, half // 4)
    meds = np.empty_like(arr)
    for i in range(0, len(arr), coarse):
        lo, hi = max(0, i - half), min(len(arr), i + half)
        meds[i:i + coarse] = np.median(arr[lo:hi])
    return arr - meds


_TOKEN_RE = re.compile(r"[A-Za-z0-9']+|[\U0001F300-\U0001FAFF]")


def parse_live_chat(path: Path, offset: float = 0.0, duration: float | None = None) -> dict:
    """Read yt-dlp's live_chat.json → counts per 5 s and the top words per bucket."""
    counts: Counter = Counter()
    words: dict[int, Counter] = {}
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            action = obj.get("replayChatItemAction") or {}
            ms = action.get("videoOffsetTimeMsec")
            if ms is None:
                continue
            t = int(ms) / 1000.0 - offset
            if t < 0 or (duration and t > duration):
                continue
            for act in action.get("actions", []):
                item = (act.get("addChatItemAction") or {}).get("item") or {}
                msg = item.get("liveChatTextMessageRenderer")
                if not msg:
                    continue
                b = int(t // CHAT_STEP)
                counts[b] += 1
                text = "".join(r.get("text", "") for r in (msg.get("message") or {}).get("runs", []))
                toks = [w.lower() for w in _TOKEN_RE.findall(text) if len(w) <= 12]
                words.setdefault(b, Counter()).update(set(toks[:6]))
    if not counts:
        return {"step": CHAT_STEP, "counts": [], "top": {}}
    n = max(counts) + 1
    arr = [counts.get(i, 0) for i in range(n)]
    top = {str(b): [w for w, _ in c.most_common(3)] for b, c in words.items()}
    return {"step": CHAT_STEP, "counts": arr, "top": top}


LAUGH_RE = re.compile(r"\b(ha(ha)+|ah(ah)+|lmao+|lmfao|lol+|hehe+|\(laughs?\)|\[laughter\])\b", re.I)


def build(pcm: Path, chat_file: Path | None, chat_offset: float, duration: float) -> dict:
    data = {"loud_step": LOUD_STEP, "loud": loudness(pcm)}
    if chat_file and chat_file.exists():
        try:
            data["chat"] = parse_live_chat(chat_file, chat_offset, duration)
        except Exception as e:  # chat is a bonus signal; never fail the job over it
            data["chat_error"] = str(e)
    return data


def annotate_lines(lines: list[dict], sig: dict) -> None:
    """Add short signal markers ('LOUD', 'CHAT x3: lol, w') to transcript lines in place."""
    loud = sig.get("loud") or []
    excess = local_excess(loud, LOUD_STEP) if loud else None
    chat = (sig.get("chat") or {}).get("counts") or []
    chat_top = (sig.get("chat") or {}).get("top") or {}
    chat_med = float(np.median([c for c in chat if c > 0])) if any(chat) else 0.0
    for ln in lines:
        marks = []
        if excess is not None and len(excess):
            i0, i1 = int(ln["start"] / LOUD_STEP), int(ln["end"] / LOUD_STEP) + 1
            peak = float(excess[i0:i1].max()) if i1 > i0 and i0 < len(excess) else 0.0
            if peak >= 12:
                marks.append("LOUD!!")
            elif peak >= 7:
                marks.append("LOUD")
        if chat and chat_med > 0:
            # chat reacts a few seconds late, so look 2–15 s after the line
            b0, b1 = int((ln["start"] + 2) / CHAT_STEP), int((ln["end"] + 15) / CHAT_STEP) + 1
            window = chat[b0:b1]
            if window:
                best = max(range(len(window)), key=lambda k: window[k])
                ratio = window[best] / chat_med
                if ratio >= 2.2:
                    tops = chat_top.get(str(b0 + best), [])
                    marks.append(f"CHAT x{ratio:.1f}" + (f": {', '.join(tops)}" if tops else ""))
        if LAUGH_RE.search(ln["text"]):
            marks.append("LAUGH")
        ln["marks"] = marks
