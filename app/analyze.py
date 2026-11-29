"""Finding clip candidates: transcript + signals -> Claude -> validated, snapped clips."""
from __future__ import annotations

import hashlib
import json
import math

from . import ai, config, edit, prompts, signals as sig_mod

MAX_CHARS_PER_PART = 60000   # ~15k tokens: about an hour of stream talk per Claude call
OVERLAP_SECONDS = 60


def transcript_lines(words: list[list]) -> list[dict]:
    """Group words into short lines (sentence/pauses), adding gap lines for long silences."""
    lines: list[dict] = []
    cur: list[list] = []

    def flush():
        if cur:
            lines.append({"start": cur[0][0], "end": cur[-1][1], "text": " ".join(w[2] for w in cur)})
            cur.clear()

    prev_end = 0.0
    for w in words:
        gap = w[0] - prev_end
        if cur and (gap > 1.0 or len(cur) >= 18 or cur[-1][2].rstrip()[-1:] in ".?!"):
            flush()
        if gap >= 8 and prev_end > 0:
            lines.append({"start": prev_end, "end": w[0], "text": f"(no talking for {int(gap)}s)", "gap": True})
        cur.append(w)
        prev_end = max(prev_end, w[1])
    flush()
    return lines


def format_lines(lines: list[dict]) -> str:
    out = []
    for ln in lines:
        marks = f"   [{'; '.join(ln['marks'])}]" if ln.get("marks") else ""
        out.append(f"{ln['start']:.1f} | {ln['text']}{marks}")
    return "\n".join(out)


def split_parts(lines: list[dict]) -> list[list[dict]]:
    total_chars = sum(len(ln["text"]) + 12 for ln in lines)
    n = max(1, math.ceil(total_chars / MAX_CHARS_PER_PART))
    if n == 1:
        return [lines]
    t0, t1 = lines[0]["start"], lines[-1]["end"]
    span = (t1 - t0) / n
    parts = []
    for k in range(n):
        a = t0 + k * span - (OVERLAP_SECONDS if k else 0)
        b = t0 + (k + 1) * span
        parts.append([ln for ln in lines if a <= ln["start"] < b])
    return [p for p in parts if p]


def overlap_ratio(a, b) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    shorter = max(0.01, min(a[1] - a[0], b[1] - b[0]))
    return inter / shorter


def fit_length(words, start: float, end: float, min_len: float, max_len: float) -> tuple[float, float]:
    """Keep the clip inside the length range, ending on a phrase boundary where possible."""
    near = edit.words_in(words, start, start + max_len + 6)
    phrase_ends = []
    for i, w in near:
        nxt = words[i + 1][0] if i + 1 < len(words) else w[1] + 5
        if w[2].rstrip()[-1:] in ".?!" or nxt - w[1] > 0.45:
            phrase_ends.append(w[1])
    dur = end - start
    if dur > max_len:
        ok = [e for e in phrase_ends if start + min_len <= e + 0.3 <= start + max_len]
        end = (max(ok) + 0.3) if ok else start + max_len
    elif dur < min_len:
        ok = [e for e in phrase_ends if start + min_len <= e + 0.3 <= start + max_len]
        end = (min(ok) + 0.3) if ok else start + min_len
    return round(start, 3), round(min(end, start + max_len), 3)


def nearest_word(words, t: float, start: float, end: float) -> int | None:
    best = None
    for i, w in edit.words_in(words, start, end):
        d = abs(w[0] - t)
        if best is None or d < best[0]:
            best = (d, i)
    return best[1] if best and best[0] < 3 else None


