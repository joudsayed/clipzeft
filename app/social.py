"""Posting finished clips to Instagram (Reels) and TikTok (inbox drafts).

Both are opt-in. Nothing here runs unless you connect an account in
Settings > Autopilot and turn posting on for a campaign.

Instagram
    Uses the Instagram API with Instagram Login (a professional account and a
    long-lived token you generate in your Meta app). Instagram fetches the video
    from a public link, so for each post Clipzeft briefly shares that one file
    through a Cloudflare quick tunnel (`brew install cloudflared`) at a random
    address and closes it as soon as Instagram has the file. If you use a
    Facebook Login token instead, the file is uploaded directly and no tunnel
    is needed.

TikTok
    Uses the Content Posting API's inbox upload (scope video.upload). The clip
    lands in your TikTok inbox as a draft; you open TikTok, add the caption and
    post it. TikTok only allows apps that passed its audit to publish publicly,
    which is why this stops at a draft.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, media

IG_GRAPH = "https://graph.instagram.com"
FB_GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
TT_API = "https://open.tiktokapis.com/v2"
TT_AUTHORIZE = "https://www.tiktok.com/v2/auth/authorize/"
CAPTION_MAX = 2200
HASHTAG_MAX = 30


class PostError(Exception):
    pass


# ---------------------------------------------------------------------------
# Small HTTP helper (stdlib only)
# ---------------------------------------------------------------------------

def http(method: str, url: str, params: dict | None = None, data=None, headers: dict | None = None,
         timeout: float = 60) -> dict:
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = None
    hdrs = dict(headers or {})
    if isinstance(data, (dict, list)):
        if hdrs.get("Content-Type", "").startswith("application/json"):
            body = json.dumps(data).encode()
        else:
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif isinstance(data, (bytes, bytearray)):
        body = bytes(data)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            j = {}
        raise PostError(_error_text(j) or f"HTTP {e.code} from {urllib.parse.urlsplit(url).netloc}") from e
    except urllib.error.URLError as e:
        raise PostError(f"Couldn't reach {urllib.parse.urlsplit(url).netloc}: {e.reason}") from e
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"text": raw.decode(errors="replace")}


def _error_text(j: dict) -> str:
    e = j.get("error")
    if isinstance(e, dict):
        return e.get("error_user_msg") or e.get("message") or e.get("code") or ""
    if isinstance(e, str):
        return j.get("error_description") or e
    return ""


# ---------------------------------------------------------------------------
# Caption
# ---------------------------------------------------------------------------

def caption_for(post_text: str) -> str:
    """Instagram allows 2,200 characters and 30 hashtags. Keep the first 30 tags."""
    seen = 0
    words = []
    for w in (post_text or "").split(" "):
        if w.startswith("#"):
            seen += 1
            if seen > HASHTAG_MAX:
                continue
        words.append(w)
    text = " ".join(words).strip()
    return text[:CAPTION_MAX]


# ---------------------------------------------------------------------------
# One-file public link (Cloudflare quick tunnel)
# ---------------------------------------------------------------------------

class FileShare:
    """Serves exactly one file at a random path, reachable through a quick tunnel.

    Everything else answers 404. Close it as soon as the platform has the file.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.token = secrets.token_urlsafe(24)
        self.name = f"/{self.token}/clip.mp4"
        self.server = None
        self.proc = None
        self.url = ""

    def _handler(self):
        share = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, head_only: bool):
                if self.path.split("?")[0] != share.name:
                    self.send_error(404)
                    return
                size = share.path.stat().st_size
                start, end = 0, size - 1
                rng = self.headers.get("Range") or ""
                m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        start = int(m.group(1))
                        end = int(m.group(2)) if m.group(2) else size - 1
                    else:
                        start = max(0, size - int(m.group(2)))
                    end = min(end, size - 1)
                    if start > end:
                        self.send_error(416)
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                if head_only:
                    return
                with open(share.path, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(1 << 20, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)

            def do_GET(self):
                try:
                    self._send(False)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_HEAD(self):
                self._send(True)

        return H

    def start_local(self) -> int:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True, name="file-share").start()
        return self.server.server_address[1]

    def open(self, timeout: float = 45) -> str:
        exe = media.tool("cloudflared")
        if not exe:
            raise PostError("Instagram needs a public link to the clip. Install Cloudflare's tunnel tool "
                            "with `brew install cloudflared`, or use a Facebook Login token.")
        port = self.start_local()
        self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        found: list[str] = []

        def read():
            for line in self.proc.stdout:
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m and not found:
                    found.append(m.group(0))

        threading.Thread(target=read, daemon=True).start()
        end = time.time() + timeout
        while time.time() < end and not found:
            if self.proc.poll() is not None:
                break
            time.sleep(0.25)
        if not found:
            self.close()
            raise PostError("Couldn't open a temporary link for Instagram (cloudflared didn't start).")
        base = found[0]
        # A new quick tunnel can take a few seconds before it answers.
        for _ in range(30):
            try:
                req = urllib.request.Request(base + self.name, method="HEAD")
                with urllib.request.urlopen(req, timeout=10) as r:
                    if r.status in (200, 206):
                        break
            except Exception:
                time.sleep(2)
        self.url = base + self.name
        return self.url

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.proc = self.server = None


