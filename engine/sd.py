#!/usr/bin/env python3
"""Command-line helper for session-map: what the skill runs, and what you can run yourself.

    python sd.py on [sid] [--lang zh|en] [--tier quality|economy] [--no-open]   switch a conversation on, show its page
    python sd.py off [sid]                     switch it off (updates stop; the page is no longer served, its files stay)
    python sd.py status [sid]                  where the page is and what it cost so far
    python sd.py estimate [sid]                expected cost and time of the first build
    python sd.py url [sid] | open [sid]        print the page address | open it in the system browser
    python sd.py rebuild [sid] [--tier ...]    build the page again from turn 1 (switched-on conversations only)
    python sd.py serve | stop                  start | stop the local page server
    python sd.py doctor [--model-check]        check Python, the Copilot CLI, folders, server (and one tiny model call)

sid defaults to the current conversation (COPILOT_AGENT_SESSION_ID, set in the agent's shell commands).
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402

ECONOMY_SHARE = 0.45  # first build with the economy models: about this share of a quality build (measured once: 65 vs ~140)


def _sid(a):
    sid = getattr(a, "sid", None) or os.environ.get("COPILOT_AGENT_SESSION_ID") or ""
    if not core.SID_RE.match(sid):
        raise SystemExit("session-map: no conversation id (pass it, or run this from inside a Copilot conversation)")
    if not core.session_dir(sid):
        raise SystemExit(f"session-map: conversation {sid} not found in {core.STATE}")
    return sid


def _ping(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=0.8) as r:
            j = json.loads(r.read().decode("utf-8"))
            return j if j.get("app") == core.APP and j.get("home") == str(core.HOME_DIR) else None
    except Exception:
        return None


def ensure_server():
    """The running page server for this Copilot home (started if needed, restarted after a plugin update) -> port."""
    info = core.server_info()
    port = info.get("port")
    live = _ping(port) if port else None
    if live and live.get("version") == core.VERSION:
        return port
    if live and info.get("key"):   # an older version of this plugin is serving: replace it
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/quit?k={info['key']}", timeout=1).read()
        except Exception:
            pass
        time.sleep(0.5)
    (core.DATA / "server.json").unlink(missing_ok=True)
    core.spawn([sys.executable, HERE / "server.py"], log_to=core.DATA / "server.log")
    for _ in range(60):
        time.sleep(0.2)
        info = core.server_info()
        if info.get("port") and _ping(info["port"]):
            return info["port"]
    try:
        tail = (core.DATA / "server.log").read_text(encoding="utf-8").strip().splitlines()[-3:]
    except OSError:
        tail = []
    raise SystemExit("session-map: the page server did not start. " + " | ".join(tail))


def estimate(sid, tier=None):
    """Expected cost and time of a first build, from the size of the conversation in rough tokens: Chinese
    characters count one each, other characters one per 3.5. Fitted on 9 measured quality builds (161 credits for
    a 6-turn conversation ... 917 for 109 turns), all within ±20%: credits = 197 * U^0.383, U in thousands."""
    import pack
    pk = pack.build(sid, idmap_path=core.cache_dir(sid) / "ids.json")
    tx = pack.transcript(pk)
    han = len(core.CJK.findall(tx))
    u = max(0.3, (han + (len(tx) - han) / 3.5) / 1000)
    tier = tier or core.on_options(sid).get("tier") or core.settings()["first_tier"]
    q = 197 * u ** 0.383
    cr = q if tier == "quality" else q * ECONOMY_SHARE
    mins = 4.7 * u ** 0.367
    r10 = lambda x: int(math.ceil(x / 10.0) * 10)
    return {"sid": sid, "lang": pk["lang"], "turns": pk["through"], "your_turns": sum(1 for t in pk["turns"] if t["from"] == "user"),
            "tier": tier, "credits_low": r10(cr * 0.8), "credits_high": r10(cr * 1.25), "minutes_low": max(2, round(mins * 0.7)),
            "minutes_high": max(4, round(mins * 1.4)), "update_credits": "10–40 per update (economy)"}


def cmd_on(a):
    sid = _sid(a)
    m = core.marker(sid)
    m.parent.mkdir(parents=True, exist_ok=True)
    opts = core.on_options(sid)
    if a.lang:
        opts["lang"] = a.lang
    if a.tier:
        opts["tier"] = a.tier
    m.write_text(" ".join(f"{k}={v}" for k, v in opts.items()) + "\n", encoding="utf-8")
    port = ensure_server()
    url = core.page_url(sid, port)
    has_page = core.page_path(sid).is_file()
    est = None if has_page else estimate(sid)
    core.spawn([sys.executable, HERE / "run.py", sid])          # builds now if this turn is already finished
    out = {"on": True, "url": url, "page_ready": has_page, "estimate": est}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if not a.no_open and core.settings().get("open_browser", True):
        _open(url)


def cmd_off(a):
    sid = _sid(a)
    core.marker(sid).unlink(missing_ok=True)
    print(json.dumps({"on": False, "page": str(core.page_path(sid)) if core.page_path(sid).exists() else None}, ensure_ascii=False))


def cmd_status(a):
    sid = _sid(a)
    info = core.server_info()
    port = info.get("port") if info.get("port") and _ping(info["port"]) else None
    try:
        costs = json.loads((core.cache_dir(sid) / "costs.json").read_text(encoding="utf-8"))
    except Exception:
        costs = []
    try:
        meta = json.loads((core.cache_dir(sid) / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        meta = {}
    try:
        tail = (core.out_dir(sid) / "run.log").read_text(encoding="utf-8").strip().splitlines()[-4:]
    except OSError:
        tail = []
    lock = core.cache_dir(sid) / "run.lock"
    done = core.done_turns(sid)
    print(json.dumps({"sid": sid, "on": core.is_on(sid), "options": core.on_options(sid), "turns_done": done[-1]["n"] if done else 0,
                      "page_through": meta.get("through") or 0, "lang": meta.get("lang"), "running": lock.exists(),
                      "credits_total": round(sum(c.get("credits") or 0 for c in costs), 2), "model_calls": len(costs),
                      "url": core.page_url(sid, port) if port else None, "server": "running" if port else "stopped",
                      "page_file": str(core.page_path(sid)), "log": tail}, ensure_ascii=False, indent=1))


def _open(url):
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", url])
        elif core.WINDOWS:
            os.startfile(url)   # noqa: S606
        else:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        import webbrowser
        webbrowser.open(url)


def cmd_url(a):
    print(core.page_url(_sid(a), ensure_server()))


def cmd_open(a):
    url = core.page_url(_sid(a), ensure_server())
    print(url)
    _open(url)


def cmd_estimate(a):
    print(json.dumps(estimate(_sid(a), a.tier), ensure_ascii=False, indent=1))


def cmd_rebuild(a):
    sid = _sid(a)
    if not core.is_on(sid):   # the server would not show the result: spend nothing
        raise SystemExit("session-map: this conversation is switched off, so its page is not served; switch it on first (sd.py on)")
    lock = core.cache_dir(sid) / "run.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 1800:
        raise SystemExit("session-map: an update of this page is running; try again when it finishes")
    shutil.rmtree(core.cache_dir(sid), ignore_errors=True)
    core.data_path(sid).unlink(missing_ok=True)
    est = estimate(sid, a.tier)
    args = [sys.executable, HERE / "run.py", sid, "--force"] + (["--tier", a.tier] if a.tier else [])
    core.spawn(args)
    print(json.dumps({"rebuilding": True, "estimate": est, "url": core.page_url(sid, ensure_server())}, ensure_ascii=False, indent=1))


def cmd_serve(a):
    print(f"http://127.0.0.1:{ensure_server()}/")


def cmd_stop(a):
    info = core.server_info()
    if info.get("port") and info.get("key") and _ping(info["port"]):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/quit?k={info['key']}", timeout=1).read()
        except Exception:
            pass
    (core.DATA / "server.json").unlink(missing_ok=True)
    print("stopped")


def cmd_doctor(a):
    import llm
    rows = [("python", sys.version.split()[0], sys.version_info >= (3, 9)), ("copilot home", str(core.HOME_DIR), core.STATE.is_dir()),
            ("data folder", str(core.DATA), True)]
    try:
        exe = llm.copilot_exe()
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[:1]
        rows.append(("copilot cli", f"{exe} {v[0] if v else ''}", True))
    except Exception as e:   # noqa: BLE001
        rows.append(("copilot cli", str(e), False))
    try:
        from zoneinfo import ZoneInfo  # noqa: F401
        rows.append(("zoneinfo", "ok (local time is used unless \"timezone\" is set)", True))
    except Exception:
        rows.append(("zoneinfo", "missing; local time is used", True))
    info = core.server_info()
    rows.append(("page server", f"port {info.get('port')}" if info.get("port") and _ping(info["port"]) else "not running (starts on demand)", True))
    s = core.settings()
    rows.append(("models", f"quality={s['models']['quality']} economy={s['models']['economy']}; first build {s['first_tier']}, updates {s['update_tier']}", True))
    if a.model_check:
        try:
            out, cr, secs, used = llm.run("Reply with exactly the word OK.", s["models"]["economy"], timeout=180, tag="doctor")
            rows.append(("model call", f"{out.strip()[:20]!r} with {used} in {secs}s, {cr} credits", "OK" in out))
        except Exception as e:   # noqa: BLE001
            rows.append(("model call", str(e)[:300], False))
    for k, v, ok in rows:
        print(f"{'ok ' if ok else 'BAD'} {k:12} {v}")
    sys.exit(0 if all(ok for _, _, ok in rows) else 1)


def main():
    ap = argparse.ArgumentParser(prog="session-map")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("on")
    p.add_argument("sid", nargs="?")
    p.add_argument("--lang", choices=["zh", "en"])
    p.add_argument("--tier", choices=["quality", "economy"], help="models of the first build")
    p.add_argument("--no-open", action="store_true", help="do not open the system browser (the Copilot app shows the page in its panel)")
    p.set_defaults(f=cmd_on)
    for name, f in (("off", cmd_off), ("status", cmd_status), ("url", cmd_url), ("open", cmd_open)):
        p = sp.add_parser(name)
        p.add_argument("sid", nargs="?")
        p.set_defaults(f=f)
    for name, f in (("estimate", cmd_estimate), ("rebuild", cmd_rebuild)):
        p = sp.add_parser(name)
        p.add_argument("sid", nargs="?")
        p.add_argument("--tier", choices=["quality", "economy"])
        p.set_defaults(f=f)
    sp.add_parser("serve").set_defaults(f=cmd_serve)
    sp.add_parser("stop").set_defaults(f=cmd_stop)
    p = sp.add_parser("doctor")
    p.add_argument("--model-check", action="store_true", help="also make one tiny model call (about 2–3 credits)")
    p.set_defaults(f=cmd_doctor)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
