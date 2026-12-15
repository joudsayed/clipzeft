"""Autopilot: new streams in, finished posts out, every day.

1. Watch. Every hour (Settings > Autopilot) it lists the newest videos on each
   campaign's creator channels with yt-dlp and adds new ones to the library.
   The first time it sees a channel it only takes the newest video, so it never
   clips a whole back catalogue.
2. Pick. When Claude has found the clips, the best ones (score at or above the
   campaign's bar, not overlapping each other) are approved and exported.
3. Schedule. Each export gets the next free posting slot: your slot times, at
   most one clip per slot and the campaign's daily limit, with a few minutes of
   random shift so posts don't land on the exact same minute every day.
4. Post. At the slot, Instagram Reels publish (if you turned that on for the
   campaign) and TikTok gets a draft in your inbox (if turned on). You get a Mac
   notification to submit the link to the campaign within 30 minutes, and the
   usual 30-minute timer starts for Instagram.

Nothing is watched, exported or posted until you switch Autopilot on in
Settings and on for each campaign. Posting to each platform is a separate
switch per campaign.
"""
from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta

from . import config, db, jobs, posts, social

_running: set[str] = set()       # exports being posted right now
_lock = threading.Lock()
state = {"last_check": 0.0, "last_error": "", "checking": False}

PLATFORMS = ("instagram", "tiktok")
LABEL = {"instagram": "Instagram", "tiktok": "TikTok"}


# ---------------------------------------------------------------------------
# Settings helpers
# ---------------------------------------------------------------------------

def ap_settings(settings: dict | None = None) -> dict:
    return (settings or config.load_settings()).get("autopilot") or {}


def campaign_ap(camp: dict) -> dict:
    base = {"enabled": False, "per_day": 2, "min_score": 75, "instagram": False, "tiktok": False}
    return {**base, **(camp.get("autopilot") or {})}


def active_campaigns(settings: dict | None = None) -> list[dict]:
    s = settings or config.load_settings()
    if not ap_settings(s).get("enabled"):
        return []
    return [c for c in s.get("campaigns") or [] if campaign_ap(c)["enabled"]]


def routes_for(camp: dict) -> list[str]:
    ap = campaign_ap(camp)
    return [p for p in PLATFORMS if ap.get(p)]


# ---------------------------------------------------------------------------
# 1. Watch creator channels
# ---------------------------------------------------------------------------

def channel_feeds(url: str) -> list[str]:
    """A YouTube channel link becomes its uploads and its past streams."""
    u = url.strip().rstrip("/")
    low = u.lower()
    if "youtube.com/" in low and ("/@" in low or "/channel/" in low or "/c/" in low or "/user/" in low):
        if not low.endswith(("/videos", "/streams", "/live")):
            return [u + "/videos", u + "/streams"]
    if "twitch.tv/" in low and "/videos" not in low:
        return [u + "/videos?filter=archives&sort=time"]
    return [u]


def list_channel(url: str, limit: int = 8) -> list[dict]:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
            "playlistend": limit}
    out = []
    for feed in channel_feeds(url):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(feed, download=False) or {}
        except Exception:
            continue
        for e in (data.get("entries") or [])[:limit]:
            if not e or not e.get("id"):
                continue
            link = e.get("url") or e.get("webpage_url") or ""
            if link and not link.startswith("http"):
                link = f"https://www.youtube.com/watch?v={e['id']}"
            out.append({
                "id": str(e["id"]), "url": link or f"https://www.youtube.com/watch?v={e['id']}",
                "title": e.get("title") or "Stream", "duration": float(e.get("duration") or 0),
                "live_status": e.get("live_status") or "", "ts": float(e.get("timestamp") or e.get("release_timestamp") or 0),
            })
    seen, uniq = set(), []
    for v in sorted(out, key=lambda v: -v["ts"]):
        if v["id"] not in seen:
            seen.add(v["id"])
            uniq.append(v)
    return uniq


def new_videos(camp: dict, channel: str, videos: list[dict], min_minutes: float = 5) -> list[dict]:
    """Videos worth clipping that autopilot hasn't seen yet. Marks the rest as seen."""
    first_time = not db.row("SELECT 1 x FROM autopilot_seen WHERE channel_url=? AND campaign_id=?",
                            (channel, camp["id"]))
    fresh = []
    for i, v in enumerate(videos):
        if v["live_status"] in ("is_live", "is_upcoming", "post_live"):
            continue  # come back when the VOD is ready
        key = f"{camp['id']}:{v['id']}"
        if db.row("SELECT 1 x FROM autopilot_seen WHERE key=?", (key,)):
            continue
        short = v["duration"] and v["duration"] < min_minutes * 60
        take = not short and (not first_time or not fresh)
        db.insert("autopilot_seen", {"key": key, "campaign_id": camp["id"], "channel_url": channel,
                                     "video_id": v["id"], "title": v["title"][:200], "seen_at": time.time(),
                                     "taken": 1 if take else 0})
        if take:
            fresh.append(v)
    return fresh


