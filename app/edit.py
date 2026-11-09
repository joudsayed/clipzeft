"""Clip timeline helpers: dead-air trimming, time mapping, caption words, zooms.

"Source time" is a position in the original video. "Output time" is a position
in the exported clip (which starts at 0 and may have silent gaps removed).
"""
from __future__ import annotations

import numpy as np


def words_in(words: list[list], start: float, end: float) -> list[tuple[int, list]]:
    """(global_index, word) for words overlapping [start, end]. words are [s, e, text, prob]."""
    out = []
    # words are sorted by start; binary search for speed on long transcripts
    lo, hi = 0, len(words)
    while lo < hi:
        mid = (lo + hi) // 2
        if words[mid][1] < start:
            lo = mid + 1
        else:
            hi = mid
    i = lo
    while i < len(words) and words[i][0] < end:
        if words[i][1] > start:
            out.append((i, words[i]))
        i += 1
    return out


def keep_pieces(words: list[list], start: float, end: float, trim_silence: bool,
                gap: float = 0.7, pad: float = 0.18, edits: dict | None = None) -> list[tuple[float, float]]:
    """Parts of [start, end] to keep. With trim_silence, pauses longer than `gap` are cut down."""
    if not trim_silence:
        return [(start, end)]
    edits = edits or {}
    spoken = [(w[0], w[1]) for i, w in words_in(words, start, end) if edits.get(str(i), None) != ""]
    pieces = []
    cur = start
    prev_end = start
    for ws, we in spoken:
        if ws - prev_end > gap:
            cut_from, cut_to = prev_end + pad, ws - pad
            if cut_to - cut_from > 0.25:
                if cut_from - cur > 0.05:
                    pieces.append((cur, cut_from))
                cur = cut_to
        prev_end = max(prev_end, we)
    if end - prev_end > gap + pad + 0.25 and prev_end > cur:
        pieces.append((cur, prev_end + pad))
    else:
        pieces.append((cur, end))
    return [(round(a, 3), round(b, 3)) for a, b in pieces if b - a > 0.05] or [(start, end)]


def to_output(t: float, pieces: list[tuple[float, float]]) -> float | None:
    """Map a source time to output time (None if it falls in a removed gap)."""
    acc = 0.0
    for a, b in pieces:
        if t < a:
            return None
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return None


def output_duration(pieces) -> float:
    return sum(b - a for a, b in pieces)


def caption_words(words: list[list], pieces, edits: dict, emojis: dict) -> list[dict]:
    """Words for the captions, in output time, with your edits and emoji applied."""
    start, end = pieces[0][0], pieces[-1][1]
    out = []
    for i, w in words_in(words, start, end):
        text = edits.get(str(i), w[2])
        if text is None or text.strip() == "":
            continue  # hidden word
        s = to_output(max(w[0], start), pieces)
        e = to_output(min(w[1], end), pieces)
        if s is None and e is None:
            continue
        if s is None:
            s = max(0.0, (e or 0) - 0.15)
        if e is None:
            e = s + max(0.1, w[1] - w[0])
        out.append({"i": i, "text": text, "start": round(s, 3), "end": round(max(e, s + 0.05), 3),
                    "emoji": emojis.get(str(i), "")})
    # keep monotonic
    for a, b in zip(out, out[1:]):
        if b["start"] < a["start"]:
            b["start"] = a["start"]
        if a["end"] > b["start"]:
            a["end"] = max(a["start"] + 0.03, b["start"])
    return out


def reaction_moments(loud: list[float] | None, step: float, start: float, end: float,
                     pieces, max_events: int = 2) -> list[float]:
    """Output times of the loudest spikes (big reactions) inside the clip, for punch-in zooms."""
    if not loud:
        return []
    arr = np.asarray(loud, dtype=np.float32)
    i0, i1 = int(start / step), int(end / step)
    if i1 - i0 < 4:
        return []
    seg = arr[i0:i1]
    base = float(np.median(seg))
    order = np.argsort(seg)[::-1]
    picked: list[float] = []
    for idx in order:
        if seg[idx] - base < 7.0:  # needs to be ~7 dB louder than the clip's typical level
            break
        t_src = start + idx * step
        t_out = to_output(t_src, pieces)
        if t_out is None or t_out < 1.0:
            continue
        if all(abs(t_out - p) > 5.0 for p in picked):
            picked.append(round(float(max(0.0, t_out - 0.15)), 2))
        if len(picked) >= max_events:
            break
    return sorted(picked)


def snap_start(words: list[list], t: float, window: float = 3.0) -> float:
    """Move a clip start to the beginning of a phrase (never mid-word)."""
    near = words_in(words, t - window, t + window)
    if not near:
        return max(0.0, t)
    # prefer a word that starts a phrase (pause before it) at or just before t
    best = None
    for k, (i, w) in enumerate(near):
        prev_end = words[i - 1][1] if i > 0 else -10
        phrase_start = (w[0] - prev_end) > 0.35 or (i > 0 and words[i - 1][2].rstrip()[-1:] in ".?!")
        dist = abs(w[0] - t) + (0 if phrase_start else 1.2) + (0.3 if w[0] > t + 0.5 else 0)
        if best is None or dist < best[0]:
            best = (dist, i, w)
    _, i, w = best
    prev_end = words[i - 1][1] if i > 0 else 0.0
    return round(max(prev_end + 0.02, w[0] - 0.12, 0.0), 3)


def snap_end(words: list[list], t: float, window: float = 4.0) -> float:
    """Move a clip end to the end of a sentence/phrase (never mid-word)."""
    near = words_in(words, t - window, t + window)
    if not near:
        return t
    best = None
    for i, w in near:
        nxt_start = words[i + 1][0] if i + 1 < len(words) else w[1] + 10
        phrase_end = w[2].rstrip()[-1:] in ".?!" or (nxt_start - w[1]) > 0.45
        dist = abs(w[1] - t) + (0 if phrase_end else 1.5)
        if best is None or dist < best[0]:
            best = (dist, i, w)
    _, i, w = best
    nxt_start = words[i + 1][0] if i + 1 < len(words) else w[1] + 1
    return round(min(w[1] + 0.3, max(w[1] + 0.05, nxt_start - 0.05)), 3)
