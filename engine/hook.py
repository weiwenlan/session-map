#!/usr/bin/env python3
"""agentStop hook: when a switched-on conversation finishes a turn, update its page in the background.

Copilot CLI pipes the hook payload ({"sessionId": ...}) to stdin; the PowerShell command passes it as --sid instead.
Returns within a fraction of a second in every case:
  - inside a model call this plugin started (SESSION_MAP_CHILD is set): nothing;
  - a conversation without files/digest.on (you did not switch it on): nothing — no process, no cost;
  - otherwise: starts run.py in the background (it batches turns and skips when nothing is new) and, if the page
    server is not running, starts it too so an open page keeps updating.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402


def session_id():
    args = sys.argv[1:]
    if "--sid" in args and args.index("--sid") + 1 < len(args):
        return args[args.index("--sid") + 1]
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        j = json.loads(raw or "{}")
    except Exception:
        return ""
    return str(j.get("sessionId") or j.get("session_id") or "")


def main():
    trace = os.environ.get("SESSION_MAP_TRACE")
    if os.environ.get(core.CHILD_ENV):
        if trace:
            core.log("hook: inside a model call of this plugin, skipped")
        return
    sid = session_id()
    if trace:
        core.log(f"hook: sid={sid} on={core.is_on(sid)} root={os.environ.get('COPILOT_PLUGIN_ROOT')} "
                 f"data={os.environ.get('COPILOT_PLUGIN_DATA')} depth={os.environ.get('COPILOT_HOOK_DEPTH')}")
    if not core.is_on(sid) or not core.session_dir(sid):
        return
    core.spawn([sys.executable, HERE / "run.py", sid])
    info = core.server_info()
    if not core.pid_alive(info.get("pid")):
        core.spawn([sys.executable, HERE / "server.py"], log_to=core.DATA / "server.log")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:   # a hook must never break the conversation
        core.log(f"hook error: {e!r}")