def add_video(v: dict, camp: dict, settings: dict) -> str:
    cd = settings["clip_defaults"]
    sid = time.strftime("%y%m%d") + "-" + db.new_id()[:6]
    db.insert("sources", {
        "id": sid, "title": v["title"][:200], "kind": "youtube", "url": v["url"], "campaign_id": camp["id"],
        "layout_id": None, "prompt": "", "clip_count": int(cd["count"]), "min_len": float(cd["min_len"]),
        "max_len": float(cd["max_len"]), "use_chat": 1 if cd.get("use_chat", True) else 0,
        "section_start": None, "section_end": None, "status": "queued",
        "meta": {"autopilot": True}, "word_edits": {}, "created_at": db.now(), "updated_at": db.now(),
    })
    db.execute("UPDATE autopilot_seen SET source_id=? WHERE key=?", (sid, f"{camp['id']}:{v['id']}"))
    jobs.enqueue("process", sid)
    return sid


def check_channels(lister=list_channel) -> dict:
    """One pass over every active campaign's channels. Returns {added: [...], errors: [...]}."""
    settings = config.load_settings()
    added, errors = [], []
    state["checking"] = True
    try:
        for camp in active_campaigns(settings):
            for channel in camp.get("creator_channels") or []:
                try:
                    vids = lister(channel)
                    if not vids:
                        errors.append(f"No videos found at {channel}")
                        continue
                    for v in new_videos(camp, channel, vids):
                        added.append(add_video(v, camp, settings))
                except Exception as e:  # one bad channel shouldn't stop the rest
                    errors.append(f"{channel}: {e}")
    finally:
        state.update(checking=False, last_check=time.time(), last_error="; ".join(errors)[:500])
    return {"added": added, "errors": errors}


# ---------------------------------------------------------------------------
# 2. Pick and export
# ---------------------------------------------------------------------------

def _overlaps(a: dict, b: dict) -> bool:
    return a["start"] < b["end"] and b["start"] < a["end"]


def after_clips(sid: str) -> list[str]:
    """Called when clips are found for a video autopilot added. Approves and exports the best."""
    src = db.source(sid)
    if not src or not (src.get("meta") or {}).get("autopilot") or (src.get("meta") or {}).get("autopilot_done"):
        return []
    settings = config.load_settings()
    camp = config.campaign(settings, src.get("campaign_id"))
    ap = campaign_ap(camp)
    if not ap_settings(settings).get("enabled") or not ap["enabled"]:
        return []
    limit = int(ap_settings(settings).get("max_per_video") or 3)
    clips = db.clips_for(sid)
    keep = [c for c in clips if c["status"] == "approved"]
    picked = []
    for c in sorted(clips, key=lambda c: -(c.get("score") or 0)):
        if len(picked) >= limit:
            break
        if c["status"] != "pending" or (c.get("score") or 0) < int(ap["min_score"]):
            continue
        if any(_overlaps(c, k) for k in keep):
            continue
        keep.append(c)
        picked.append(c["id"])
    for cid in picked:
        db.update("clips", cid, {"status": "approved"})
    meta = {**(src.get("meta") or {}), "autopilot_done": True, "autopilot_picked": picked}
    db.update("sources", sid, {"meta": meta})
    if picked:
        jobs.enqueue("export", None, {"clip_ids": picked, "autopilot": True})
    return picked


# ---------------------------------------------------------------------------
# 3. Schedule
# ---------------------------------------------------------------------------

def parse_slots(slots) -> list[tuple[int, int]]:
    out = []
    for s in slots or []:
        try:
            h, m = str(s).strip().split(":")[:2]
            h, m = int(h), int(m)
            if 0 <= h < 24 and 0 <= m < 60:
                out.append((h, m))
        except ValueError:
            continue
    return sorted(set(out)) or [(13, 0), (18, 0), (21, 30)]


