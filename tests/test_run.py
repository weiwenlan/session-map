"""The auto-runner's decisions (run.step / run.main), with the turns and the writer stubbed: no model call, no real
conversation touched. The case that matters most: the first time a conversation is switched on there is no page yet,
and the runner builds the whole page (writer --stage full, the conversation map included) whatever --every says."""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.mkdtemp(prefix="sm-test-")
atexit.register(shutil.rmtree, TMP, True)        # the scratch home goes away with the test run
os.environ["COPILOT_HOME"] = TMP                 # before core is imported: everything lives in a scratch home
os.environ.pop("SESSION_MAP_DATA", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import core  # noqa: E402
import run as R  # noqa: E402

SID = "0000c0de-0000-4000-8000-000000000004"


def turns(*spec):
    return [{"n": n, "from": who, "done": True} for n, who in spec]


class Step(unittest.TestCase):
    def setUp(self):
        self.cache = core.cache_dir(SID)
        self.cache.mkdir(parents=True, exist_ok=True)
        for f in ("meta.json",):
            (self.cache / f).unlink(missing_ok=True)
        self.calls, self.rc = [], 0
        self._run, self._turns, self._settings = R.subprocess.run, R.done_turns, core.settings
        R.subprocess.run = lambda args, **kw: (self.calls.append([str(a) for a in args]),
                                               SimpleNamespace(returncode=self.rc, stdout="cost this run: 1.0", stderr=""))[1]

    def tearDown(self):
        R.subprocess.run, R.done_turns, core.settings = self._run, self._turns, self._settings

    def go(self, ts, through=None, every=3, tier=None):
        R.done_turns = lambda sid: ts
        if through is not None:
            (self.cache / "meta.json").write_text(json.dumps({"through": through}), encoding="utf-8")
        R.step(SID, self.cache, tier, every)
        w = [c for c in self.calls if c[1].endswith("writer.py")]
        return w, [c for c in self.calls if c[1].endswith("render.py")]

    def test_first_time_is_a_full_build_whatever_every_says(self):
        w, r = self.go(turns((1, "user")))
        self.assertEqual(w[0][w[0].index("--stage") + 1], "full")
        self.assertEqual(w[0][w[0].index("--tier") + 1], "quality")   # first_tier default
        self.assertEqual(len(r), 1)

    def test_first_tier_setting_and_switch_file(self):
        core.settings = lambda: dict(self._settings(), first_tier="economy")
        w, _ = self.go(turns((1, "user")))
        self.assertEqual(w[0][w[0].index("--tier") + 1], "economy")

    def test_no_finished_turn_yet_builds_nothing(self):
        self.assertEqual(self.go([]), ([], []))
        self.assertIn("no finished turn yet", (self.cache.parent / "run.log").read_text(encoding="utf-8"))

    def test_reports_pile_up_until_every(self):
        self.assertEqual(self.go(turns((10, "user"), (11, "subagent"), (12, "agent")), through=10), ([], []))
        w, _ = self.go(turns((10, "user"), (11, "subagent"), (12, "agent"), (13, "subagent")), through=10)
        self.assertEqual(w[0][w[0].index("--stage") + 1], "update")
        self.assertEqual(w[0][w[0].index("--tier") + 1], "economy")   # update_tier default

    def test_the_users_own_turn_updates_at_once(self):
        w, _ = self.go(turns((10, "user"), (11, "user")), through=10)
        self.assertEqual(w[0][w[0].index("--stage") + 1], "update")

    def test_up_to_date_calls_nothing(self):
        self.assertEqual(self.go(turns((10, "user"), (12, "user")), through=12), ([], []))

    def test_a_failed_build_is_not_rendered(self):
        self.rc = 1
        w, r = self.go(turns((1, "user")))
        self.assertEqual((len(w), len(r)), (1, 0))
        self.assertTrue((self.cache.parent / "last-error.txt").exists())


class OptIn(unittest.TestCase):
    """Without --force the runner needs files/digest.on (the skill's switch)."""
    def test_not_switched_on_does_nothing(self):
        d = core.STATE / SID
        (d / "files").mkdir(parents=True, exist_ok=True)
        (d / "events.jsonl").write_text("", encoding="utf-8")
        old = R.step, sys.argv
        seen = []
        R.step = lambda *a: seen.append(a)
        try:
            sys.argv = ["run.py", SID]
            R.main()
            self.assertEqual(seen, [])
            core.marker(SID).write_text("lang=en", encoding="utf-8")
            R.main()
            self.assertEqual(len(seen), 1)
            self.assertFalse((core.cache_dir(SID) / "run.lock").exists())   # the lock is released
            core.marker(SID).unlink()
            sys.argv = ["run.py", SID, "--force", "--tier", "economy", "--every", "2"]
            R.main()
            self.assertEqual(seen[-1][2:], ("economy", 2))
        finally:
            R.step, sys.argv = old

    def test_rebuild_needs_the_switch(self):
        """sd.py rebuild of a switched-off conversation deletes nothing and starts nothing: the server would not show it."""
        import sd
        (core.STATE / SID / "files").mkdir(parents=True, exist_ok=True)
        (core.STATE / SID / "events.jsonl").write_text("", encoding="utf-8")
        core.marker(SID).unlink(missing_ok=True)
        keep = core.cache_dir(SID) / "meta.json"
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_text("{}", encoding="utf-8")
        old, seen = core.spawn, []
        core.spawn = lambda *a, **kw: seen.append(a)
        try:
            with self.assertRaises(SystemExit):
                sd.cmd_rebuild(SimpleNamespace(sid=SID, tier=None))
        finally:
            core.spawn = old
        self.assertEqual((seen, keep.exists()), ([], True))


if __name__ == "__main__":
    unittest.main()
