"""Self-update from GitHub. Clipzeft is a git clone, so checking for an update is a
`git fetch`, and updating is a fast-forward `git pull` plus a restart. Nothing is
sent anywhere except the fetch from the repo the user cloned."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time

from . import config, jobs

log = logging.getLogger(__name__)
REPO = config.REPO_DIR
CHECK_EVERY = 6 * 3600
REPO_URL = "https://github.com/joudsayed/clipzeft.git"

_lock = threading.Lock()
_state: dict = {"checked_at": None, "checking": False, "error": None, "behind": 0, "changes": [],
                "latest": None, "updating": False}


def _git(*args: str, timeout: float = 30) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "LC_ALL": "C"}
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "git failed")
    return r.stdout.strip()


def _commit_info(ref: str) -> dict:
    sha, ts = _git("log", "-1", "--format=%h %ct", ref).split()
    return {"sha": sha, "date": int(ts)}


def _upstream() -> str:
    try:
        return _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    except RuntimeError:
        return ""


def _adopt() -> None:
    """A copy downloaded as a ZIP has no git history. Link it to GitHub without touching any file:
    find the published version whose files match this folder and record it as the current one."""
    if (REPO / ".git").exists() or not shutil.which("git"):
        return
    tmp = REPO / ".git"
    try:
        _git("init", "--quiet", "-b", "main")
        _git("config", "core.fileMode", "false")  # unzipping can drop the "executable" flag; ignore that
        _git("remote", "add", "origin", REPO_URL)
        _git("fetch", "--quiet", "--no-tags", "origin", "main", timeout=90)
        commits = _git("rev-list", "-n", "200", "origin/main").splitlines()
        match = None
        for sha in commits:
            _git("reset", "--quiet", "--mixed", sha)  # moves git's bookkeeping only; files stay as they are
            if not _git("diff", "--name-only") and not _git("ls-files", "--others", "--exclude-standard"):
                match = sha
                break
        if not match:  # files were edited, or the ZIP is older than 200 versions: treat it as the latest + local edits
            _git("reset", "--quiet", "--mixed", "origin/main")
        _git("branch", "--quiet", "--set-upstream-to=origin/main")
        log.info("linked ZIP copy to %s at %s", REPO_URL, (match or "origin/main")[:7])
    except Exception as e:
        log.info("couldn't link this copy to GitHub: %s", e)
        shutil.rmtree(tmp, ignore_errors=True)


def _blocker() -> str | None:
    """Why this copy can't update itself, in plain English (None when it can)."""
    if not shutil.which("git"):
        return "Git isn't installed, so Clipzeft can't update itself. Run xcode-select --install in Terminal."
    if not (REPO / ".git").exists():
        return "This copy isn't linked to GitHub yet. Press Check now while you're online to link it."
    if not _upstream():
        return "This copy isn't linked to a GitHub branch, so it can't update itself."
    dirty = _git("diff", "--name-only", "HEAD")
    if dirty:
        files = dirty.splitlines()[:3]
        return ("Some of Clipzeft's own files were changed on this Mac (" + ", ".join(files) +
                "), so updating would overwrite them. In Terminal, in the Clipzeft folder, run git stash, then try again.")
    return None


def check(force: bool = False) -> dict:
    """Fetch from GitHub and count the new commits. Cheap to call: cached for CHECK_EVERY."""
    with _lock:
        fresh = _state["checked_at"] and time.time() - _state["checked_at"] < CHECK_EVERY
        if _state["checking"] or (fresh and not force):
            return status()
        _state["checking"] = True
    try:
        _adopt()
        if (REPO / ".git").exists() and _upstream():
            _git("fetch", "--quiet", "--no-tags", timeout=45)
            up = _upstream()
            behind = int(_git("rev-list", "--count", f"HEAD..{up}"))
            subjects = _git("log", "--no-merges", "--format=%s", "-n", "30", f"HEAD..{up}").splitlines() if behind else []
            _state.update(behind=behind, changes=subjects, latest=_commit_info(up) if behind else None, error=None)
        else:
            _state.update(behind=0, changes=[], latest=None, error=None)
    except Exception as e:  # offline, GitHub down, etc. Try again next time.
        log.info("update check failed: %s", e)
        _state["error"] = "Couldn't reach GitHub. Check your internet connection and try again."
    finally:
        _state.update(checking=False, checked_at=time.time())
    return status()


