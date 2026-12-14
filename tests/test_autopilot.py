"""Checks for Autopilot: watching channels, picking clips, slots and posting. Run with:
    .venv/bin/python -m unittest -v

Nothing here talks to Instagram, TikTok or YouTube; those calls are replaced.
"""
import json
import random
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app import autopilot, config, db, jobs, social


class AutopilotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(config, "SETTINGS_PATH", root / "settings.json"),
            mock.patch.object(config, "_cache", None),
            mock.patch.object(db, "_conn", None),
            mock.patch.object(jobs, "enqueue", side_effect=self._enqueue),
            mock.patch("app.posts.notify"),
        ]
        for p in self.patches:
            p.start()
        self.jobs = []
        camp = {**config.CAMPAIGN_TEMPLATE, "id": "brand", "name": "Brand", "hashtags": ["#Brand"],
                "creator_channels": ["https://www.youtube.com/@streamer"],
                "autopilot": {"enabled": True, "per_day": 2, "min_score": 75, "instagram": True, "tiktok": True}}
        config.save_settings({"library_dir": str(root / "lib"), "export_dir": str(root / "out"),
                              "campaigns": [*config.DEFAULT_CAMPAIGNS, camp],
                              "autopilot": {"enabled": True, "slots": ["13:00", "18:00", "21:30"], "jitter_min": 10,
                                            "max_per_video": 3, "late_limit_hours": 3}})

    def tearDown(self):
        if db._conn:
            db._conn.close()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _enqueue(self, kind, source_id=None, payload=None):
        self.jobs.append((kind, source_id, payload))
        return f"j{len(self.jobs)}"


class WatchTests(AutopilotTestCase):
    VIDS = [{"id": f"v{i}", "url": f"https://www.youtube.com/watch?v=v{i}", "title": f"Stream {i}",
             "duration": 7200, "live_status": "was_live", "ts": 0} for i in range(3)]

    def test_first_check_takes_only_the_newest_video(self):
        r = autopilot.check_channels(lister=lambda url: self.VIDS)
        self.assertEqual(len(r["added"]), 1)
        src = db.source(r["added"][0])
        self.assertEqual(src["url"], self.VIDS[0]["url"])
        self.assertEqual(src["campaign_id"], "brand")
        self.assertTrue(src["meta"]["autopilot"])
        self.assertEqual(self.jobs[0][0], "process")
        # Nothing new the second time round
        self.assertEqual(autopilot.check_channels(lister=lambda url: self.VIDS)["added"], [])

    def test_later_checks_take_every_new_video_but_skip_live_and_short(self):
        autopilot.check_channels(lister=lambda url: self.VIDS)
        newer = [{**self.VIDS[0], "id": "n1", "url": "u1"},
                 {**self.VIDS[0], "id": "n2", "url": "u2", "live_status": "is_live"},
                 {**self.VIDS[0], "id": "n3", "url": "u3", "duration": 60},
                 {**self.VIDS[0], "id": "n4", "url": "u4"}] + self.VIDS
        added = autopilot.check_channels(lister=lambda url: newer)["added"]
        self.assertEqual([db.source(s)["url"] for s in added], ["u1", "u4"])
        # The live one is looked at again once its VOD is ready
        self.assertIsNone(db.row("SELECT 1 x FROM autopilot_seen WHERE video_id='n2'"))

    def test_nothing_happens_while_autopilot_is_off(self):
        config.update_settings(lambda s: s["autopilot"].update(enabled=False))
        self.assertEqual(autopilot.check_channels(lister=lambda url: self.VIDS)["added"], [])

    def test_channel_links_cover_uploads_and_streams(self):
        self.assertEqual(autopilot.channel_feeds("https://www.youtube.com/@x/"),
                         ["https://www.youtube.com/@x/videos", "https://www.youtube.com/@x/streams"])
        self.assertEqual(autopilot.channel_feeds("https://www.youtube.com/@x/streams"),
                         ["https://www.youtube.com/@x/streams"])


class PickTests(AutopilotTestCase):
    def make_source(self, clips):
        sid = "s1"
        db.insert("sources", {"id": sid, "title": "t", "kind": "youtube", "campaign_id": "brand",
                              "meta": {"autopilot": True}, "word_edits": {}, "created_at": 0, "updated_at": 0})
        for i, (start, end, score) in enumerate(clips):
            db.insert("clips", {"id": f"c{i}", "source_id": sid, "start": start, "end": end, "score": score,
                                "status": "pending", "emojis": {}, "style": {}, "created_at": 0, "updated_at": 0})
        return sid

    def test_best_clips_without_overlap_are_approved_and_exported(self):
        sid = self.make_source([(0, 30, 90), (20, 50, 88), (100, 130, 80), (200, 230, 60), (300, 330, 77),
                                (400, 430, 95)])
        picked = autopilot.after_clips(sid)
        self.assertEqual(picked, ["c5", "c0", "c2"])  # c1 overlaps c0, c3 is below 75, max 3 per video
        self.assertEqual(db.clip("c0")["status"], "approved")
        self.assertEqual(db.clip("c1")["status"], "pending")
        self.assertEqual(self.jobs[-1], ("export", None, {"clip_ids": picked, "autopilot": True}))
        self.assertEqual(autopilot.after_clips(sid), [])  # only once per video

    def test_videos_added_by_hand_are_left_alone(self):
        sid = self.make_source([(0, 30, 90)])
        db.update("sources", sid, {"meta": {}})
        self.assertEqual(autopilot.after_clips(sid), [])


