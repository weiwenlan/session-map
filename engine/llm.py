"""Model calls for the page engine: one non-interactive Copilot CLI run per call.

- The prompt goes in on stdin (`copilot` reads a piped prompt like -p), so its size and its quotes, newlines and
  % ^ & characters never meet a command line; on Windows the command line is limited to 32,767 characters.
- The run uses no tools, no custom instructions and no built-in MCP servers, and it gets SESSION_MAP_CHILD=1: this
  plugin's hook does nothing inside it, so a model call can never start another page update.
- Where it runs ("child_home" setting):
    isolated  <data>/child-home, a separate Copilot home with no plugins, hooks or MCP servers. It is signed in as
              you: the token in COPILOT_GITHUB_TOKEN / GH_TOKEN / GITHUB_TOKEN when one is set, otherwise the login
              Copilot already stored for you (only your login name is copied into its config, never a token).
    shared    your own Copilot home, with plugin discovery turned off for the call.
    auto      isolated first; if that home fails before it ever worked (typically: it cannot sign in) and your own
              home works, shared from then on (remembered in <data>/state.json).
  Each call's own session folder is deleted when it finishes, so these runs do not pile up in your session list.
- Models come from the "models" setting by tier; a model your plan does not offer is replaced by Copilot's default
  model for the rest of the run, and that is remembered for an hour.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

CHILD_HOME = core.DATA / "child-home"
STATE_FILE = core.DATA / "state.json"
MODEL = core.settings()["models"]["quality"]   # default model of a call; writer.py sets it from the tier
LANG = "zh"                                    # page language; writer.py sets it, call_json adds the directive
UNAVAILABLE = re.compile(r'Model\s+"?([^"\s]+)"?\s+is not available|model .{0,40}(?:not available|not supported|not enabled)', re.I)
AUTH = re.compile(r"not (?:logged|signed) in|please (?:log|sign) ?in|/login\b|authenticat\w* (?:failed|required|error)|"
                  r"no (?:github )?(?:auth|credentials|token)|unauthori[sz]ed|\b401\b", re.I)


def _state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(**kw):
    s = _state()
    s.update(kw)
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(s, indent=1), encoding="utf-8")
    except OSError:
        pass


def copilot_exe():
    """The Copilot CLI: SESSION_MAP_COPILOT, else `copilot` on PATH (copilot.exe / copilot.cmd on Windows)."""
    exe = os.environ.get("SESSION_MAP_COPILOT") or shutil.which("copilot")
    if not exe and core.WINDOWS:
        for c in (os.path.expandvars(r"%APPDATA%\npm\copilot.cmd"), os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\copilot.exe")):
            if os.path.isfile(c):
                exe = c
                break
    if not exe:
        raise RuntimeError("Copilot CLI not found: install it (https://gh.io/copilot-cli) or set SESSION_MAP_COPILOT")
    return exe


def _read_jsonc(p):
    try:
        t = Path(p).read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        return json.loads("\n".join(l for l in t.splitlines() if not l.lstrip().startswith("//")))
    except json.JSONDecodeError:
        return {}


def _seed_child_home():
    """Create the isolated home once and copy your login name (host + login, no secret) from your own config, so
    Copilot finds the credentials it already stored for you."""
    CHILD_HOME.mkdir(parents=True, exist_ok=True)
    cfg = CHILD_HOME / "config.json"
    mine = _read_jsonc(core.HOME_DIR / "config.json")
    if "loggedInUsers" not in mine:   # a custom COPILOT_HOME that never signed in: the default home's login
        mine = _read_jsonc(Path.home() / ".copilot" / "config.json")
    have = _read_jsonc(cfg) if cfg.exists() else {}
    want = {k: mine[k] for k in ("loggedInUsers", "lastLoggedInUser") if k in mine}
    if want and any(have.get(k) != v for k, v in want.items()):
        have.update(want)
        cfg.write_text(json.dumps(have, indent=2), encoding="utf-8")


def _home_mode():
    mode = str(core.settings().get("child_home") or "auto").lower()
    if mode in ("isolated", "shared"):
        return mode
    return _state().get("child_home") or "isolated"


def _env(mode):
    env = dict(os.environ)
    env[core.CHILD_ENV] = "1"
    env["COPILOT_AUTO_UPDATE"] = "false"
    env.pop("COPILOT_PLUGIN_ROOT", None)
    env.pop("COPILOT_PLUGIN_DATA", None)
    if mode == "isolated":
        _seed_child_home()
        env["COPILOT_HOME"] = str(CHILD_HOME)
    else:
        env["COPILOT_HOME"] = str(core.HOME_DIR)
        env["COPILOT_PLUGIN_DIR_ONLY"] = "true"   # no plugins in the call (this one included)
    return env


def _model_arg(model):
    m = model or MODEL
    bad = _state().get("unavailable") or {}
    if not m or m == "default" or time.time() - (bad.get(m) or 0) < 3600:
        return None
    return m


def run(prompt, model=None, timeout=1500, tag=""):
    """-> (stdout, credits|None, secs, model used)."""
    mode = _home_mode()
    m = _model_arg(model)
    t0 = time.time()
    switched = False
    for _ in range(3):
        sid = str(uuid.uuid4())
        home = CHILD_HOME if mode == "isolated" else core.HOME_DIR
        args = [copilot_exe(), "--available-tools", "--no-custom-instructions", "--no-ask-user", "--no-auto-update",
                "--no-color", "--disable-builtin-mcps", "--session-id", sid] + (["--model", m] if m else [])
        try:
            r = subprocess.run(args, input=prompt, cwd=tempfile.gettempdir(), env=_env(mode), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout,
                               creationflags=0x08000000 if core.WINDOWS else 0)
        finally:
            shutil.rmtree(home / "session-state" / sid, ignore_errors=True)
        out, err = r.stdout or "", r.stderr or ""
        if r.returncode == 0:
            if mode == "isolated" and not _state().get("isolated_ok"):
                _save_state(isolated_ok=True)
            if switched:
                _save_state(child_home="shared")
                core.log("the separate Copilot home could not run a model call; model calls now run in your own Copilot home")
            line = next((l.strip() for l in (out + "\n" + err).splitlines() if "AI Credits" in l), "")
            c = re.search(r"AI Credits\s*([\d.]+)", line)
            return out, (float(c.group(1)) if c else None), round(time.time() - t0, 1), m or "default"
        tail = (err or out)[-600:]
        if m and UNAVAILABLE.search(err + out):
            bad = _state().get("unavailable") or {}
            bad[m] = time.time()
            _save_state(unavailable=bad)
            core.log(f"model {m} is not available on this plan; using Copilot's default model")
            m = None
            continue
        # the separate home failed for something other than the model: if it never worked here (or the error reads
        # like a sign-in problem), try once in your own Copilot home; that becomes the default only if it works
        if mode == "isolated" and str(core.settings().get("child_home") or "auto") == "auto" and \
                (AUTH.search(err + out) or not _state().get("isolated_ok")):
            core.log(f"model call in the separate Copilot home failed (rc={r.returncode}): {tail[-200:]!r}; retrying in your own home")
            mode, switched = "shared", True
            continue
        raise RuntimeError(f"model run failed rc={r.returncode} ({tag}): {tail}")
    raise RuntimeError(f"model run failed after retries ({tag})")


EN_HEAD = """[OUTPUT LANGUAGE: ENGLISH]
The conversation is in English, so every reader-facing page field must be natural, concise English. The instructions and
examples below are in Chinese; follow their meaning, but write all prose a reader can see in English: titles, ledes,
results, points, reasons, decisions, to-dos, labels, names of topics, lines, steps, notes, fallback text, and figure
titles. Keep verbatim quotes ("quote" fields and anything the instructions say to copy word for word) exactly as they
appear in the conversation. Keep JSON keys and the fixed category values the schema lists (for example 拍板 / 答复 /
确认 / 去办, 没聊 / 走了 / 放弃, 接着聊 / 换话题) exactly as written: they are machine codes, not reader text.
Do not put Chinese characters or Chinese sentence punctuation in prose fields. Length limits in 字 count display width:
one Chinese character = 1, one Latin letter, digit or space = 0.55, so "≤20 字" means about 36 English characters.