def status() -> dict:
    try:
        current = _commit_info("HEAD") if (REPO / ".git").exists() else None
    except Exception:
        current = None
    try:
        blocker = _blocker()
    except Exception as e:
        blocker = str(e)
    return {
        "current": current,
        "available": _state["behind"] > 0,
        "behind": _state["behind"],
        "changes": _state["changes"],
        "latest": _state["latest"],
        "checked_at": _state["checked_at"],
        "checking": _state["checking"],
        "error": _state["error"],
        "updating": _state["updating"],
        "blocker": blocker,
        "auto": bool(config.load_settings().get("check_updates", True)),
    }


def apply() -> dict:
    """Pull the new code, install new packages if needed, then restart in place."""
    blocker = _blocker()
    if blocker:
        raise RuntimeError(blocker)
    if jobs.current_id():
        raise RuntimeError("Clipzeft is busy with a job. Update when it has finished.")
    with _lock:
        if _state["updating"]:
            raise RuntimeError("Already updating.")
        _state["updating"] = True
    jobs.pause()  # don't start a queued job mid-update; it resumes after the restart
    try:
        before = _git("rev-parse", "HEAD")
        try:
            _git("pull", "--ff-only", "--quiet", timeout=120)
        except RuntimeError as e:
            raise RuntimeError("The update couldn't be applied automatically (" + str(e) +
                               "). In Terminal, in the Clipzeft folder, run git pull.") from e
        after = _git("rev-parse", "HEAD")
        changed = _git("diff", "--name-only", before, after).splitlines() if before != after else []
        if "requirements.txt" in changed:
            _install_requirements()
        _state.update(behind=0, changes=[], latest=None, checked_at=time.time())
    except Exception:
        _state["updating"] = False
        jobs.resume()
        raise
    threading.Thread(target=_restart, daemon=True).start()
    return {"ok": True, "restarting": True, "current": _commit_info("HEAD")}


def _install_requirements() -> None:
    uv = shutil.which("uv") or next((p for p in ("/opt/homebrew/bin/uv", "/usr/local/bin/uv") if os.path.exists(p)), None)
    if not uv:
        raise RuntimeError("The new code was downloaded, but it needs new packages. Close Clipzeft and run bash setup.sh in Terminal.")
    r = subprocess.run([uv, "pip", "install", "--python", sys.executable, "-r", str(REPO / "requirements.txt")],
                       cwd=REPO, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        log.warning("package install failed: %s", r.stderr[-2000:])
        raise RuntimeError("The new code was downloaded, but installing its packages failed. Close Clipzeft and run bash setup.sh in Terminal.")


def _restart() -> None:
    """Replace this process with a fresh copy of the app on the same port, without opening a new tab."""
    time.sleep(0.8)  # let the HTTP response reach the browser
    port = os.environ.get("CLIPZEFT_PORT") or str(config.load_settings().get("port", 8484))
    print("\n  Updated. Restarting Clipzeft…\n", flush=True)
    os.chdir(REPO)
    os.execv(sys.executable, [sys.executable, "-m", "app", "--no-browser", "--port", port])


def _loop() -> None:
    time.sleep(15)
    while True:
        try:
            if config.load_settings().get("check_updates", True):
                check()
        except Exception as e:
            log.info("update loop: %s", e)
        time.sleep(1800)


def start() -> None:
    threading.Thread(target=_loop, name="update-check", daemon=True).start()
