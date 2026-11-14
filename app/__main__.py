"""`python -m app` starts Clipzeft and opens it in your browser."""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from . import config


def _is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=1.5) as r:
            return "whisper_models" in json.loads(r.read())
    except Exception:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main():
    no_browser = "--no-browser" in sys.argv
    port = int(config.load_settings().get("port", 8484))
    if "--port" in sys.argv:  # used when the app restarts itself after an update: keep the same address
        port = int(sys.argv[sys.argv.index("--port") + 1])
        for _ in range(50):
            if _port_free(port):
                break
            time.sleep(0.1)
    if not _port_free(port):
        if _is_ours(port):
            print(f"Clipzeft is already running at http://127.0.0.1:{port}", flush=True)
            if not no_browser:
                webbrowser.open(f"http://127.0.0.1:{port}")
            return
        for p in range(port + 1, port + 20):
            if _port_free(p):
                port = p
                break
    url = f"http://127.0.0.1:{port}"
    os.environ["CLIPZEFT_PORT"] = str(port)

    def open_when_ready():
        for _ in range(100):
            if _is_ours(port):
                print(f"\n  Clipzeft is running at {url}\n  Keep this window open. Press Ctrl+C to stop.\n", flush=True)
                if not no_browser:
                    webbrowser.open(url)
                return
            time.sleep(0.2)

    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