"""
EN_TAIL = "\n\n[Final check: reader-visible prose is English with no CJK text or Chinese punctuation; preserve verbatim quotes, paths, URLs, code, JSON keys, and fixed enum codes exactly.]"


def directive(prompt):
    return EN_HEAD + prompt + EN_TAIL if LANG == "en" else prompt


def escape_inner_quotes(s):
    """Escape a '"' inside a string value unless the next non-space character can follow a closing quote.
    Models writing Chinese prose often quote a phrase with ASCII quotes ("把"开脉络"打开"), which ends the string early."""
    out, in_str, esc, n = [], False, False, len(s)
    for k, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                m = k + 1
                while m < n and s[m] in " \t\r\n":
                    m += 1
                if m < n and s[m] not in ",:}]":
                    out.append('\\"')
                    continue
                in_str = False
        elif ch == '"':
            in_str = True
        out.append(ch)
    return "".join(out)


def _loads(s):
    try:
        return json.loads(s, strict=False)   # strict=False: a raw newline or tab inside a string is not an error
    except json.JSONDecodeError as e:
        if not e.msg.startswith("Extra data"):
            raise
        # a complete object followed by more text with a '}' (a second object, a note): keep the first object
        return json.JSONDecoder(strict=False).raw_decode(s)[0]


def parse_json(out):
    """First '{' .. last '}' of the reply, tolerant of a code fence, a trailing usage block and unescaped quotes."""
    s = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", out.strip(), flags=re.M)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j < i:
        raise ValueError("no JSON object in model output")
    s = s[i:j + 1]
    try:
        return _loads(s)
    except json.JSONDecodeError as e:
        try:
            return _loads(escape_inner_quotes(s))
        except json.JSONDecodeError:
            pass
        near = s[max(0, e.pos - 60):e.pos + 20].replace("\n", " ")
        raise ValueError(f"{e.msg} (line {e.lineno} col {e.colno}), near: …{near}…") from None


FAILED_KEEP = 20


def _keep_failed(tag, attempt, out):
    """Keep a reply that could not be parsed, so a failed build can be diagnosed later; only the newest few stay."""
    try:
        d = core.DATA / "failed"
        d.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.-]+", "_", tag or "call")
        (d / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}-{safe}-{attempt}.txt").write_text(out, encoding="utf-8")
        for old in sorted(d.glob("*.txt"))[:-FAILED_KEEP]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def call_json(prompt, model=None, tag="", retries=1, costs=None, timeout=1500):
    """One model call that must return a JSON object; one retry with the parse error appended."""
    last = None
    prompt = directive(prompt)
    for attempt in range(retries + 1):
        p = prompt if attempt == 0 else prompt + f"\n\n（上一次输出不是合法 JSON：{last}。只输出一个合法 JSON 对象。）"
        out, cr, secs, used = run(p, model, timeout=timeout, tag=tag)
        if costs is not None:
            costs.append({"stage": tag, "credits": cr, "secs": secs, "prompt_chars": len(p), "out_chars": len(out),
                          "attempt": attempt + 1, "model": used})
        try:
            return parse_json(out)
        except Exception as e:   # noqa: BLE001
            last = str(e)[:240]
            _keep_failed(tag, attempt + 1, out)
    raise ValueError(f"{tag}: no valid JSON after {retries + 1} attempts: {last}")
