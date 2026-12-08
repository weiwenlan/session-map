import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import flow as FL  # noqa: E402
import i18n as I18N  # noqa: E402
import writer as W  # noqa: E402


class I18nHelpers(unittest.TestCase):
    def test_display_width_uses_half_width_latin(self):
        self.assertEqual(I18N.width("中文"), 2)
        self.assertEqual(I18N.width("abcd"), 2.2)
        self.assertEqual(W.chars("中文"), 2)
        self.assertEqual(W.chars("abcd"), 2.2)

    def test_english_leak_guard_ignores_paths_urls_and_code(self):
        self.assertEqual(I18N.leak_reason("NAS backup is ready", "en"), "")
        self.assertEqual(I18N.leak_reason("中文结果", "en"), "中文文字")
        self.assertEqual(I18N.leak_reason("Backup，ready", "en"), "中文标点")
        self.assertEqual(I18N.leak_reason("`中文命令`", "en"), "")
        self.assertEqual(I18N.leak_reason("https://example.test/中文", "en"), "")
        self.assertEqual(I18N.leak_reason("/Users/me/中文.md", "en"), "")

    def test_program_fallbacks_follow_language(self):
        self.assertEqual(I18N.tr("en", "check_running", name="NAS"), "Check whether NAS is still running")
        self.assertEqual(W.auto_label({"display": "", "is_dir": False}, "en"), "File")
        self.assertEqual(W.auto_label({"display": "", "is_dir": True}, "en"), "directory")
        self.assertIn("中文", W.flow_bad("中文标签", "en"))
        self.assertEqual(W._issue_row("A1 含中文文字：English page text must not contain CJK", {"asks": [{"id": "A1"}]}), ("asks", "A1"))

    def test_english_flow_turn_patterns(self):
        for value in ("continue", "keep going", "what's the status?", "any update"):
            self.assertTrue(FL.STATUSY.match(value), value)
        for value in ("do it", "yes please", "go ahead", "sounds good"):
            self.assertTrue(FL.CONFIRM.match(value), value)
        for value in ("1. Cloud backup", "Option A: NAS", "A) USB rotation"):
            self.assertTrue(FL.OPT_LINE.match(value), value)


if __name__ == "__main__":
    unittest.main()
