"""Checks for moment scoring, the comparison pass and facecam layouts. Run with:
    .venv/bin/python -m unittest -v
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app import analyze, facecam, render, signals

WORDS = [[float(i), float(i) + 0.8, f"w{i}.", 1] for i in range(0, 200)]


def line(t, text, gap=False):
    return {"start": t, "end": t + 3, "text": text, **({"gap": True} if gap else {})}


class HeatTests(unittest.TestCase):
    def test_hype_words_and_laughs_add_heat(self):
        lines = [line(0, "so anyway we just walk over here"), line(5, "NO WAY no no no he hit that!"),
                 line(10, "hahaha that was so good")]
        signals.annotate_lines(lines, {})
        self.assertEqual(lines[0]["heat"], 0)
        self.assertIn("HYPE", lines[1]["marks"])
        self.assertGreater(lines[1]["heat"], 0.8)
        self.assertIn("LAUGH", lines[2]["marks"])

    def test_loudness_spike_adds_heat(self):
        loud = [-40.0] * 400
        for i in range(100, 104):  # 50 s to 52 s
            loud[i] = -22.0
        lines = [line(20, "quiet talk here ok"), line(50, "huge moment")]
        signals.annotate_lines(lines, {"loud": loud})
        self.assertIn("LOUD!!", lines[1]["marks"])
        self.assertGreater(lines[1]["heat"], lines[0]["heat"])

    def test_hotspots_are_hottest_first_and_spaced_out(self):
        lines = [line(t, "x") for t in range(0, 600, 5)]
        for ln in lines:
            ln["heat"] = 0.0
            ln["marks"] = []
        for t, h in ((100, 2.0), (105, 1.5), (300, 4.0), (310, 1.0)):
            ln = next(x for x in lines if x["start"] == t)
            ln["heat"], ln["marks"] = h, ["LOUD"]
        spots = signals.hotspots(lines, spacing=45)
        self.assertEqual([round(s["t"] / 100) for s in spots], [3, 1])
        self.assertTrue(all(abs(a["t"] - b["t"]) >= 45 for a in spots for b in spots if a is not b))

    def test_quiet_stream_has_no_hotspots(self):
        lines = [line(t, "x") for t in range(0, 100, 5)]
        signals.annotate_lines(lines, {})
        self.assertEqual(signals.hotspots(lines), [])


class RerankTests(unittest.TestCase):
    def pool(self):
        return [{"start": 10.0, "end": 40.0, "score": 90, "heading": "a", "reason": "", "caption": "", "emojis": {}},
                {"start": 60.0, "end": 90.0, "score": 50, "heading": "b", "reason": "", "caption": "", "emojis": {}},
                {"start": 120.0, "end": 150.0, "score": 70, "heading": "c", "reason": "", "caption": "", "emojis": {}}]

    def test_judge_score_weights_hook_and_payoff(self):
        strong_hook = analyze.judge_score({"hook": 10, "payoff": 10, "standalone": 2, "energy": 2})
        strong_energy = analyze.judge_score({"hook": 2, "payoff": 2, "standalone": 10, "energy": 10})
        self.assertGreater(strong_hook, strong_energy)
        self.assertEqual(analyze.judge_score({"hook": 10, "payoff": 10, "standalone": 10, "energy": 10}), 100)

    def test_ratings_reorder_and_drop(self):
        ratings = [
            {"id": "c1", "hook": 3, "payoff": 3, "standalone": 5, "energy": 5, "keep": False, "start": 10},
            {"id": "c2", "hook": 9, "payoff": 9, "standalone": 8, "energy": 8, "keep": True, "start": 60},
            {"id": "c3", "hook": 6, "payoff": 7, "standalone": 6, "energy": 6, "keep": True, "start": 120},
        ]
        out = analyze.apply_ratings(self.pool(), ratings, WORDS, 10, 60, count=2)
        self.assertEqual([c["heading"] for c in out], ["b", "c"])

    def test_rejected_clips_fill_in_last_when_too_few(self):
        ratings = [{"id": f"c{i}", "hook": 5, "payoff": 5, "standalone": 5, "energy": 5, "keep": i == 1,
                    "start": 0} for i in (1, 2, 3)]
        out = analyze.apply_ratings(self.pool(), ratings, WORDS, 10, 60, count=3)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["heading"], "a")
        self.assertLessEqual(out[-1]["score"], 40)

    def test_start_can_move_later_onto_a_hook(self):
        ratings = [{"id": "c2", "hook": 9, "payoff": 9, "standalone": 8, "energy": 8, "keep": True, "start": 66.0}]
        out = analyze.apply_ratings(self.pool(), ratings, WORDS, 10, 60, count=3)
        moved = next(c for c in out if c["heading"] == "b")
        self.assertGreater(moved["start"], 64)
        self.assertLessEqual(moved["end"], 90.0 + 0.5)

    def test_start_never_moves_earlier_or_far(self):
        for new_start in (50.0, 59.0, 80.0):
            ratings = [{"id": "c2", "hook": 9, "payoff": 9, "standalone": 8, "energy": 8, "keep": True,
                        "start": new_start}]
            out = analyze.apply_ratings(self.pool(), ratings, WORDS, 10, 60, count=3)
            self.assertEqual(next(c for c in out if c["heading"] == "b")["start"], 60.0)

    def test_rerank_falls_back_when_claude_fails(self):
        from app import ai
        settings = {"ai": {"claude_model": "sonnet", "claude_effort": "low"}}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("app.config.cache_dir", return_value=Path(tmp)), \
                mock.patch("app.ai.ask", side_effect=ai.AIError("busy", "busy")):
            pool = self.pool()
            self.assertEqual(analyze.rerank({"title": "t"}, WORDS, [], pool, settings, "", 2, 10, 60), pool)


class FacecamTests(unittest.TestCase):
    def test_cam_guess_contains_the_face(self):
        face = (0.85, 0.1, 0.06, 0.12)
        x, y, w, h = facecam.estimate_cam_box(face, 16 / 9)
        self.assertLessEqual(x, face[0])
        self.assertLessEqual(y, face[1])
        self.assertGreaterEqual(x + w, face[0] + face[2])
        self.assertGreaterEqual(y + h, face[1] + face[3])
        self.assertLessEqual(x + w, 1.0)

    def test_split_and_gameplay_shapes(self):
        split = facecam.split_for((0, 0, 0.25, 0.25 * 16 / 9 * 9 / 16 * 16 / 9), 1920, 1080)
        self.assertTrue(facecam.SPLIT_MIN <= split <= facecam.SPLIT_MAX)
        gp = facecam.gameplay_box(split, 1920, 1080)
        self.assertAlmostEqual(gp["x"] * 2 + gp["w"], 1.0, places=3)  # centred
        lay = facecam.layout_from((0.05, 0.05, 0.05, 0.1), (0.0, 0.0, 0.25, 0.33), 1920, 1080)
        geo = render.panels(lay, 1920, 1080)
        for part in geo["parts"]:
            _, _, w, h = part["src"]
            _, _, dw, dh = part["dst"]
            self.assertAlmostEqual(w / h, dw / dh, places=2)

    def test_snap_finds_a_drawn_border(self):
        still = np.full((360, 640), 120, np.float32)
        still[:121, :161] = 40          # a dark facecam box in the top-left corner, 160x120
        motion = np.zeros_like(still)
        face = (0.08, 0.08, 0.08, 0.13)
        guess = (0.0, 0.0, 0.3, 0.42)
        x, y, w, h = facecam.snap_box(guess, still, motion, face)
        self.assertAlmostEqual(x, 0.0, places=3)
        self.assertAlmostEqual(w, 161 / 640, delta=0.01)
        self.assertAlmostEqual(h, 121 / 360, delta=0.01)

    def test_steady_small_face_is_a_facecam_and_big_face_is_full_camera(self):
        frames = [np.zeros((360, 640, 3), np.uint8) for _ in range(8)]
        with mock.patch.object(facecam, "faces_in", return_value=[(0.85, 0.05, 0.06, 0.11)]):
            self.assertEqual(facecam.analyse_frames(frames, 1920, 1080)["found"], "facecam")
        with mock.patch.object(facecam, "faces_in", return_value=[(0.35, 0.2, 0.3, 0.5)]):
            self.assertEqual(facecam.analyse_frames(frames, 1920, 1080)["found"], "fullcam")
        with mock.patch.object(facecam, "faces_in", return_value=[]):
            self.assertEqual(facecam.analyse_frames(frames, 1920, 1080)["found"], "none")

    def test_moving_faces_in_gameplay_are_not_a_facecam(self):
        frames = [np.zeros((360, 640, 3), np.uint8) for _ in range(10)]
        spots = iter([[(0.1 * i, 0.5, 0.05, 0.08)] for i in range(10)])
        with mock.patch.object(facecam, "faces_in", side_effect=lambda f: next(spots)):
            self.assertEqual(facecam.analyse_frames(frames, 1920, 1080)["found"], "none")

    def test_same_layout(self):
        a = {"kind": "split", "facecam": {"x": 0, "y": 0, "w": 0.25, "h": 0.33}}
        b = {"kind": "split", "facecam": {"x": 0.01, "y": 0, "w": 0.26, "h": 0.33}}
        c = {"kind": "split", "facecam": {"x": 0.75, "y": 0, "w": 0.25, "h": 0.33}}
        self.assertTrue(facecam.same_layout(a, b))
        self.assertFalse(facecam.same_layout(a, c))


if __name__ == "__main__":
    unittest.main()