def next_slot(campaign_id: str, per_day: int, now: float | None = None, settings: dict | None = None,
              rng: random.Random | None = None) -> float:
    s = ap_settings(settings)
    now = time.time() if now is None else now
    rng = rng or random.Random()
    jitter = max(0, int(s.get("jitter_min", 10))) * 60
    gap = 45 * 60
    taken = db.rows("SELECT scheduled_at, campaign_id FROM exports WHERE COALESCE(autopilot,0)=1 "
                    "AND scheduled_at IS NOT NULL AND scheduled_at > ?", (now - 86400,))
    start = datetime.fromtimestamp(now)
    for day in range(0, 60):
        d = (start + timedelta(days=day)).date()
        lo = datetime(d.year, d.month, d.day).timestamp()
        hi = lo + 86400
        same_day = sum(1 for t in taken if t["campaign_id"] == campaign_id and lo <= t["scheduled_at"] < hi)
        if same_day >= max(1, per_day):
            continue
        for h, m in parse_slots(s.get("slots")):
            t = datetime(d.year, d.month, d.day, h, m).timestamp()
            if t < now + 10 * 60:
                continue
            if any(abs(x["scheduled_at"] - t) < gap for x in taken):
                continue
            return t + rng.uniform(-jitter, jitter)
    return now + 86400


def schedule(export_ids: list[str], now: float | None = None) -> list[dict]:
    settings = config.load_settings()
    out = []
    for xid in export_ids:
        x = db.row("SELECT * FROM exports WHERE id=?", (xid,))
        if not x:
            continue
        camp = config.campaign(settings, x.get("campaign_id"))
        ap = campaign_ap(camp)
        routes = {p: {"status": "waiting"} for p in routes_for(camp)}
        t = next_slot(camp["id"], int(ap["per_day"]), now, settings)
        db.update("exports", xid, {"autopilot": 1, "autopost": routes, "scheduled_at": t,
                                   "schedule_notified": 1 if routes else 0})
        out.append({"id": xid, "scheduled_at": t, "routes": list(routes)})
    return out


# ---------------------------------------------------------------------------
# 4. Post
# ---------------------------------------------------------------------------

def _due_routes(x: dict, now: float, camp: dict) -> list[str]:
    allowed = routes_for(camp)
    due = []
    for p, r in (x.get("autopost") or {}).items():
        if p not in allowed:
            continue
        if r.get("status") == "waiting":
            due.append(p)
        elif r.get("status") == "error" and r.get("attempts", 0) < 3 and r.get("retry_at", 0) <= now:
            due.append(p)
    return due


def post_tick(now: float | None = None, runner=None) -> list[str]:
    """Start posting every clip whose slot has come. Returns the export ids started."""
    now = time.time() if now is None else now
    settings = config.load_settings()
    if not ap_settings(settings).get("enabled"):
        return []
    late = float(ap_settings(settings).get("late_limit_hours", 3)) * 3600
    started = []
    for x in db.rows("SELECT * FROM exports WHERE COALESCE(autopilot,0)=1 AND scheduled_at IS NOT NULL "
                     "AND scheduled_at <= ? ORDER BY scheduled_at", (now,)):
        camp = config.campaign(settings, x.get("campaign_id"))
        if not campaign_ap(camp)["enabled"]:
            continue
        due = _due_routes(x, now, camp)
        if not due:
            continue
        fresh = all((x["autopost"][p].get("status") == "waiting") for p in due)
        if fresh and now - x["scheduled_at"] > late:
            # The Mac was asleep or the app was closed at the slot: move to the next free one.
            t = next_slot(camp["id"], int(campaign_ap(camp)["per_day"]), now, settings)
            db.update("exports", x["id"], {"scheduled_at": t})
            continue
        with _lock:
            if x["id"] in _running:
                continue
            _running.add(x["id"])
        started.append(x["id"])
        if runner:
            runner(x["id"], due)
        else:
            threading.Thread(target=run_post, args=(x["id"], due), daemon=True, name=f"post-{x['id']}").start()
        break  # one clip at a time; the next tick picks up the rest
    return started


def _set_route(xid: str, platform: str, values: dict) -> None:
    x = db.row("SELECT autopost_json FROM exports WHERE id=?", (xid,))
    routes = (x or {}).get("autopost") or {}
    routes[platform] = {**routes.get(platform, {}), **values}
    db.update("exports", xid, {"autopost": routes})


