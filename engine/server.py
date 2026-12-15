#!/usr/bin/env python3
"""Local page server: each switched-on conversation's page at http://127.0.0.1:<port>/?s=<conversation id>.

    python server.py [--port N]          (normally started in the background by sd.py / hook.py)

- Listens on 127.0.0.1 only and answers only requests addressed to 127.0.0.1 / localhost (no DNS rebinding).
- Serves a conversation only while it is switched on (session-state/<id>/files/digest.on), checked on every request:
  for any other id, its page ("/"), its original turns (/api/session) and its build status (/api/status) all say only
  "not switched on", the same whether or not the conversation exists, and none of its files are read.
- Port: --port, else the "port" setting (47862). A port taken by something else is skipped and the next one is
  tried (up to 20); a port that already runs this server for the same Copilot home is reused. The port in use,
  the process id and the version are written to <data>/server.json, which is how sd.py finds the page.
- While a page is open it polls "/"; that poll also catches the page up (runs run.py in the background) when new
  turns have finished, so the page stays current even where hooks do not run.
- Endpoints the page uses: /api/session (original turns behind #n), /api/open (opens a link in the system
  browser; the Copilot app panel cannot open new windows), /api/alive (is a local page still up).
- Exits on its own after 12 hours without a request.
"""
import argparse
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402

OPEN_TOKEN = secrets.token_urlsafe(18)   # per process; injected into the page so other sites can't drive /api/open
ADMIN_KEY = secrets.token_urlsafe(18)    # in server.json (readable by you only): sd.py uses it to stop this server
IDLE_EXIT = 12 * 3600
_last = [time.time()]
_kicked = {}
_alive = {}
_last_open = [0.0]
PORT = [0]


# ---------------------------------------------------------------- the engine

def through(sid):
    try:
        return json.loads((core.cache_dir(sid) / "meta.json").read_text(encoding="utf-8")).get("through") or 0
    except Exception:
        return 0


def running(sid):
    lock = core.cache_dir(sid) / "run.lock"
    return lock.exists() and time.time() - lock.stat().st_mtime < 1800


def kick(sid):
    """Catch a switched-on page up in the background (run.py decides whether there is anything to do)."""
    if not core.is_on(sid) or running(sid) or time.time() - _kicked.get(sid, 0) < 30:
        return False
    err = core.out_dir(sid) / "last-error.txt"
    if err.exists() and time.time() - err.stat().st_mtime < 600:   # a run just failed: wait before trying again
        return False
    done = core.done_turns(sid)
    if not done or done[-1]["n"] <= through(sid):
        return False
    _kicked[sid] = time.time()
    core.spawn([sys.executable, HERE / "run.py", sid])
    return True


def status(sid):
    if not core.is_on(sid):   # nothing about a conversation that is not switched on, not even whether it exists
        return {"sid": sid, "on": False, "page": False}
    d = core.session_dir(sid)
    done = core.done_turns(sid) if d else []
    log = core.out_dir(sid) / "run.log"
    try:
        tail = log.read_text(encoding="utf-8").strip().splitlines()[-3:]
    except OSError:
        tail = []
    try:
        costs = json.loads((core.cache_dir(sid) / "costs.json").read_text(encoding="utf-8"))
    except Exception:
        costs = []
    err = core.out_dir(sid) / "last-error.txt"
    return {"sid": sid, "exists": bool(d), "on": core.is_on(sid), "done": done[-1]["n"] if done else 0,
            "through": through(sid), "running": running(sid), "page": core.page_path(sid).is_file(),
            "calls": len(costs), "credits": round(sum(c.get("credits") or 0 for c in costs), 2),
            "stage": (costs[-1].get("stage") if costs else ""), "log": tail,
            "error": err.read_text(encoding="utf-8")[-600:] if err.exists() and not running(sid) and not core.page_path(sid).is_file() else ""}


# ---------------------------------------------------------------- pages

def page_html(sid):
    html = core.page_path(sid).read_text(encoding="utf-8")
    inject = "<script>const OPEN_TOKEN='%s';</script>" % OPEN_TOKEN
    i = html.find("<script")
    return html[:i] + inject + html[i:] if i >= 0 else html + inject


WAIT = {
    "zh": {"title": "脉络页", "off": "这段对话还没开脉络。在这段对话里说“开脉络”，页面就会在这里生成。",
           "gone": "找不到这段对话。", "building": "正在生成这段对话的脉络页…", "first": "第一次生成要读完整段对话，通常 3–25 分钟。",
           "spent": "已花费", "calls": "次模型调用", "failed": "生成失败。在对话里说“重新整理脉络”再试一次；原因：", "waiting": "等这一轮回答结束后开始。"},
    "en": {"title": "Session map", "off": "This conversation is not switched on. Say “open session map” in it and the page will appear here.",
           "gone": "This conversation was not found.", "building": "Building the map of this conversation…",
           "first": "The first build reads the whole conversation; it usually takes 3–25 minutes.",
           "spent": "spent so far", "calls": "model calls", "failed": "The build failed. Say “rebuild the session map” in the conversation to try again. Reason:",
           "waiting": "It starts when the current answer finishes."},
}