def find_clips(source: dict, words: list[list], sig: dict, settings: dict, prompt: str, count: int,
               min_len: float, max_len: float, existing: list[dict], ctx=None) -> list[dict]:
    if not words:
        raise ai.AIError("The transcript is empty, so there's nothing for Claude to read. "
                         "Does the video have speech?", "empty")
    camp = config.campaign(settings, source.get("campaign_id"))
    lines = transcript_lines(words)
    sig_mod.annotate_lines(lines, sig or {})
    parts = split_parts(lines)
    duration = float(source.get("duration") or words[-1][1])
    candidates: list[dict] = []

    queue = list(parts)
    total = len(parts)
    k = -1
    while queue:
        part = queue.pop(0)
        k += 1
        a, b = part[0]["start"], part[-1]["end"]
        share = (b - a) / max(1.0, duration)
        want = max(3, math.ceil(count * share * 1.5)) if total > 1 else count + 2
        user = prompts.USER.format(
            title=source.get("title") or "stream",
            channel=f" by {source['channel']}" if source.get("channel") else "",
            part_start=int(a), part_end=int(b), count=want,
            focus=prompts.FOCUS.format(prompt=prompt.strip()) if prompt and prompt.strip() else "",
            min_len=int(min_len), max_len=int(max_len),
            rules=prompts.RULES.format(rules=camp["ai_rules"]) if camp.get("ai_rules") else "",
            transcript=format_lines(part),
        )
        part_label = f" (part {k + 1} of {total})" if total > 1 else ""
        if ctx:
            ctx.progress(0.1 + 0.8 * min(k, total - 1) / total, f"Asking Claude for clips{part_label}", force=True)

        def tick(elapsed, part_label=part_label):
            if ctx:
                m, sec = divmod(int(elapsed), 60)
                ctx.progress(None, f"Claude is reading the transcript{part_label}: {m}:{sec:02d} so far "
                                   "(usually 3–10 minutes for an hour of stream)")

        def validate(data, a=a, b=b):
            clips = data.get("clips") if isinstance(data, dict) else None
            if not isinstance(clips, list):
                raise ValueError("no clips list")
            good = []
            for c in clips:
                try:
                    s, e = float(c["start"]), float(c["end"])
                except (KeyError, TypeError, ValueError):
                    continue
                if e <= s or s < a - 30 or e > b + 90:
                    continue
                good.append(c)
            if clips and not good:
                raise ValueError("clip times were outside the transcript")
            return good

        key = hashlib.sha1((prompts.SYSTEM + user + settings["ai"].get("claude_model", "")
                           + settings["ai"].get("claude_effort", "")).encode()).hexdigest()[:16]
        cache = config.cache_dir("analysis") / f"{key}.json"
        if cache.exists():
            got = json.loads(cache.read_text())
        else:
            try:
                got = ai.ask(user, prompts.SYSTEM, prompts.SCHEMA, validate, settings,
                             log=(lambda m: ctx.progress(None, m)) if ctx else None,
                             proc_cb=ctx.register_any if ctx else None, tick=tick)
            except ai.AIError as e:
                # Claude Code ran out of room on this part: ask about each half instead.
                if e.code != "too_long" or len(part) < 120:
                    if e.code == "too_long":
                        raise ai.AIError("Claude couldn't fit this transcript even in small parts. Try a shorter "
                                         "section of the video, or set Settings → Claude → Thinking effort to Low.",
                                         "too_long") from e
                    raise
                mid = len(part) // 2
                queue[:0] = [part[:mid], part[mid:]]
                total += 1
                k -= 1
                if ctx:
                    ctx.progress(None, "That part was too long for Claude in one go. Splitting it in two…", force=True)
                continue
            cache.write_text(json.dumps(got))
        candidates.extend(got)

    # Snap to word boundaries, enforce length, dedupe, rank.
    cleaned: list[dict] = []
    for c in candidates:
        s = edit.snap_start(words, float(c["start"]))
        e = edit.snap_end(words, float(c["end"]))
        if e - s < 3:
            continue
        s, e = fit_length(words, s, e, min_len, max_len)
        emojis = {}
        for em in (c.get("emojis") or [])[:2]:
            idx = nearest_word(words, float(em.get("time", 0)), s, e)
            if idx is not None and em.get("emoji"):
                emojis[str(idx)] = em["emoji"].strip()[:4]
        cleaned.append({
            "start": s, "end": e, "ai_start": float(c["start"]), "ai_end": float(c["end"]),
            "score": max(1, min(100, int(c.get("score") or 50))),
            "heading": (c.get("heading") or "").strip().strip('"'),
            "reason": (c.get("reason") or "").strip(),
            "caption": (c.get("caption") or "").strip(),
            "emojis": emojis,
        })
    cleaned.sort(key=lambda c: -c["score"])
    kept: list[dict] = []
    taken = [(x["start"], x["end"]) for x in existing]
    for c in cleaned:
        if any(overlap_ratio((c["start"], c["end"]), t) > 0.4 for t in taken):
            continue
        kept.append(c)
        taken.append((c["start"], c["end"]))
        if len(kept) >= count:
            break
    return kept
