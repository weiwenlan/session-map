"""writer.sanitize keeps a row's points as plain sentences, also when the model hands one back as {t, src}."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import llm  # noqa: E402
import writer as W  # noqa: E402


class ParseJson(unittest.TestCase):
    def test_first_object_kept_when_more_text_with_braces_follows(self):
        out = '{"keep": [1, 2], "merge": []}\n\n{"note": "second object"}\n\nAI Credits 3.8 (5s)\n'
        self.assertEqual(llm.parse_json(out), {"keep": [1, 2], "merge": []})

    def test_broken_json_still_raises(self):
        with self.assertRaises(ValueError):
            llm.parse_json('{"keep": [1, 2,, ]}')


class Points(unittest.TestCase):
    def test_object_points_keep_their_sentence_and_sources(self):
        a = {"src": ["A1.1"], "points": [{"t": "粗筛：快捷键加分组", "src": ["A1.2", "A1.1", "X9"]}, "细筛：调构图", "", {"src": ["A1.3"]}, ["x"]]}
        pts = W.norm_points(a, {"A1.1", "A1.2", "A1.3"})
        self.assertEqual(pts, ["粗筛：快捷键加分组", "细筛：调构图"])
        self.assertEqual(a["src"], ["A1.1", "A1.2", "A1.3"])   # a source only the evidence index knows; no repeats
        self.assertFalse(any("{" in p or "src" in p for p in pts))

    def test_capped(self):
        self.assertEqual(len(W.norm_points({"src": [], "points": [f"第{i}条" for i in range(12)]}, set())), W.POINTS_MAX)


if __name__ == "__main__":
    unittest.main()