def run_post(xid: str, platforms: list[str], instagram=None, tiktok=None) -> dict:
    instagram = instagram or social.instagram_publish
    tiktok = tiktok or social.tiktok_draft
    results = {}
    try:
        x = db.row("SELECT * FROM exports WHERE id=?", (xid,))
        if not x:
            return results
        camp = config.campaign(config.load_settings(), x.get("campaign_id"))
        for p in platforms:
            prev = (x.get("autopost") or {}).get(p, {})
            _set_route(xid, p, {"status": "working", "started_at": time.time()})
            try:
                if p == "instagram":
                    r = instagram(x["path"], x.get("post_text") or "")
                    now = time.time()
                    db.insert("posts", {
                        "id": db.new_id("p"), "export_id": xid, "clip_id": x["clip_id"],
                        "campaign_id": x.get("campaign_id"), "platform": "Instagram", "url": r.get("url", ""),
                        "posted_at": now, "submit_by": now + posts.SUBMIT_WINDOW, "notes": "Posted by Autopilot"})
                    _set_route(xid, p, {"status": "posted", "url": r.get("url", ""), "media_id": r.get("media_id"),
                                        "done_at": now, "error": ""})
                    due = datetime.fromtimestamp(now + posts.SUBMIT_WINDOW).strftime("%H:%M")
                    posts.notify("Clipzeft: posted to Instagram",
                                 f"Submit the link to {camp['name']} by {due}.")
                else:
                    r = tiktok(x["path"])
                    _set_route(xid, p, {"status": "draft", "publish_id": r.get("publish_id"),
                                        "done_at": time.time(), "error": ""})
                    posts.notify("Clipzeft: TikTok draft ready",
                                 "Open TikTok, add the caption from Clipzeft and post it, "
                                 "then mark it posted to start the 30-minute timer.")
                results[p] = "ok"
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                attempts = int(prev.get("attempts", 0)) + 1
                wait = 3 * 3600 if "5 drafts" in msg else 30 * 60
                _set_route(xid, p, {"status": "error", "error": msg[:400], "attempts": attempts,
                                    "retry_at": time.time() + wait})
                posts.notify(f"Clipzeft: {LABEL[p]} post didn't go out",
                             msg[:180] + ("" if attempts >= 3 else " It will try again."))
                results[p] = msg
    finally:
        with _lock:
            _running.discard(xid)
    return results


def skip(xid: str) -> None:
    """Stop autopilot from posting this clip (it stays in your exports)."""
    x = db.row("SELECT * FROM exports WHERE id=?", (xid,))
    routes = {p: ({**r, "status": "skipped"} if r.get("status") in ("waiting", "error") else r)
              for p, r in ((x or {}).get("autopost") or {}).items()}
    db.update("exports", xid, {"autopost": routes})


# ---------------------------------------------------------------------------
# Background loop
# ---------------------------------------------------------------------------

def status() -> dict:
    s = config.load_settings()
    ig, tt = s.get("instagram") or {}, s.get("tiktok") or {}
    upcoming = db.rows("SELECT id, heading, campaign_id, scheduled_at, autopost_json, path FROM exports "
                       "WHERE COALESCE(autopilot,0)=1 ORDER BY scheduled_at DESC LIMIT 40")
    return {
        "enabled": bool(ap_settings(s).get("enabled")),
        "campaigns": [c["id"] for c in active_campaigns(s)],
        "instagram": {"connected": bool(ig.get("token") and ig.get("user_id")), "username": ig.get("username", ""),
                      "expires_at": ig.get("expires_at", 0)},
        "tiktok": {"connected": bool(tt.get("access_token")), "app_set": bool(tt.get("client_key")),
                   "redirect_uri": social.tt_redirect_uri(s)},
        "last_check": state["last_check"], "checking": state["checking"], "last_error": state["last_error"],
        "exports": upcoming,
        "seen": db.rows("SELECT * FROM autopilot_seen ORDER BY seen_at DESC LIMIT 20"),
    }


def start() -> None:
    def loop():
        last_refresh = 0.0
        while True:
            try:
                s = config.load_settings()
                ap = ap_settings(s)
                if ap.get("enabled"):
                    every = max(15, int(ap.get("check_every_min") or 60)) * 60
                    if time.time() - state["last_check"] >= every and not state["checking"]:
                        state["checking"] = True
                        threading.Thread(target=check_channels, daemon=True, name="autopilot-watch").start()
                    post_tick()
                    if time.time() - last_refresh > 6 * 3600:
                        last_refresh = time.time()
                        social.ig_refresh_if_due(s)
            except Exception as e:
                state["last_error"] = str(e)[:300]
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="autopilot").start()