# ---------------------------------------------------------------------------
# Instagram
# ---------------------------------------------------------------------------

def ig_settings(settings: dict | None = None) -> dict:
    return (settings or config.load_settings()).get("instagram") or {}


def ig_check(token: str, login: str = "instagram", version: str = "v24.0") -> dict:
    """Who does this token post as? Returns {user_id, username}."""
    if not token:
        raise PostError("Paste your Instagram access token first.")
    if login == "facebook":
        pages = http("GET", f"{FB_GRAPH}/{version}/me/accounts",
                     {"fields": "instagram_business_account{id,username}", "access_token": token})
        for p in pages.get("data") or []:
            acct = p.get("instagram_business_account")
            if acct:
                return {"user_id": acct["id"], "username": acct.get("username", "")}
        raise PostError("This Facebook token has no Instagram professional account linked to its Pages.")
    me = http("GET", f"{IG_GRAPH}/{version}/me", {"fields": "user_id,username", "access_token": token})
    uid = str(me.get("user_id") or me.get("id") or "")
    if not uid:
        raise PostError("Instagram didn't say which account this token belongs to.")
    return {"user_id": uid, "username": me.get("username", "")}


def ig_refresh_if_due(settings: dict | None = None) -> bool:
    """Instagram Login tokens last 60 days; refresh weekly so they never lapse."""
    ig = ig_settings(settings)
    if not ig.get("token") or ig.get("login", "instagram") != "instagram":
        return False
    last = float(ig.get("refreshed_at") or 0)
    if time.time() - last < 7 * 86400:
        return False
    r = http("GET", f"{IG_GRAPH}/refresh_access_token",
             {"grant_type": "ig_refresh_token", "access_token": ig["token"]})
    if not r.get("access_token"):
        return False

    def save(s):
        s.setdefault("instagram", {}).update({
            "token": r["access_token"], "refreshed_at": time.time(),
            "expires_at": time.time() + float(r.get("expires_in") or 0)})
    config.update_settings(save)
    return True


def _ig_wait(host: str, container: str, token: str, timeout: float = 600) -> None:
    end = time.time() + timeout
    while time.time() < end:
        st = http("GET", f"{host}/{container}", {"fields": "status_code,status", "access_token": token})
        code = st.get("status_code")
        if code in ("FINISHED", "PUBLISHED"):
            return
        if code in ("ERROR", "EXPIRED"):
            raise PostError("Instagram couldn't process the video: " + str(st.get("status") or code))
        time.sleep(8)
    raise PostError("Instagram took too long to process the video.")


def instagram_publish(video: Path, caption: str, settings: dict | None = None) -> dict:
    """Publish a Reel. Returns {media_id, url}."""
    ig = ig_settings(settings)
    token, uid = ig.get("token"), ig.get("user_id")
    if not token or not uid:
        raise PostError("Instagram isn't connected. Add your token in Settings > Autopilot.")
    version = ig.get("api_version") or "v24.0"
    caption = caption_for(caption)
    if ig.get("login", "instagram") == "facebook":
        host = f"{FB_GRAPH}/{version}"
        c = http("POST", f"{host}/{uid}/media", {"upload_type": "resumable"},
                 {"media_type": "REELS", "caption": caption, "share_to_feed": "true", "access_token": token})
        cid = c.get("id")
        if not cid:
            raise PostError("Instagram didn't start the upload.")
        size = Path(video).stat().st_size
        http("POST", f"{RUPLOAD}/{version}/{cid}", data=Path(video).read_bytes(), timeout=600,
             headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)})
        _ig_wait(host, cid, token)
    else:
        host = f"{IG_GRAPH}/{version}"
        share = FileShare(video)
        try:
            link = share.open()
            c = http("POST", f"{host}/{uid}/media", data={
                "media_type": "REELS", "video_url": link, "caption": caption,
                "share_to_feed": "true", "access_token": token})
            cid = c.get("id")
            if not cid:
                raise PostError("Instagram didn't accept the video.")
            _ig_wait(host, cid, token)
        finally:
            share.close()
    pub = http("POST", f"{host}/{uid}/media_publish", data={"creation_id": cid, "access_token": token})
    mid = pub.get("id")
    if not mid:
        raise PostError("Instagram didn't publish the Reel.")
    url = ""
    try:
        url = http("GET", f"{host}/{mid}", {"fields": "permalink", "access_token": token}).get("permalink", "")
    except PostError:
        pass
    return {"media_id": mid, "url": url}


# ---------------------------------------------------------------------------
# TikTok
# ---------------------------------------------------------------------------

_pending_oauth: dict[str, str] = {}  # state -> code_verifier


def tt_settings(settings: dict | None = None) -> dict:
    return (settings or config.load_settings()).get("tiktok") or {}