class SlotTests(AutopilotTestCase):
    def export(self, xid, campaign="brand"):
        db.insert("exports", {"id": xid, "clip_id": "c", "source_id": "s", "campaign_id": campaign,
                              "path": "/tmp/x.mp4", "post_text": "hi #Brand", "heading": "h", "created_at": 0})

    def test_slots_fill_in_order_respect_daily_limit_and_jitter(self):
        morning = datetime(2026, 12, 14, 9, 0).timestamp()
        for i in range(5):
            self.export(f"x{i}")
        with mock.patch("random.Random.uniform", return_value=0):
            out = autopilot.schedule([f"x{i}" for i in range(5)], now=morning)
        times = [datetime.fromtimestamp(o["scheduled_at"]) for o in out]
        self.assertEqual([(t.day, t.hour, t.minute) for t in times],
                         [(14, 13, 0), (14, 18, 0), (15, 13, 0), (15, 18, 0), (16, 13, 0)])
        self.assertEqual(out[0]["routes"], ["instagram", "tiktok"])

    def test_jitter_stays_within_limit(self):
        now = datetime(2026, 12, 14, 9, 0).timestamp()
        t = autopilot.next_slot("brand", 2, now, config.load_settings(), random.Random(1))
        slot = datetime(2026, 12, 14, 13, 0).timestamp()
        self.assertLessEqual(abs(t - slot), 600)

    def test_slot_passed_today_goes_to_tomorrow(self):
        evening = datetime(2026, 12, 14, 21, 25).timestamp()  # 21:30 is less than 10 minutes away
        with mock.patch("random.Random.uniform", return_value=0):
            t = autopilot.next_slot("brand", 2, evening, config.load_settings())
        self.assertEqual(datetime.fromtimestamp(t), datetime(2026, 12, 15, 13, 0))


class PostTests(AutopilotTestCase):
    def setUp(self):
        super().setUp()
        db.insert("exports", {"id": "x1", "clip_id": "c1", "source_id": "s", "campaign_id": "brand",
                              "path": "/tmp/x.mp4", "post_text": "Wow #Brand", "heading": "h", "created_at": 0,
                              "autopilot": 1, "scheduled_at": time.time() - 60,
                              "autopost": {"instagram": {"status": "waiting"}, "tiktok": {"status": "waiting"}}})

    def test_due_clip_posts_to_both_and_starts_the_submit_timer(self):
        started = []
        self.assertEqual(autopilot.post_tick(runner=lambda x, p: started.append((x, p))), ["x1"])
        self.assertEqual(started, [("x1", ["instagram", "tiktok"])])
        ig = mock.Mock(return_value={"media_id": "m1", "url": "https://www.instagram.com/reel/abc/"})
        tt = mock.Mock(return_value={"publish_id": "p1", "status": "SEND_TO_USER_INBOX"})
        res = autopilot.run_post("x1", ["instagram", "tiktok"], instagram=ig, tiktok=tt)
        self.assertEqual(res, {"instagram": "ok", "tiktok": "ok"})
        ig.assert_called_once_with("/tmp/x.mp4", "Wow #Brand")
        routes = db.row("SELECT * FROM exports WHERE id='x1'")["autopost"]
        self.assertEqual(routes["instagram"]["status"], "posted")
        self.assertEqual(routes["tiktok"]["status"], "draft")
        post = db.row("SELECT * FROM posts WHERE export_id='x1'")
        self.assertEqual(post["platform"], "Instagram")
        self.assertAlmostEqual(post["submit_by"] - post["posted_at"], 30 * 60)
        self.assertEqual(autopilot.post_tick(runner=lambda *a: None), [])  # nothing left to do

    def test_failure_is_recorded_and_retried_later(self):
        boom = mock.Mock(side_effect=social.PostError("Instagram couldn't process the video"))
        autopilot.run_post("x1", ["instagram"], instagram=boom)
        r = db.row("SELECT * FROM exports WHERE id='x1'")["autopost"]["instagram"]
        self.assertEqual((r["status"], r["attempts"]), ("error", 1))
        self.assertGreater(r["retry_at"], time.time() + 25 * 60)
        self.assertEqual(autopilot._due_routes(db.row("SELECT * FROM exports WHERE id='x1'"), time.time(),
                                               config.campaign(config.load_settings(), "brand")), ["tiktok"])

    def test_platform_switched_off_is_not_posted(self):
        def off(s):
            s["campaigns"][-1]["autopilot"]["instagram"] = False
        config.update_settings(off)
        started = []
        autopilot.post_tick(runner=lambda x, p: started.append(p))
        self.assertEqual(started, [["tiktok"]])

    def test_slot_missed_by_hours_moves_to_next_slot(self):
        db.update("exports", "x1", {"scheduled_at": time.time() - 5 * 3600})
        self.assertEqual(autopilot.post_tick(runner=lambda *a: None), [])
        self.assertGreater(db.row("SELECT * FROM exports WHERE id='x1'")["scheduled_at"], time.time())

    def test_skip_stops_posting(self):
        autopilot.skip("x1")
        self.assertEqual(autopilot.post_tick(runner=lambda *a: None), [])


