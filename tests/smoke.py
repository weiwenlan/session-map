#!/usr/bin/env python3
"""End-to-end smoke test in a scratch Copilot home (real Copilot CLI, real model calls; about 300–400 credits).

    python tests/smoke.py [--home DIR] [--fixture SID] [--keep] [--report out.json]

1. installs this plugin into the scratch home with `copilot plugin install` and checks it is listed;
2. copies a fixture conversation in, switches it on with sd.py (the skill's command), waits for the first build and
   checks the page answers 200 with its data;
3. hook gate with real turns (`copilot -p`, the plugin's agentStop hook runs as installed):
   a conversation not switched on -> the hook logs on=False, nothing is built, and the page server shows neither a
   page nor its turns; switched on -> the next turn's hook builds the page; one more turn -> an incremental update;
   switched off again -> the page and its turns are no longer served;
4. stops the page server (the scratch home is deleted unless --keep).
Prints a JSON report (and writes it to --report).
"""
import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
WIN = os.name == "nt"


def copilot():
    exe = shutil.which("copilot")
    if not exe:
        raise SystemExit("copilot CLI not found")
    return exe


def sh(args, env, timeout=600, stdin=None):
    r = subprocess.run([str(a) for a in args], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, input=stdin, cwd=tempfile.gettempdir())
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def get(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:   # noqa: BLE001
        return 0, str(e)


def wait_built(data, sid, want, limit=1500):
    """Wait until <data>/sessions/<sid>/cache/meta.json says through >= want (or the build failed)."""
    t0 = time.time()
    meta = data / "sessions" / sid / "cache" / "meta.json"
    while time.time() - t0 < limit:
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            if (m.get("through") or 0) >= want and (data / "sessions" / sid / "page.html").exists() \
                    and not (data / "sessions" / sid / "cache" / "run.lock").exists():
                return True, round(time.time() - t0)
        except Exception:
            pass
        err = data / "sessions" / sid / "last-error.txt"
        if err.exists() and not (data / "sessions" / sid / "cache" / "run.lock").exists() and not meta.exists():
            return False, err.read_text(encoding="utf-8")[-800:]
        time.sleep(5)
    return False, "timeout"


class Acp:
    """One real session over `copilot --acp` (Copilot CLI 1.0.115 does not run plugin hooks in `-p` prompt mode)."""

    def __init__(self, env):
        self.p = subprocess.Popen([copilot(), "--acp", "--model", "claude-haiku-4.5", "--no-custom-instructions", "--no-auto-update"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                  cwd=tempfile.gettempdir(), text=True, encoding="utf-8", errors="replace",
                                  creationflags=0x08000000 if WIN else 0)
        self.q, self.n = queue.Queue(), 0
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()
        self.req("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        self.sid = self.req("session/new", {"cwd": tempfile.gettempdir(), "mcpServers": []})["result"]["sessionId"]

    def req(self, method, params, timeout=300):
        self.n += 1
        i = self.n
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                m = json.loads(self.q.get(timeout=1))
            except Exception:
                continue
            if m.get("id") == i and ("result" in m or "error" in m):
                return m
            if "method" in m and "id" in m:   # a permission request: decline
                self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"outcome": {"outcome": "cancelled"}}}) + "\n")
                self.p.stdin.flush()
        return {"error": f"timeout {method}"}

    def turn(self, text):
        r = self.req("session/prompt", {"sessionId": self.sid, "prompt": [{"type": "text", "text": text}]})
        return (0 if (r.get("result") or {}).get("stopReason") == "end_turn" else 1), json.dumps(r)[-300:]

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=30)
        except Exception:
            self.p.kill()


