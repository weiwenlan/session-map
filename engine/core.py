"""Shared ground for the session-map plugin: where things live, the user's settings and the conversation reader.

Every path comes from here, so the engine, the local server, the hook and the command-line helper agree:

    COPILOT_HOME (default ~/.copilot)    the Copilot CLI home; conversations are in session-state/<id>/
    <COPILOT_HOME>/session-map/          this plugin's own data:
        config.json                      your settings (see DEFAULTS); optional
        server.json                      the running page server (port, pid, version)
        sessions/<id>/                   one folder per conversation: page.html, digest.json, cache/, run.log
        child-home/                      the separate Copilot home the model calls run in

The only file written into a conversation's own folder is the on/off switch: session-state/<id>/files/digest.on.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ENGINE = Path(__file__).resolve().parent
ROOT = ENGINE.parent
APP = "session-map"


def _version():
    try:
        return json.loads((ROOT / "plugin.json").read_text(encoding="utf-8")).get("version") or "0"
    except Exception:
        return "0"


VERSION = _version()
HOME_DIR = Path(os.environ.get("COPILOT_HOME") or (Path.home() / ".copilot")).expanduser()
STATE = HOME_DIR / "session-state"
DATA = Path(os.environ.get("SESSION_MAP_DATA") or (HOME_DIR / APP)).expanduser()
SID_RE = re.compile(r"^[0-9a-fA-F][0-9a-fA-F-]{7,63}$")
CHILD_ENV = "SESSION_MAP_CHILD"   # set on the model runs this plugin starts; its hook does nothing inside them
WINDOWS = os.name == "nt"

DEFAULTS = {
    "port": 47862,               # first port to try; the next free one is used if it is taken
    "models": {"quality": "claude-opus-5.5", "economy": "claude-sonnet-5.5"},
    "first_tier": "quality",     # first build of a conversation: quality or economy
    "update_tier": "economy",    # every later update
    "every": 3,                  # update after this many new turns, or at once when one of them is yours
    "language": "auto",          # auto | zh | en
    "timezone": "",              # IANA name such as "Asia/Shanghai"; empty = this computer's local time
    "child_home": "auto",        # auto | isolated | shared: which Copilot home the model calls run in
    "open_browser": True,        # command line: open the page in the system browser when you switch it on
}


def settings():
    """DEFAULTS overlaid with <data>/config.json (models are merged key by key)."""
    s = json.loads(json.dumps(DEFAULTS))
    try:
        u = json.loads((DATA / "config.json").read_text(encoding="utf-8"))
    except Exception:
        u = {}
    for k, v in (u if isinstance(u, dict) else {}).items():
        if k == "models" and isinstance(v, dict):
            s["models"].update({t: m for t, m in v.items() if isinstance(m, str)})
        elif k in s:
            s[k] = v
    if s["first_tier"] not in ("quality", "economy"):
        s["first_tier"] = "quality"
    if s["update_tier"] not in ("quality", "economy"):
        s["update_tier"] = "economy"
    try:
        s["every"] = max(1, int(s["every"]))
    except (TypeError, ValueError):
        s["every"] = 3
    return s


# ---------------------------------------------------------------- conversations

def session_dir(sid):
    if not sid or not SID_RE.match(sid):
        return None
    d = STATE / sid
    return d if (d / "events.jsonl").is_file() else None


def marker(sid):
    return STATE / sid / "files" / "digest.on"


def is_on(sid):
    return bool(sid) and SID_RE.match(sid) is not None and marker(sid).is_file()


def on_options(sid):
    """Options written into the switch file, e.g. "lang=en tier=economy": {"lang": "en", "tier": "economy"}."""
    try:
        words = marker(sid).read_text(encoding="utf-8").split()
    except OSError:
        return {}
    out = {}
    for w in words:
        k, _, v = w.partition("=")
        if v:
            out[k.strip().lower()] = v.strip().lower()
        elif w.lower() in ("quality", "economy"):
            out["tier"] = w.lower()
        elif w.lower() in ("zh", "en"):
            out["lang"] = w.lower()
    return out


def out_dir(sid):
    return DATA / "sessions" / sid


def cache_dir(sid):
    return out_dir(sid) / "cache"


def data_path(sid):
    return out_dir(sid) / "digest.json"


def page_path(sid):
    return out_dir(sid) / "page.html"


_turns_cache = {}


def parse_turns(path):
    """Turns of one conversation: {n, ts, user, answer, tools, done, from}. A turn starts at a user message; from says
    who sent it: the person ("user"), another session reporting back ("agent") or a subagent prompt ("subagent").
    Numbering counts all of them, so stored turn numbers stay valid."""
    path = Path(path)
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime)
    hit = _turns_cache.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    turns, cur = [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t, d = e.get("type"), e.get("data") or {}
            if t == "user.message":
                if cur is not None and not cur["done"]:
                    cur["done"] = True
                    cur["interrupted"] = True
                frm = "subagent" if e.get("agentId") else "agent" if str(d.get("source") or "").startswith("agent-") else "user"
                cur = {"n": len(turns) + 1, "ts": e.get("timestamp"), "user": d.get("content", ""),
                       "answer": "", "tools": 0, "done": False, "from": frm}
                turns.append(cur)
            elif cur is None:
                continue
            elif t == "assistant.message" and (d.get("content") or "").strip():
                cur["answer"] = d["content"]
            elif t == "tool.execution_start":
                cur["tools"] += 1
            elif t == "assistant.turn_end":
                cur["done"] = True
            elif t == "assistant.turn_start":
                cur["done"] = False
    _turns_cache[str(path)] = (key, turns)
    return turns


def done_turns(sid):
    d = session_dir(sid)
    return [t for t in parse_turns(d / "events.jsonl") if t["done"]] if d else []


# ---------------------------------------------------------------- time and language

_tz = []


def _zone():
    """The configured IANA zone, or None for this computer's local time (also when zoneinfo has no data, e.g. a
    Windows Python without the tzdata package)."""
    if not _tz:
        name = settings().get("timezone") or ""
        z = None
        if name:
            try:
                from zoneinfo import ZoneInfo
                z = ZoneInfo(name)
            except Exception:
                z = None
        _tz.append(z)
    return _tz[0]


def local_time(ts):
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    z = _zone()
    try:
        return dt.astimezone(z) if z else dt.astimezone()
    except (OverflowError, OSError, ValueError):
        return dt


CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
KANA_HANGUL = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
NOISE = re.compile(r"```.*?```|`[^`\n]*`|https?://\S+|(?:~|[A-Za-z]:\\|/)[\w./\\-]+", re.S)


def detect_lang(texts):
    """"zh" or "en" from what the person wrote: Chinese when its Chinese characters are at least as many as its Latin
    words (code, links and paths are left out first); any other language falls back to English."""
    s = NOISE.sub(" ", "\n".join(t for t in texts if t))
    han, other, words = len(CJK.findall(s)), len(KANA_HANGUL.findall(s)), len(LATIN_WORD.findall(s))
    if other > han / 4 and other > 5:
        return "en"
    return "zh" if han and han >= words else "en"


def lang_for(sid, turns, keep=None):
    """The page language: the switch file (lang=zh|en), then config "language", then `keep` (the language an earlier
    build of this page used, so a page never flips mid-conversation), then detection on your own messages."""
    opt = on_options(sid).get("lang")
    if opt in ("zh", "en"):
        return opt
    cfg = str(settings().get("language") or "auto").lower()
    if cfg in ("zh", "en"):
        return cfg
    if keep in ("zh", "en"):
        return keep
    return detect_lang([t.get("user") or "" for t in turns if t.get("from", "user") == "user"])


# ---------------------------------------------------------------- processes and the page server

def spawn(args, log_to=None, env=None):
    """Start a process that outlives us (hooks must return at once), with no console window on Windows."""
    kw = {"stdin": subprocess.DEVNULL, "cwd": str(ENGINE), "env": env}
    if log_to:
        Path(log_to).parent.mkdir(parents=True, exist_ok=True)
    out = open(log_to, "a", encoding="utf-8") if log_to else subprocess.DEVNULL
    kw["stdout"] = kw["stderr"] = out
    try:
        if not WINDOWS:
            kw["start_new_session"] = True
            return subprocess.Popen([str(a) for a in args], **kw)
        # DETACHED_PROCESS | NEW_PROCESS_GROUP (no console window), and out of the parent's job object when the job
        # allows it (CREATE_BREAKAWAY_FROM_JOB), so closing Copilot does not end the background run
        base = 0x00000008 | 0x00000200
        try:
            return subprocess.Popen([str(a) for a in args], creationflags=base | 0x01000000, **kw)
        except OSError:
            return subprocess.Popen([str(a) for a in args], creationflags=base, **kw)
    finally:
        if log_to:
            out.close()


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if WINDOWS:
        try:
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=5,
                               creationflags=0x08000000)
            return str(pid) in (r.stdout or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def server_info():
    try:
        return json.loads((DATA / "server.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def page_url(sid, port=None):
    port = port or server_info().get("port") or settings()["port"]
    return f"http://127.0.0.1:{port}/?s={sid}"


def log(msg, sid=None):
    """One line in <data>/plugin.log (and the conversation's run.log when sid is given)."""
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{msg}\n"
    for p in ([DATA / "plugin.log"] + ([out_dir(sid) / "run.log"] if sid else [])):
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass
