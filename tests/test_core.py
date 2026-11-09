"""Quick checks for the timing and text logic. Run with:  .venv/bin/python -m unittest -v"""
import unittest

from app import analyze, captions, edit, render

# [start, end, text, probability]
WORDS = [
    [0.0, 0.4, "Okay", 1], [0.5, 0.8, "guys", 1], [0.9, 1.2, "watch.", 1],
    [3.0, 3.3, "No", 1], [3.35, 3.7, "way", 1], [3.75, 4.2, "he", 1], [4.25, 4.8, "hit", 1], [4.85, 5.3, "that!", 1],
    [7.5, 7.8, "Let's", 1], [7.85, 8.2, "go.", 1],
]


class TimelineTests(unittest.TestCase):
    def test_keep_pieces_without_trimming_is_whole_clip(self):
        self.assertEqual(edit.keep_pieces(WORDS, 0, 9, False), [(0, 9)])

    def test_keep_pieces_cuts_long_pauses(self):
        pieces = edit.keep_pieces(WORDS, 0, 8.5, True, gap=0.7, pad=0.18)
        self.assertGreater(len(pieces), 1)
        # no word may fall into a removed gap
        for w in WORDS:
            self.assertIsNotNone(edit.to_output((w[0] + w[1]) / 2, pieces), w[2])
        self.assertLess(edit.output_duration(pieces), 8.5)

    def test_hidden_words_are_dropped_from_captions(self):
        words = edit.caption_words(WORDS, [(0, 9)], {"1": ""}, {})
        self.assertNotIn("guys", [w["text"] for w in words])

    def test_word_edits_and_emoji_apply(self):
        words = edit.caption_words(WORDS, [(0, 9)], {"3": "NO"}, {"4": "😭"})
        self.assertEqual(words[3]["text"], "NO")
        self.assertEqual(words[4]["emoji"], "😭")

    def test_snap_start_lands_on_a_phrase_start(self):
        s = edit.snap_start(WORDS, 3.4)  # mid-word "way"
        self.assertAlmostEqual(s, 2.88, places=2)  # just before "No"

    def test_snap_end_finishes_a_sentence(self):
        e = edit.snap_end(WORDS, 4.5)  # mid "hit"
        self.assertGreaterEqual(e, 5.3)

    def test_fit_length_caps_long_clips(self):
        s, e = analyze.fit_length(WORDS, 0.0, 30.0, 2, 6)
        self.assertLessEqual(e - s, 6.0)


class TextTests(unittest.TestCase):
    def test_post_text_always_has_campaign_hashtags_once(self):
        camp = {"hashtags": ["#BrandClipper", "valorant"]}
        self.assertEqual(render.post_text("so clean #brandclipper", camp), "so clean #brandclipper\n\n#valorant")
        self.assertEqual(render.post_text("", camp), "#BrandClipper #valorant")

    def test_heading_accent_tokens(self):
        self.assertEqual(captions._heading_tokens("He hits *1v4 clutch*"),
                         [("He", False), ("hits", False), ("1v4", True), ("clutch", True)])

    def test_pagination_respects_max_words_and_sentences(self):
        words = [{"text": w[2], "start": w[0], "end": w[1], "emoji": ""} for w in WORDS]
        pages = captions.paginate(words, {"font": "montserrat-black", "size": 80, "max_words": 3, "max_lines": 2}, 9)
        self.assertTrue(all(len(p.words) <= 3 for p in pages))
        self.assertEqual(pages[0].words[-1]["text"], "watch.")  # sentence end closes the page

    def test_split_geometry_keeps_panel_aspect(self):
        geo = render.panels({"kind": "split", "split": 0.4, "facecam": {"x": 0, "y": 0, "w": 0.3, "h": 0.3},
                             "gameplay": {"x": 0.2, "y": 0, "w": 0.6, "h": 1}}, 1920, 1080)
        for part in geo["parts"]:
            _, _, w, h = part["src"]
            _, _, dw, dh = part["dst"]
            self.assertAlmostEqual(w / h, dw / dh, places=3)


if __name__ == "__main__":
    unittest.main()


class ClaudeErrorTests(unittest.TestCase):
    def test_login_errors(self):
        from app import ai
        for msg in ("Invalid API key · Please run /login", "Not logged in · Please run /login"):
            self.assertEqual(ai._classify(msg).code, "not_logged_in")

    def test_usage_limit_errors(self):
        from app import ai
        for msg in ("Claude AI usage limit reached|1731100000", "You've hit your limit · resets 3pm (Europe/London)"):
            self.assertEqual(ai._classify(msg).code, "usage_limit")

    def test_busy_errors_retry(self):
        from app import ai
        e = ai._classify("API Error: 529 Overloaded")
        self.assertEqual(e.code, "busy")
        self.assertTrue(e.retry)

    def test_missing_claude_is_explained(self):
        from app import ai
        original = ai.claude_path
        ai.claude_path = lambda: None
        try:
            with self.assertRaises(ai.AIError) as ctx:
                ai.run_claude_code("x", "y", {"type": "object"})
            self.assertEqual(ctx.exception.code, "not_installed")
        finally:
            ai.claude_path = original

    def test_json_fallback_extraction(self):
        from app import ai
        self.assertEqual(ai._extract_json('Sure! {"clips": []} done'), {"clips": []})
