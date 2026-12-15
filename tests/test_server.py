"""The page server's opt-in gate (server.py): a conversation's page, its original turns and its build status are
served only while it is switched on (session-state/<id>/files/digest.on). Runs the real server on a scratch Copilot
home and a free port; no model call, no build started, no real conversation touched."""
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="sm-test-")
atexit.register(shutil.rmtree, TMP, True)        # the scratch home goes away with the test run
os.environ["COPILOT_HOME"] = TMP                 # before core is imported: everything lives in a scratch home
os.environ.pop("SESSION_MAP_DATA", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import core  # noqa: E402
import server as S  # noqa: E402

ON = "0000a0a0-0000-4000-8000-00000000000a"
OFF = "0000b0b0-0000-4000-8000-00000000000b"
GONE = "0000c0c0-0000-4000-8000-00000000000c"   # no such conversation
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def conversation(sid, secret):
    """Two finished turns, plus the page, log and last error of an earlier build; every one of them carries `secret`."""
    d = core.STATE / sid
    (d / "files").mkdir(parents=True, exist_ok=True)
    ev = []
    for n in (1, 2):
        ev += [{"type": "user.message", "timestamp": f"2026-12-15T10:0{n}:00Z", "data": {"content": f"question {n} {secret}"}},
               {"type": "assistant.message", "data": {"content": f"answer {n} {secret}"}},
               {"type": "assistant.turn_end", "data": {}}]
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev), encoding="utf-8")
    cache = core.cache_dir(sid)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "meta.json").write_text(json.dumps({"through": 2}), encoding="utf-8")   # up to date: nothing to catch up
    (cache / "costs.json").write_text(json.dumps([{"credits": 12.5, "stage": "full"}]), encoding="utf-8")
    core.page_path(sid).write_text(f'<!doctype html><title>map</title><script id="alt-data" type="application/json">'
                                   f'{{"secret": "{secret}"}}</script><script>/* page */</script>', encoding="utf-8")
    (core.out_dir(sid) / "run.log").write_text(f"2026-12-15T10:03:00\tfull/quality #1–#2 rc=0 30s :: {secret}\n", encoding="utf-8")
    (core.out_dir(sid) / "last-error.txt").write_text(f"Traceback: {secret}\n", encoding="utf-8")


class Gate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conversation(ON, "SECRET-ON")
        conversation(OFF, "SECRET-OFF")
        (core.out_dir(ON) / "last-error.txt").unlink()
        core.marker(ON).write_text("lang=en\n", encoding="utf-8")
        cls.spawned, cls.opened = [], []
        cls._spawn, cls._parse = core.spawn, core.parse_turns
        core.spawn = lambda args, **kw: cls.spawned.append(" ".join(map(str, args)))    # never start a real build
        core.parse_turns = lambda path: (cls.opened.append(str(path)), cls._parse(path))[1]
        cls.srv = S.Server(("127.0.0.1", 0), S.H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        core.spawn, core.parse_turns = cls._spawn, cls._parse

    def get(self, path, lang="en-US,en;q=0.9"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers={"Accept-Language": lang})
        try:
            with NO_PROXY.open(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode("utf-8")

    def test_not_switched_on_gets_nothing_from_any_route(self):
        seen = {}
        for sid in (OFF, GONE):
            code, body = self.get(f"/api/session?s={sid}")
            self.assertEqual((code, json.loads(body)), (403, {"error": "not switched on"}))
            code, page = self.get(f"/?s={sid}")
            self.assertEqual(code, 200)
            self.assertIn("is not switched on", page)
            for leak in ("SECRET", 'id="alt-data"', S.OPEN_TOKEN):
                self.assertNotIn(leak, page)
            code, body = self.get(f"/api/status?s={sid}")
            self.assertEqual((code, json.loads(body)), (200, {"sid": sid, "on": False, "page": False}))
            seen[sid] = page.replace(sid, "<id>")
        self.assertEqual(seen[OFF], seen[GONE])                     # the same answer whether or not it exists
        self.assertEqual([p for p in self.opened if OFF in p], [])  # its conversation file is never even read
        self.assertEqual([a for a in self.spawned if OFF in a], [])

    def test_switched_on_works_as_before(self):
        code, body = self.get(f"/api/session?s={ON}")
        self.assertEqual(code, 200)
        turns = json.loads(body)["turns"]
        self.assertEqual([(t["n"], t["user"], t["answer"], t["from"], t["done"]) for t in turns],
                         [(1, "question 1 SECRET-ON", "answer 1 SECRET-ON", "user", True),
                          (2, "question 2 SECRET-ON", "answer 2 SECRET-ON", "user", True)])
        code, page = self.get(f"/?s={ON}")
        self.assertEqual(code, 200)
        self.assertIn('{"secret": "SECRET-ON"}', page)
        self.assertIn(f"const OPEN_TOKEN='{S.OPEN_TOKEN}'", page)
        st = json.loads(self.get(f"/api/status?s={ON}")[1])
        self.assertEqual((st["on"], st["page"], st["done"], st["through"], st["credits"]), (True, True, 2, 2, 12.5))

    def test_the_switch_is_read_on_every_request(self):
        mk = core.marker(ON)
        try:
            mk.unlink()                                          # sd.py off
            self.assertEqual(self.get(f"/api/session?s={ON}")[0], 403)
            self.assertNotIn("SECRET", self.get(f"/?s={ON}")[1])
            self.assertEqual(json.loads(self.get(f"/api/status?s={ON}")[1])["on"], False)
        finally:
            mk.write_text("lang=en\n", encoding="utf-8")         # sd.py on
        self.assertEqual(self.get(f"/api/session?s={ON}")[0], 200)
        self.assertIn("SECRET-ON", self.get(f"/?s={ON}")[1])

    def test_notice_language_comes_from_the_browser_not_the_conversation(self):
        self.assertIn("还没开脉络", self.get(f"/?s={OFF}", lang="zh-CN,zh;q=0.9,en;q=0.8")[1])
        self.assertIn("is not switched on", self.get(f"/?s={OFF}", lang="en-GB,zh-CN;q=0.5")[1])

    def test_a_malformed_id_is_refused(self):
        for path in ("/api/session", "/api/session?s=../../etc", "/api/status?s=x", "/?s=nope"):
            self.assertEqual(self.get(path)[0], 400, path)


if __name__ == "__main__":
    unittest.main()