class SocialTests(unittest.TestCase):
    def test_caption_keeps_thirty_hashtags(self):
        text = "Great play " + " ".join(f"#t{i}" for i in range(40))
        cap = social.caption_for(text)
        self.assertEqual(sum(1 for w in cap.split() if w.startswith("#")), 30)
        self.assertTrue(cap.startswith("Great play"))

    def test_tiktok_chunks_follow_the_rules(self):
        mb = 1024 * 1024
        self.assertEqual(social.tt_chunks(3 * mb), (3 * mb, 1))
        self.assertEqual(social.tt_chunks(50 * mb), (50 * mb, 1))
        size, count = social.tt_chunks(205 * mb)
        self.assertEqual((size, count), (10 * mb, 20))
        last = 205 * mb - size * (count - 1)
        self.assertLessEqual(last, 128 * mb)

    def test_file_share_serves_only_its_file(self):
        import urllib.error
        import urllib.request
        with tempfile.NamedTemporaryFile(suffix=".mp4") as f:
            f.write(b"0123456789")
            f.flush()
            share = social.FileShare(Path(f.name))
            port = share.start_local()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(base + share.name) as r:
                    self.assertEqual(r.read(), b"0123456789")
                req = urllib.request.Request(base + share.name, headers={"Range": "bytes=2-4"})
                with urllib.request.urlopen(req) as r:
                    self.assertEqual((r.status, r.read()), (206, b"234"))
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(base + "/clip.mp4")
            finally:
                share.close()

    def test_instagram_publish_flow(self):
        calls = []

        def fake(method, url, params=None, data=None, headers=None, timeout=60):
            calls.append((method, url.split("/v24.0")[-1], dict(data or {}) if isinstance(data, dict) else None))
            if url.endswith("/media"):
                return {"id": "cont1"}
            if url.endswith("/cont1"):
                return {"status_code": "FINISHED"}
            if url.endswith("/media_publish"):
                return {"id": "media1"}
            if url.endswith("/media1"):
                return {"permalink": "https://www.instagram.com/reel/xyz/"}
            return {}

        settings = {"instagram": {"token": "tok", "user_id": "42", "login": "instagram", "api_version": "v24.0"}}
        with mock.patch.object(social, "http", side_effect=fake), \
                mock.patch.object(social.FileShare, "open", return_value="https://a.trycloudflare.com/t/clip.mp4"), \
                mock.patch.object(social.FileShare, "close") as closed:
            r = social.instagram_publish(Path("/tmp/x.mp4"), "Wow #Brand", settings)
        self.assertEqual(r, {"media_id": "media1", "url": "https://www.instagram.com/reel/xyz/"})
        self.assertEqual(calls[0][1], "/42/media")
        self.assertEqual(calls[0][2]["media_type"], "REELS")
        self.assertEqual(calls[0][2]["video_url"], "https://a.trycloudflare.com/t/clip.mp4")
        self.assertEqual(calls[2][1], "/42/media_publish")
        closed.assert_called()

    def test_tiktok_pkce_challenge_is_hex_sha256(self):
        import hashlib
        import urllib.parse
        with mock.patch.object(social, "tt_settings", return_value={"client_key": "k", "client_secret": "s"}), \
                mock.patch.object(config, "load_settings", return_value={"port": 8484}):
            url = social.tt_authorize_url({"port": 8484, "tiktok": {"client_key": "k", "client_secret": "s"}})
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        verifier = social._pending_oauth[q["state"]]
        self.assertEqual(q["code_challenge"], hashlib.sha256(verifier.encode()).hexdigest())
        self.assertEqual(q["redirect_uri"], "http://localhost:8484/api/autopilot/tiktok/callback/")
        self.assertIn("video.upload", q["scope"])


if __name__ == "__main__":
    unittest.main()