def notice_lang(accept):
    """Language of the "not switched on" notice, chosen without reading the conversation: the "language" setting, else
    the browser's first language (Accept-Language)."""
    cfg = str(core.settings().get("language") or "auto").lower()
    if cfg in ("zh", "en"):
        return cfg
    return "zh" if (accept or "").split(",")[0].strip().lower().startswith("zh") else "en"


def wait_html(sid, accept=""):
    st = status(sid)
    d = core.session_dir(sid) if st["on"] else None
    lang = core.lang_for(sid, core.parse_turns(d / "events.jsonl")) if d else notice_lang(accept)
    w = WAIT[lang]
    msg = w["off"] if not st["on"] else w["gone"] if not st["exists"] else w["failed"] if st["error"] else w["building"]
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    detail = ""
    if st["on"] and not st["error"]:
        detail = f'<p>{esc(w["first"])}</p><p class="m" id="m">{st["credits"]} credits {esc(w["spent"])} · {st["calls"]} {esc(w["calls"])}</p>'
        if not st["running"] and not st["calls"]:
            detail += f'<p class="m">{esc(w["waiting"])}</p>'
    elif st["on"]:
        detail = f'<pre>{esc(st["error"][-500:])}</pre>'
    return f"""<!doctype html><html lang="{'zh-CN' if lang == 'zh' else 'en'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(w['title'])}</title>
<style>:root{{color-scheme:light dark;--bg:#f7f6f3;--ink:#1f2328;--soft:#6f737b}}@media (prefers-color-scheme:dark){{:root{{--bg:#17181c;--ink:#e6e6e6;--soft:#9a9da5}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}}
main{{max-width:560px;margin:0 auto;padding:48px 20px}}h1{{font-size:20px;margin:0 0 12px}}p{{margin:8px 0}}.m{{color:var(--soft);font-size:13px}}
pre{{white-space:pre-wrap;font-size:12px;color:var(--soft)}}</style></head><body><main><h1>{esc(msg)}</h1>{detail}</main>
<script>const sid={json.dumps(sid)};setInterval(async()=>{{try{{const r=await fetch('/api/status?s='+encodeURIComponent(sid),{{cache:'no-store'}});
const j=await r.json();if(j.page){{location.reload();return}}const m=document.getElementById('m');if(m)m.textContent=m.textContent.replace(/^[\\d.]+ credits/,j.credits+' credits').replace(/· \\d+/,'· '+j.calls)}}catch(e){{}}}},4000);</script>
</body></html>"""


# ---------------------------------------------------------------- links

def alive(url):
    """Is a local page up right now? 127.0.0.1 / localhost only, 300 ms timeout, cached 30 s."""
    try:
        p = urlsplit(url or "")
        port = p.port or (443 if p.scheme == "https" else 80)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or p.hostname not in ("127.0.0.1", "localhost") or len(url) > 2048:
        return None
    key = f"{p.scheme}://{p.hostname}:{port}"
    hit = _alive.get(key)
    if hit and time.time() - hit[1] < 30:
        return hit[0]
    try:
        with socket.create_connection((p.hostname, port), timeout=0.3):
            ok = True
    except OSError:
        ok = False
    _alive[key] = (ok, time.time())
    return ok