def tt_redirect_uri(settings: dict | None = None) -> str:
    s = settings or config.load_settings()
    return f"http://localhost:{s.get('port', 8484)}/api/autopilot/tiktok/callback/"


def tt_authorize_url(settings: dict | None = None) -> str:
    tt = tt_settings(settings)
    if not tt.get("client_key") or not tt.get("client_secret"):
        raise PostError("Add your TikTok app's client key and secret first.")
    verifier = secrets.token_urlsafe(64)[:96]
    # TikTok's desktop flow wants the hex SHA-256 of the verifier.
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    state = secrets.token_urlsafe(16)
    _pending_oauth.clear()
    _pending_oauth[state] = verifier
    return TT_AUTHORIZE + "?" + urllib.parse.urlencode({
        "client_key": tt["client_key"], "scope": "user.info.basic,video.upload", "response_type": "code",
        "redirect_uri": tt_redirect_uri(settings), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def _tt_save_tokens(r: dict) -> None:
    if not r.get("access_token"):
        raise PostError(r.get("error_description") or r.get("error") or "TikTok didn't return a token.")

    def save(s):
        s.setdefault("tiktok", {}).update({
            "access_token": r["access_token"], "refresh_token": r.get("refresh_token", ""),
            "open_id": r.get("open_id", ""), "expires_at": time.time() + float(r.get("expires_in") or 0),
            "refresh_expires_at": time.time() + float(r.get("refresh_expires_in") or 0)})
    config.update_settings(save)


def tt_finish_oauth(code: str, state: str) -> None:
    verifier = _pending_oauth.pop(state, None)
    if not verifier:
        raise PostError("That TikTok sign-in link is out of date. Press Connect TikTok again.")
    tt = tt_settings()
    r = http("POST", f"{TT_API}/oauth/token/", data={
        "client_key": tt.get("client_key", ""), "client_secret": tt.get("client_secret", ""), "code": code,
        "grant_type": "authorization_code", "redirect_uri": tt_redirect_uri(), "code_verifier": verifier})
    _tt_save_tokens(r)


def tt_token() -> str:
    tt = tt_settings()
    if not tt.get("access_token"):
        raise PostError("TikTok isn't connected. Press Connect TikTok in Settings > Autopilot.")
    if float(tt.get("expires_at") or 0) - time.time() < 600:
        if not tt.get("refresh_token"):
            raise PostError("Your TikTok sign-in expired. Press Connect TikTok again.")
        r = http("POST", f"{TT_API}/oauth/token/", data={
            "client_key": tt.get("client_key", ""), "client_secret": tt.get("client_secret", ""),
            "grant_type": "refresh_token", "refresh_token": tt["refresh_token"]})
        _tt_save_tokens(r)
        tt = tt_settings()
    return tt["access_token"]


def tt_chunks(size: int) -> tuple[int, int]:
    """(chunk_size, total_chunk_count) following TikTok's rules: 5-64 MB chunks,
    the last one absorbs the remainder, small files go in one piece."""
    mb = 1024 * 1024
    if size <= 64 * mb:
        return size, 1
    chunk = 10 * mb
    return chunk, max(1, math.floor(size / chunk))


def tiktok_draft(video: Path) -> dict:
    """Upload a clip to the TikTok inbox as a draft. Returns {publish_id, status}."""
    token = tt_token()
    video = Path(video)
    size = video.stat().st_size
    chunk, count = tt_chunks(size)
    auth = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}
    init = http("POST", f"{TT_API}/post/publish/inbox/video/init/", headers=auth, data={
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                        "total_chunk_count": count}})
    err = (init.get("error") or {})
    if err.get("code") not in (None, "", "ok"):
        raise PostError(_tiktok_error(err))
    data = init.get("data") or {}
    upload_url, pid = data.get("upload_url"), data.get("publish_id")
    if not upload_url:
        raise PostError("TikTok didn't give an upload address.")
    with open(video, "rb") as f:
        for i in range(count):
            first = i * chunk
            last = size - 1 if i == count - 1 else first + chunk - 1
            f.seek(first)
            body = f.read(last - first + 1)
            http("PUT", upload_url, data=body, timeout=600, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                "Content-Range": f"bytes {first}-{last}/{size}"})
    status = ""
    for _ in range(30):
        r = http("POST", f"{TT_API}/post/publish/status/fetch/", headers=auth, data={"publish_id": pid})
        status = (r.get("data") or {}).get("status", "")
        if status in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
            break
        if status == "FAILED":
            raise PostError("TikTok couldn't take the video: " + str((r.get("data") or {}).get("fail_reason")))
        time.sleep(4)
    return {"publish_id": pid, "status": status}


def _tiktok_error(err: dict) -> str:
    code = err.get("code", "")
    if code == "spam_risk_too_many_pending_share":
        return "TikTok already has 5 drafts waiting in your inbox. Post or delete some, and Clipzeft will try again."
    if code in ("access_token_invalid", "scope_not_authorized"):
        return "Your TikTok connection needs renewing. Press Connect TikTok in Settings > Autopilot."
    return err.get("message") or code or "TikTok refused the upload."

