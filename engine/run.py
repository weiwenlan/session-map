#!/usr/bin/env python3
"""Keeps one conversation's page up to date: a full build the first time, an incremental update after that.

    python run.py <sid> [--force] [--tier quality|economy] [--every N]

Called by the agentStop hook (hook.py) and by the page server while a page is open; both return at once and leave
this running in the background.

- Only for conversations you switched on (session-state/<id>/files/digest.on, written by the skill), or with --force.
- One runner per conversation: a lock in <data>/sessions/<id>/cache/run.lock (stale after 30 min). A turn that ends
  while a run is going leaves a pending mark, and the runner goes round once more, so a burst of turns costs one
  update, not one per turn.
- No page yet -> full build from turn 1, whatever --every says (models of the "first_tier" setting, or tier=... in the
  switch file). A conversation with no finished turn yet is left for its next turn.
- Later -> incremental update with the "update_tier" models, when the user spoke or --every N turns piled up (reports
  from other sessions in between are folded into the next update). Nothing new -> no model call at all.
- Each step is logged to <data>/sessions/<id>/run.log (stage, turns, credits, seconds); every model call is appended
  to cache/costs.json and cache/meta.json says how far the page is ("through").
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402

NO_WINDOW = 0x08000000 if core.WINDOWS else 0


def done_turns(sid):
    return core.done_turns(sid)


def log(cache, msg):
    with open(cache.parent / "run.log", "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{msg}\n")


def step(sid, cache, tier, every):
    meta = json.loads((cache / "meta.json").read_text(encoding="utf-8")) if (cache / "meta.json").exists() else {}
    turns = done_turns(sid)
    if not turns:   # switched on before its first turn finished: nothing to build yet, the next turn's hook builds it
        log(cache, "no finished turn yet")
        return
    have, now = meta.get("through") or 0, turns[-1]["n"]
    if have and now <= have:
        log(cache, f"up to date through #{have}")
        return
    new = [t for t in turns if t["n"] > have]
    if have and len(new) < every and not any(t.get("from") == "user" for t in new):
        log(cache, f"batching: {len(new)}/{every} new turns, none from the user yet")
        return
    stage = "update" if have else "full"
    s = core.settings()
    t_ = tier or (core.on_options(sid).get("tier") if stage == "full" else None) or (s["first_tier"] if stage == "full" else s["update_tier"])
    t_ = t_ if t_ in ("quality", "economy") else "quality"
    t0 = time.time()
    r = subprocess.run([sys.executable, str(HERE / "writer.py"), sid, "--stage", stage, "--tier", t_,
                        "--label", f"auto-{time.strftime('%m%d-%H%M%S')}"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=str(HERE), creationflags=NO_WINDOW)
    out = (r.stdout or "") + (r.stderr or "")
    tail = [l for l in out.strip().splitlines() if l.startswith("cost this run")][-1:] or out.strip().splitlines()[-1:] or [""]
    if r.returncode == 0:
        subprocess.run([sys.executable, str(HERE / "render.py"), sid], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=str(HERE), creationflags=NO_WINDOW)
        (cache.parent / "last-error.txt").unlink(missing_ok=True)
    else:
        (cache.parent / "last-error.txt").write_text(out[-4000:], encoding="utf-8")
    log(cache, f"{stage}/{t_} #{have + 1}–#{now} rc={r.returncode} {round(time.time() - t0)}s :: {tail[0][:200]}")


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("sid")
    ap.add_argument("--force", action="store_true", help="run even if the conversation is not switched on")
    ap.add_argument("--tier", choices=["quality", "economy"], help="models for this run (default: first_tier / update_tier settings)")
    ap.add_argument("--every", type=int, help="update after N new turns (default: the every setting)")
    a = ap.parse_args()
    sid = a.sid
    if not core.session_dir(sid) or (not a.force and not core.is_on(sid)):
        return
    cache = core.cache_dir(sid)
    cache.mkdir(parents=True, exist_ok=True)
    lock, pend = cache / "run.lock", cache / "run.pending"
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        if time.time() - lock.stat().st_mtime < 1800:
            pend.touch()
            return
        lock.unlink(missing_ok=True)
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    try:
        while True:
            pend.unlink(missing_ok=True)
            step(sid, cache, a.tier, max(1, a.every or core.settings()["every"]))
            if not pend.exists():
                break
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
