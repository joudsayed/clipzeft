"""Small command-line helpers used by setup.sh:

    .venv/bin/python -m app.cli doctor          # print the health check
    .venv/bin/python -m app.cli download-model  # download the Whisper model with a progress bar
"""
from __future__ import annotations

import sys

from . import config, health, pipeline

COLORS = {"ok": "\033[32m✓\033[0m", "warn": "\033[33m!\033[0m", "error": "\033[31m✗\033[0m"}


def doctor() -> int:
    bad = 0
    for c in health.run():
        print(f"  {COLORS[c['status']]} {c['label']}: {c['detail']}")
        if c["status"] != "ok" and c.get("fix"):
            print(f"      fix: {c['fix']}")
        bad += c["status"] == "error"
    return 1 if bad else 0


def download_model() -> int:
    repo = pipeline.model_repo(config.load_settings())
    if pipeline.model_ready(repo):
        print(f"  Whisper model already downloaded ({repo}).")
        return 0
    from huggingface_hub import snapshot_download
    print(f"  Downloading {repo} (one time only)…")
    snapshot_download(repo)
    print("  Done.")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "doctor"
    sys.exit({"doctor": doctor, "download-model": download_model}.get(cmd, doctor)())
