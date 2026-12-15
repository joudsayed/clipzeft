"""Post log, posting-schedule reminders, and the 30-minute submission reminder.

When you mark a clip as posted, a timer starts. At 25 minutes you get a macOS
notification ("5 minutes left"), and another when time is up, even if the
browser tab is closed (as long as the app is running).
"""
from __future__ import annotations

import subprocess
import threading
import time

from . import db

SUBMIT_WINDOW = 30 * 60


def notify(title: str, message: str) -> None:
    safe = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification "{safe(message)}" with title "{safe(title)}" sound name "Glass"'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def _tick():
    now = time.time()
    for p in db.rows("SELECT * FROM posts WHERE submitted_at IS NULL AND submit_by IS NOT NULL AND reminders_sent < 2"):
        left = p["submit_by"] - now
        name = f"{p['platform'] or 'latest'} post"
        if p["reminders_sent"] == 0 and left <= 5 * 60:
            notify("Clipzeft: 5 minutes left", f"Submit your {name} to Content Rewards.")
            db.update("posts", p["id"], {"reminders_sent": 1})
        elif p["reminders_sent"] <= 1 and left <= 0:
            notify("Clipzeft: submission window closed", f"The 30 minutes for your {name} are up.")
            db.update("posts", p["id"], {"reminders_sent": 2})


def _schedule_tick():
    """macOS notification when a clip you scheduled on the calendar is due."""
    now = time.time()
    for x in db.rows("SELECT * FROM exports WHERE scheduled_at IS NOT NULL AND scheduled_at <= ? "
                     "AND COALESCE(schedule_notified, 0) = 0", (now,)):
        if x.get("autopilot") and x.get("autopost"):
            continue  # Autopilot posts these itself and sends its own notification
        posted = db.row("SELECT 1 x FROM posts WHERE export_id = ?", (x["id"],))
        if not posted and now - x["scheduled_at"] < 3600:
            heading = (x.get("heading") or "your clip").replace("*", "")
            notify("Clipzeft: time to post", f"{heading} is scheduled for now.")
        db.update("exports", x["id"], {"schedule_notified": 1})


def start() -> None:
    def loop():
        while True:
            for fn in (_tick, _schedule_tick):
                try:
                    fn()
                except Exception:
                    pass
            time.sleep(15)

    threading.Thread(target=loop, daemon=True, name="post-timers").start()