def open_external(url):
    """Open an http(s) URL in the system browser: macOS `open`, Windows the shell's default handler, else xdg-open.
    The Copilot app panel ignores target=_blank and window.open, so the page asks for this. -> (ok, why)"""
    if not url or len(url) > 2048 or any(ord(c) < 32 for c in url):
        return False, "bad url"
    try:
        p = urlsplit(url)
    except ValueError:
        return False, "bad url"
    if p.scheme not in ("http", "https") or not p.hostname:
        return False, "only http(s)"
    if time.time() - _last_open[0] < 0.4:
        return False, "too fast"
    _last_open[0] = time.time()
    u = urlunsplit(p)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", u], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif core.WINDOWS:
            os.startfile(u)   # noqa: S606 (http(s) only, checked above)
        else:
            subprocess.Popen(["xdg-open", u], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:   # noqa: BLE001
        import webbrowser
        if not webbrowser.open(u):
            return False, f"could not open a browser: {e}"
    return True, ""


# ---------------------------------------------------------------- HTTP

class H(BaseHTTPRequestHandler):
    server_version = "session-map"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def j(self, code, obj):
        return self.send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        _last[0] = time.time()
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost"):
            return self.j(403, {"ok": False, "why": "local only"})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        sid = q.get("s") or ""
        if u.path in ("/", "/index.html"):
            if not core.SID_RE.match(sid):
                return self.send(400, "<!doctype html><meta charset=utf-8><p>?s=&lt;conversation id&gt;</p>", "text/html; charset=utf-8")
            kick(sid)                                  # an open page polls "/": catch it up if new turns finished
            if core.is_on(sid) and core.page_path(sid).is_file():
                return self.send(200, page_html(sid), "text/html; charset=utf-8")
            return self.send(200, wait_html(sid, self.headers.get("Accept-Language")), "text/html; charset=utf-8")
        if u.path == "/api/ping":
            return self.j(200, {"app": core.APP, "version": core.VERSION, "home": str(core.HOME_DIR), "pid": os.getpid()})
        if u.path == "/api/status":
            if not core.SID_RE.match(sid):
                return self.j(400, {"error": "bad id"})
            return self.j(200, status(sid))
        if u.path == "/api/session":
            if not core.SID_RE.match(sid):
                return self.j(400, {"error": "bad id"})
            if not core.is_on(sid):
                return self.j(403, {"error": "not switched on"})
            d = core.session_dir(sid)
            if not d:
                return self.j(404, {"error": "conversation not found"})
            turns = [{k: t.get(k) for k in ("n", "ts", "user", "answer", "from", "done")} for t in core.parse_turns(d / "events.jsonl")]
            return self.j(200, {"id": sid, "turns": turns})
        if u.path == "/api/alive":
            ok = alive(q.get("u") or "")
            if ok is None:
                return self.j(400, {"ok": False, "why": "only http(s)://127.0.0.1 or localhost"})
            return self.j(200, {"ok": ok})
        if u.path == "/api/open":
            # same-origin only, with the page's token; dry=1 validates without opening (tests)
            site, origin = self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin")
            if q.get("t") != OPEN_TOKEN or (site and site not in ("same-origin", "none")) or \
                    (origin and urlsplit(origin).hostname not in ("127.0.0.1", "localhost")):
                return self.j(403, {"ok": False, "why": "forbidden"})
            url = q.get("u") or ""
            if q.get("dry") == "1":
                p_ = urlsplit(url) if url else None
                ok_ = bool(p_ and p_.scheme in ("http", "https") and p_.hostname)
                return self.j(200 if ok_ else 400, {"ok": ok_, "dry": True})
            ok_, why = open_external(url)
            return self.j(200 if ok_ else 400, {"ok": ok_, "why": why})
        if u.path == "/api/quit":
            if q.get("k") != ADMIN_KEY:
                return self.j(403, {"ok": False})
            self.j(200, {"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0)), daemon=True).start()
            return
        return self.j(404, {"error": "not found"})


def ping(port, timeout=0.6):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
            return j if j.get("app") == core.APP else None
    except Exception:
        return None


class Server(ThreadingHTTPServer):
    """127.0.0.1 only. On Windows SO_REUSEADDR would let this socket share a port another program is listening on,
    so there the port is taken exclusively and a busy port fails to bind, as it does on macOS and Linux."""
    allow_reuse_address = not core.WINDOWS
    daemon_threads = True

    def server_bind(self):
        if core.WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def bind(first):
    """-> (server, port) on the first free port from `first`; reuse is decided by the caller (sd.py)."""
    last_err = None
    for port in range(first, first + 20):
        try:
            return Server(("127.0.0.1", port), H), port
        except OSError as e:
            last_err = e
            mine = ping(port)
            if mine and mine.get("home") == str(core.HOME_DIR):
                return None, port   # already served for this Copilot home
    raise SystemExit(f"session-map: no free port in {first}-{first + 19} ({last_err}); set \"port\" in {core.DATA / 'config.json'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int)
    a = ap.parse_args()
    srv, port = bind(a.port or int(core.settings()["port"]))
    if srv is None:
        print(f"session-map already running on http://127.0.0.1:{port}/", flush=True)
        return
    PORT[0] = port
    core.DATA.mkdir(parents=True, exist_ok=True)
    info = core.DATA / "server.json"
    info.write_text(json.dumps({"port": port, "pid": os.getpid(), "version": core.VERSION, "home": str(core.HOME_DIR),
                                "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": ADMIN_KEY}, indent=1), encoding="utf-8")
    try:
        os.chmod(info, 0o600)
    except OSError:
        pass

    def idle():
        while True:
            time.sleep(300)
            if time.time() - _last[0] > IDLE_EXIT:
                os._exit(0)
    threading.Thread(target=idle, daemon=True).start()
    print(f"session-map on http://127.0.0.1:{port}/", flush=True)
    core.log(f"server started on port {port} (pid {os.getpid()}, version {core.VERSION})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
