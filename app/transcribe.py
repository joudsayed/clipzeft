"""Local transcription with mlx-whisper (Apple Silicon), with word timestamps.

Runs as its own process (``python -m app.transcribe ...``) so the model's memory
is fully released afterwards and the web app stays responsive. It prints one
JSON object per line on stdout: {"progress": 0.42, "message": "..."} while
working and {"done": true} at the end.

Long videos are split into ~10 minute chunks at quiet moments, and every
finished chunk is saved, so a cancelled or crashed run picks up where it left
off instead of starting again.
"""
from __future__ import annotations

import argparse
import json
import sys
import types
from pathlib import Path

import numpy as np

SR = 16000
CHUNK_SECONDS = 600
SEARCH_SECONDS = 45  # look this far either side of each 10-minute mark for a quiet spot


def emit(**kw):
    print(json.dumps(kw), flush=True)


def choose_chunks(audio: np.ndarray) -> list[tuple[float, float]]:
    total = len(audio) / SR
    if total <= CHUNK_SECONDS * 1.3:
        return [(0.0, total)]
    cuts = [0.0]
    target = CHUNK_SECONDS
    while target < total - CHUNK_SECONDS * 0.3:
        lo = max(cuts[-1] + 60, target - SEARCH_SECONDS)
        hi = min(total - 30, target + SEARCH_SECONDS)
        seg = audio[int(lo * SR):int(hi * SR)].astype(np.float32)
        win = int(0.1 * SR)
        n = len(seg) // win
        if n > 4:
            rms = np.sqrt((seg[: n * win].reshape(n, win) ** 2).mean(axis=1))
            # quietest 0.4 s stretch
            smooth = np.convolve(rms, np.ones(4) / 4, mode="valid")
            best = lo + (int(np.argmin(smooth)) + 2) * 0.1
        else:
            best = target
        cuts.append(round(best, 2))
        target = best + CHUNK_SECONDS
    cuts.append(total)
    return list(zip(cuts[:-1], cuts[1:]))


def clean_words(result: dict, offset: float) -> list[list]:
    words = []
    for seg in result.get("segments", []):
        for w in seg.get("words", []) or []:
            text = (w.get("word") or "").strip()
            if not text:
                continue
            s = float(w.get("start", 0)) + offset
            e = float(w.get("end", s)) + offset
            words.append([round(s, 3), round(max(e, s + 0.02), 3), text, round(float(w.get("probability", 1)), 3)])
    return words


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pcm", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--language", default="en")
    ap.add_argument("--prompt", default="")
    a = ap.parse_args()

    import mlx_whisper
    import importlib
    T = importlib.import_module("mlx_whisper.transcribe")

    audio = np.memmap(a.pcm, dtype=np.int16, mode="r")
    total = len(audio) / SR
    chunks = choose_chunks(audio)
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    done_secs = 0.0
    state = {"chunk_start": 0.0, "chunk_len": 1.0}

    class Bar:  # replaces tqdm inside mlx_whisper so we can report progress
        def __init__(self, total=None, **_):
            self.total = max(1, total or 1)
            self.n = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def update(self, n=1):
            self.n += n
            frac = min(1.0, self.n / self.total)
            overall = (state["chunk_start"] + frac * state["chunk_len"]) / max(total, 1)
            emit(progress=round(overall, 4), message=f"Transcribing {fmt(state['chunk_start'] + frac * state['chunk_len'])} of {fmt(total)}")

    T.tqdm = types.SimpleNamespace(tqdm=Bar)

    all_words: list[list] = []
    language = None if a.language in ("", "auto") else a.language
    emit(progress=0.0, message="Loading the Whisper model")
    for i, (s, e) in enumerate(chunks):
        cache = work / f"chunk_{i:03d}_{int(s * 100)}_{int(e * 100)}.json"
        state["chunk_start"], state["chunk_len"] = s, e - s
        if cache.exists():
            all_words.extend(json.loads(cache.read_text()))
            done_secs = e
            emit(progress=round(done_secs / max(total, 1), 4), message=f"Reusing saved chunk {i + 1}/{len(chunks)}")
            continue
        seg = np.asarray(audio[int(s * SR):int(e * SR)], dtype=np.float32) / 32768.0
        result = mlx_whisper.transcribe(
            seg,
            path_or_hf_repo=a.model,
            word_timestamps=True,
            language=language,
            initial_prompt=a.prompt or None,
            condition_on_previous_text=False,   # avoids repetition loops over game audio
            hallucination_silence_threshold=2.0,
            verbose=False,
        )
        words = clean_words(result, s)
        cache.write_text(json.dumps(words))
        all_words.extend(words)
        done_secs = e

    # Keep words in time order and drop exact duplicates at chunk edges.
    all_words.sort(key=lambda w: w[0])
    deduped: list[list] = []
    for w in all_words:
        if deduped and abs(w[0] - deduped[-1][0]) < 0.01 and w[2] == deduped[-1][2]:
            continue
        deduped.append(w)

    out = {"model": a.model, "language": a.language, "duration": total, "words": deduped}
    tmp = Path(a.out).with_suffix(".tmp")
    tmp.write_text(json.dumps(out))
    tmp.replace(a.out)
    emit(progress=1.0, message="Transcript ready")
    emit(done=True, words=len(deduped))


def fmt(sec: float) -> str:
    sec = int(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