def costs(data, sid):
    try:
        c = json.loads((data / "sessions" / sid / "cache" / "costs.json").read_text(encoding="utf-8"))
    except Exception:
        return 0.0, 0
    return round(sum(x.get("credits") or 0 for x in c), 2), len(c)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home")
    ap.add_argument("--fixture", default="0000e0e0-0000-4000-8000-000000000005")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--report")
    ap.add_argument("--skip-fixture", action="store_true")
    ap.add_argument("--skip-hook", action="store_true")
    ap.add_argument("--acp", action="store_true", help="run the hook turns in a real session (copilot --acp) instead of copilot -p")
    a = ap.parse_args()
    for st in (sys.stdout, sys.stderr):   # a piped stdout on Windows uses the ANSI code page (e.g. GBK)
        try:
            st.reconfigure(errors="replace")
        except Exception:
            pass
    home = Path(a.home or tempfile.mkdtemp(prefix="sm-smoke-")) / "home"
    home.mkdir(parents=True, exist_ok=True)
    # the scratch home signs in as you: copy only your login name (no token) from your own Copilot config
    try:
        mine = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot") / "config.json"
        cfg = json.loads("\n".join(l for l in mine.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("//")))
        seed = {k: cfg[k] for k in ("loggedInUsers", "lastLoggedInUser") if k in cfg}
        if seed and not (home / "config.json").exists():
            (home / "config.json").write_text(json.dumps(seed), encoding="utf-8")
    except Exception:
        pass
    env = dict(os.environ, COPILOT_HOME=str(home), COPILOT_AUTO_UPDATE="false", SESSION_MAP_TRACE="1")
    env.pop("SESSION_MAP_DATA", None)
    data = home / "session-map"
    py = [sys.executable]
    sd = ROOT / "engine" / "sd.py"
    rep = {"platform": sys.platform, "python": sys.version.split()[0], "home": str(home), "checks": [], "spend": {}}

    def check(name, ok, info=""):
        rep["checks"].append({"name": name, "ok": bool(ok), "info": str(info)[:600]})
        print(("PASS " if ok else "FAIL ") + name + (f" :: {str(info)[:200]}" if info else ""), flush=True)

    rc, out = sh([copilot(), "--version"], env)
    rep["copilot"] = out.strip().splitlines()[0] if out.strip() else ""
    # 1. install
    rc, out = sh([copilot(), "plugin", "install", ROOT], env, timeout=300)
    check("plugin install", rc == 0 and "installed" in out.lower(), out.strip().splitlines()[0] if out.strip() else rc)
    rc, out = sh([copilot(), "plugin", "list", "--json"], env)
    try:
        names = [p.get("name") for p in json.loads(out[out.find("["):out.rfind("]") + 1])]
    except Exception:
        names = []
    check("plugin listed", "session-map" in names, names)
    rc, out = sh([copilot(), "skill", "list"], env)
    check("skill session-map loaded", "session-map" in out, out.strip()[-300:])
    # 2. fixture first build through the skill's command
    if not a.skip_fixture:
        fx = a.fixture
        shutil.copytree(FIX / fx, home / "session-state" / fx)
        t0 = time.time()
        rc, out = sh(py + [sd, "on", fx, "--no-open"], env, timeout=120)
        try:
            j = json.loads(out[out.find("{"):out.rfind("}") + 1])
        except Exception:
            j = {}
        check("sd.py on (fixture)", rc == 0 and j.get("on") and j.get("url"), out[-300:])
        rep["fixture_estimate"] = j.get("estimate")
        ok, info = wait_built(data, fx, 1)
        cr, n = costs(data, fx)
        rep["spend"]["fixture_first_build"] = {"credits": cr, "calls": n, "secs": round(time.time() - t0)}
        check("fixture first build finished", ok, info)
        url = j.get("url") or ""
        code, body = get(url) if url else (0, "")
        check("fixture page 200 with data", code == 200 and 'id="alt-data"' in body, f"{code} {len(body)} bytes {url}")
        try:
            dj = json.loads((data / "sessions" / fx / "digest.json").read_text(encoding="utf-8"))
            flow = (dj.get("page") or {}).get("flow") or {}
            check("fixture page has the conversation map", len(flow.get("nodes") or []) >= 2, f"{len(flow.get('nodes') or [])} steps, lang {dj.get('lang')}")
        except Exception as e:   # noqa: BLE001
            check("fixture page has the conversation map", False, e)
        port = json.loads((data / "server.json").read_text(encoding="utf-8")).get("port")
        code, body = get(f"http://127.0.0.1:{port}/api/ping")
        check("server /api/ping", code == 200 and "session-map" in body, body[:120])
    # 3. hook gate with real turns
    if not a.skip_hook:
        acp = Acp(env) if a.acp else None
        s = acp.sid if acp else str(uuid.uuid4())
        turn = acp.turn if acp else lambda text: sh([copilot(), "-p", text, "--session-id", s, "--model", "claude-haiku-4.5", "--available-tools",
                                                     "--no-custom-instructions", "--no-ask-user", "--no-auto-update", "--no-color"], env, timeout=300)
        rc, out = turn("I am planning a small vegetable garden: tomatoes or peppers first? Give two options in two short lines.")
        check("turn 1 (not switched on) ran", rc == 0, out[-200:])
        time.sleep(4)
        log = (data / "plugin.log").read_text(encoding="utf-8") if (data / "plugin.log").exists() else ""
        check("hook fired, conversation off -> nothing", f"hook: sid={s} on=False" in log and not (data / "sessions" / s / "cache" / "meta.json").exists(),
              [l for l in log.splitlines() if s in l][-2:])
        sh(py + [sd, "serve"], env, timeout=120)
        port = json.loads((data / "server.json").read_text(encoding="utf-8")).get("port")
        code, _ = get(f"http://127.0.0.1:{port}/api/session?s={s}")
        code2, body2 = get(f"http://127.0.0.1:{port}/?s={s}")
        check("conversation off -> server shows neither its turns nor a page", code == 403 and code2 == 200 and "vegetable" not in body2
              and 'id="alt-data"' not in body2, f"/api/session {code}, / {code2} {len(body2)} bytes")
        mk = home / "session-state" / s / "files" / "digest.on"
        mk.parent.mkdir(parents=True, exist_ok=True)
        mk.write_text("tier=economy\n", encoding="utf-8")
        t0 = time.time()
        rc, out = turn("Let's do tomatoes. What should I buy this weekend? Two lines.")
        check("turn 2 (switched on) ran", rc == 0, out[-200:])
        time.sleep(4)
        log = (data / "plugin.log").read_text(encoding="utf-8") if (data / "plugin.log").exists() else ""
        check("hook fired, conversation on -> build started", f"hook: sid={s} on=True" in log, [l for l in log.splitlines() if s in l][-2:])
        ok, info = wait_built(data, s, 2)
        cr1, n1 = costs(data, s)
        rep["spend"]["hook_first_build_economy"] = {"credits": cr1, "calls": n1, "secs": round(time.time() - t0)}
        check("hook built the page", ok, info)
        t0 = time.time()
        rc, out = turn("Also: how often should I water them in July? One line.")
        check("turn 3 ran", rc == 0, out[-200:])
        ok, info = wait_built(data, s, 3)
        cr2, n2 = costs(data, s)
        rep["spend"]["hook_incremental_update"] = {"credits": round(cr2 - cr1, 2), "calls": n2 - n1, "secs": round(time.time() - t0)}
        runlog = (data / "sessions" / s / "run.log").read_text(encoding="utf-8") if (data / "sessions" / s / "run.log").exists() else ""
        check("hook updated the page incrementally", ok and "update/" in runlog, runlog.strip().splitlines()[-2:])
        port = json.loads((data / "server.json").read_text(encoding="utf-8")).get("port") if (data / "server.json").exists() else None
        if port:
            code, body = get(f"http://127.0.0.1:{port}/?s={s}")
            check("hook-built page 200 with data", code == 200 and 'id="alt-data"' in body, f"{code} {len(body)} bytes")
            code, body = get(f"http://127.0.0.1:{port}/api/session?s={s}")
            check("conversation on -> /api/session has its turns", code == 200 and "vegetable" in body, f"{code} {len(body)} bytes")
            sh(py + [sd, "off", s], env)
            code, _ = get(f"http://127.0.0.1:{port}/api/session?s={s}")
            code2, body2 = get(f"http://127.0.0.1:{port}/?s={s}")
            check("switched off again -> page and turns no longer served", code == 403 and code2 == 200 and 'id="alt-data"' not in body2,
                  f"/api/session {code}, / {code2} {len(body2)} bytes")
        rep["turn_spend_note"] = "the three conversation turns themselves (claude-haiku-4.5) cost about 2-3 credits each"
        rep["turn_mode"] = "acp" if acp else "prompt (-p)"
        if acp:
            acp.close()
    sh(py + [sd, "stop"], env)
    rep["passed"] = sum(c["ok"] for c in rep["checks"])
    rep["total"] = len(rep["checks"])
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if a.report:
        Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if not a.keep:
        shutil.rmtree(home.parent, ignore_errors=True)
    sys.exit(0 if rep["passed"] == rep["total"] else 1)


if __name__ == "__main__":
    main()
