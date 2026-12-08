"""Deliverables and spend of one session, found deterministically (no model).

links.py only sees files written with the create / edit tools and absolute paths in backticks. That misses what
readers asked for most: reports written with apply_patch (GPT models) or by a script, pages the AI opened in the side
panel (file:// canvases), and notes it named with a path relative to the vault or the session folder. One pass over
events.jsonl collects:

  - writes: create / edit / apply_patch file headers / shutdown codeChanges.filesModified / simple bash writes
  - shown: open_canvas file:// pages, publish_chat_update attachments
  - named: every path the AI gave the user in an answer (markdown link targets, backticks, bare absolute paths);
    relative ones are resolved against the session cwd, its symlinked children and the folders this session touched
  - spend: the session's cumulative AI credits (totalNanoAiu / 1e9 in usage checkpoints and shutdown snapshots; the
    counter survives resumes, so the last value is the total)

must = user-facing deliverables: documents / pages / data files the AI named, opened or published; scripts an answer
tells the user to run; folders the AI named that hold files this session wrote. Registries (log / index / manifest /
homepage) and internal artifacts are never "must".
"""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

HOME = str(Path.home())
DOC = {".md", ".html", ".htm", ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".key", ".pages", ".numbers",
       ".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp", ".mp4", ".mov", ".ics", ".txt", ".epub"}
SCRIPT = {".py", ".sh", ".mjs", ".js", ".ts", ".rb", ".zsh", ".command"}
REGISTRY = re.compile(r"^(log|session_log|index|manifest|changelog|history)\.(md|html?)$|homepage", re.I)
# matched against the path with forward slashes (see _fs), so the same rules hold for Windows paths
SKIP = re.compile(r"\.app(/|$)|^/Applications/|^/Library/|^/System/|^/usr/|^/opt/|/\.git/|/node_modules/|/__pycache__/|^/tmp/|^/private/|^/var/folders/|/files/(digest\.|eval\.|figures/|charts/|transcript-images/)"
                  r"|/checkpoints/|/rewind-file-snapshots/|/events\.jsonl$|^[A-Za-z]:/(?:Windows|Program Files[^/]*|ProgramData)/|/AppData/Local/Temp/", re.I)
GENERIC_DIRS = {os.path.normpath(x) for x in (HOME, os.path.join(HOME, "Downloads"), os.path.join(HOME, "Documents"),
                os.path.join(HOME, "Desktop"), os.path.join(HOME, "projects"), "/", "/Users", "/home")}


def _fs(p):
    """A path with forward slashes, for the pattern rules."""
    return str(p).replace("\\", "/")


def _under(child, parent):
    """child is inside folder parent (either separator; case-insensitive on Windows)."""
    c, q = os.path.normcase(os.path.realpath(str(child))), os.path.normcase(os.path.realpath(str(parent)))
    return c != q and c.startswith(q.rstrip("\\/") + os.sep)


def in_state(path):
    """Inside the Copilot conversations folder (session-state of whatever COPILOT_HOME is)."""
    return _under(path, core.STATE)


def _skip(p):
    """System, tool and cache paths, and this plugin's own data folder."""
    data = os.path.normcase(os.path.realpath(str(core.DATA)))
    return bool(SKIP.search(_fs(p))) or _under(p, core.DATA) or os.path.normcase(os.path.realpath(p)) == data


MD_TARGET = re.compile(r"\]\(\s*<?((?:file://|/|~|\.{0,2}/?)[^)\s>]*?(?:\.[A-Za-z0-9]{1,6}|/))>?\s*\)")
TICK = re.compile(r"`([^`\n]{2,240})`")
BARE = re.compile(r"(?<![\w/`(\[])((?:~|/Users/[^/\s]+|/home/[^/\s]+|[A-Za-z]:\\Users\\[^\\\s]+)[/\\][^\s`'\"<>()（）\[\]，。；、]+)")
PATCH_HDR = re.compile(r"^\*\*\* Add File: (.+)$|^\*\*\* Update File: (.+)$|^\*\*\* Move to: (.+)$", re.M)
BASH_WRITE = re.compile(r"(?:>>?\s*|\btee\s+(?:-a\s+)?|\s-o\s+|--out(?:put)?[= ]|\b(?:cp|mv|rsync)\s+(?:-\w+\s+)*(?:\"[^\"]+\"|'[^']+'|\S+)\s+)"
                        r"(?:\"([^\"]+)\"|'([^']+)'|([^\s;|&>\"']+))")
# debug / working artifacts: never a deliverable (contact sheets, eval scores, probes, screenshots, scratch files)
JUNK_NAME = re.compile(r"(?:^|[-_. ])(?:contact\d*|scores?(?:-\d+)?|debug|tmp|temp|scratch|probe|shot\d*|screenshots?\d*|before|after|qa)(?:[-_. ]\d*|$)", re.I)
WORK_EXT = {".json", ".txt", ".log", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".jsonl"}


def is_junk(path, how=()):
    """A file the user won't open a week later: a debug-looking name, or a data / image / text file inside a session
    folder that was never opened in the side panel or published."""
    name = os.path.basename(str(path).rstrip("/"))
    stem, ext = os.path.splitext(name)
    if JUNK_NAME.search(stem):
        return True
    shown = any(h in (how or ()) for h in ("打开", "发布"))
    return in_state(path) and ext.lower() in WORK_EXT and not shown


HANDOVER = re.compile(r"做好|做完|写好|写完|已放|放进|放到|存到|存在|保存|生成|导出|新建|建了|建好|更新了|已更新|打开|文件位置|位置[:：]|路径[:：]|在这里|已登记|产出|交付|输出到|改好"
                      r"|\b(?:saved|wrote|written|created|exported|generated|updated|output|located|lives|open(?:ed)?|here(?:'s| is)|you can find|path:|file:)\b", re.I)


CMD_PATH = re.compile(r"\"([^\"\n]{3,260})\"|'([^'\n]{3,260})'|((?:~|/|\.{1,2}/|[\w\-.%\u4e00-\u9fff{},]+/)[^\s;|&<>\"'`]*)")


def brace_expand(s, limit=24):
    """Bash-style {a,b,c} expansion (several groups allowed, no nesting): "x/{A,B} y.html" -> ["x/A y.html", "x/B y.html"]."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", s)
    if not m:
        return [s]
    out = []
    for alt in m.group(1).split(","):
        out += brace_expand(s[:m.start()] + alt + s[m.end():], limit)
        if len(out) >= limit:
            break
    return out[:limit]


def _strip(p):
    return p.strip().strip("\"'").rstrip("。，；,.;:)）】」")


def scan(ev_path, upto=None, cutoff=None):
    """One pass over events.jsonl -> {cwd, spend, tools: {turn: [(name, args)]}, canvas: [(turn, url, title)], shutdown_files,
    window: (first, last) event time}. upto / cutoff: stop at turn N (cutoff = start time of turn N+1)."""
    n, out = 0, {"cwd": "", "spend": None, "tools": {}, "canvas": [], "shutdown_files": [], "shutdown_turn": {}, "window": ["", ""], "turn_ts": {}}
    with open(ev_path, encoding="utf-8") as f:
        for line in f:
            if cutoff and '"timestamp"' in line:
                m = re.search(r'"timestamp":\s*"([^"]+)"', line)
                if m and m.group(1) >= cutoff:
                    break
            if '"session.usage_record"' in line or '"hook.' in line[:40]:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t, d = e.get("type"), e.get("data") or {}
            ts = e.get("timestamp") or ""
            if ts:
                out["window"][0] = out["window"][0] or ts
                out["window"][1] = ts
            if t == "user.message":
                n += 1
                out["turn_ts"][n] = ts
            elif t in ("session.start", "session.resume"):
                out["cwd"] = ((d.get("context") or {}).get("cwd")) or out["cwd"]
            elif t == "tool.execution_start" and n:
                out["tools"].setdefault(n, []).append((d.get("toolName") or "", d.get("arguments") or {}))
            elif t == "session.canvas.recorded":
                inp = d.get("input") or {}
                if inp.get("url"):
                    out["canvas"].append((n, inp["url"], inp.get("title") or d.get("title") or ""))
            elif t == "session.usage_checkpoint" and d.get("totalNanoAiu") is not None:
                v = d["totalNanoAiu"] / 1e9
                if not out["spend"] or v >= out["spend"]["credits"]:
                    out["spend"] = {"credits": round(v, 2), "ts": e.get("timestamp", ""), "status": "checkpoint"}
            elif t == "session.shutdown":
                a = d.get("accountingSnapshot") or {}
                if a.get("totalNanoAiu") is not None:
                    v = a["totalNanoAiu"] / 1e9
                    if not out["spend"] or v >= out["spend"]["credits"]:
                        out["spend"] = {"credits": round(v, 2), "ts": e.get("timestamp", ""), "status": a.get("aiCreditsStatus") or ""}
                for p in ((d.get("codeChanges") or a.get("codeChanges") or {}).get("filesModified") or []):
                    if p not in out["shutdown_files"]:
                        out["shutdown_files"].append(p)
                        out["shutdown_turn"][p] = n
    return out


def _bases(cwd, touched):
    """Folders a relative path in an answer may be relative to: cwd, the real targets of its symlinked children,
    the folders this session wrote into (and their parents), home."""
    bs = []
    add = lambda p: bs.append(p) if p and p not in bs and os.path.isdir(p) else None
    if cwd:
        add(cwd)
        try:
            for c in os.scandir(cwd):
                if c.is_symlink() and c.is_dir():
                    add(os.path.realpath(c.path))
        except OSError:
            pass
    for p in touched:
        q = os.path.dirname(p)
        for _ in range(4):
            if not q or os.path.normpath(q) in GENERIC_DIRS:
                break
            add(q)
            q = os.path.dirname(q)
    add(HOME)
    return bs


def _resolve(raw, bases):
    """Text of a path as written in an answer -> an existing absolute real path, or None."""
    p = _strip(unquote(raw))
    if p.startswith("file://"):
        p = unquote(urlsplit(p).path)
    p = re.sub(r"[#?].*$", "", p) if not os.path.exists(p) else p
    p = re.sub(r":\d+(?::\d+)?$", "", p)    # path:line
    if not p or len(p) < 3 or p.startswith(("http:", "https:", "mailto:")) or "\n" in p:
        return None
    cands = []
    if p.startswith("~"):
        cands.append(HOME + p[1:])
    elif os.path.isabs(p):
        cands.append(p)
    else:
        if "/" not in p and "\\" not in p and not re.search(r"\.[A-Za-z0-9]{1,6}$", p):
            return None
        cands += [os.path.join(b, p) for b in bases]
    for c in cands:
        c = os.path.normpath(c)
        if os.path.exists(c):
            return os.path.realpath(c)
    return None


def _named_in(text):
    """Raw path strings an answer names."""
    out = []
    for m in MD_TARGET.finditer(text or ""):
        out.append((m.group(1), True))
    for m in TICK.finditer(text or ""):
        s = m.group(1).strip()
        if ("/" in s or re.search(r"\.[A-Za-z0-9]{1,6}$", s)) and not re.search(r"\s(-\w|\|)|^(https?|cmd|python3?|node|bash|cd|ls|cat|open|svc)\b", s):
            out.append((s, False))
    for m in BARE.finditer(text or ""):
        out.append((m.group(1), False))
    return out


def deliverables(pk_dir, turns, files, upto=None, cutoff=None):
    """turns: pack turns (n, from, answer); files: links.py files (path, display, how, turns, is_dir).
    -> (spend, cwd, entries): entries are all candidate files with how-tags, the answer line that named them and must."""
    sc = scan(Path(pk_dir) / "events.jsonl", upto, cutoff)
    ent = {}

    def add(path, turn, how, ctx=""):
        p = os.path.realpath(_strip(path)) if path else None
        if not p or not os.path.exists(p) or _skip(p):
            return
        x = ent.setdefault(p, {"path": p, "display": p.replace(HOME, "~", 1), "turns": [], "how": [], "ctx": "", "is_dir": os.path.isdir(p)})
        if turn and turn not in x["turns"]:
            x["turns"].append(turn)
        if how not in x["how"]:
            x["how"].append(how)
        if ctx and not x["ctx"]:
            x["ctx"] = ctx[:120]

    for f in files:
        for h in f.get("how") or []:
            add(f["path"], (f.get("turns") or [0])[0], h)
    for n, calls in sc["tools"].items():
        for name, args in calls:
            if not isinstance(args, dict) and name != "apply_patch":
                continue
            if name in ("create", "edit") and args.get("path"):
                add(args["path"], n, "新建" if name == "create" else "修改")
            elif name == "apply_patch":
                txt = args if isinstance(args, str) else (args.get("input") or args.get("patch") or json.dumps(args))
                for m in PATCH_HDR.finditer(txt):
                    add((m.group(1) or m.group(2) or m.group(3)).strip(), n, "新建" if m.group(1) or m.group(3) else "修改")
            elif name == "bash" and isinstance(args.get("command"), str):
                cmd = args["command"]
                cd = re.match(r"\s*cd\s+([\"']?)([^\"';&]+)\1\s*(?:&&|;)", cmd)
                base = None
                if cd:
                    b = cd.group(2).strip()
                    base = HOME + b[1:] if b.startswith("~") else b if os.path.isabs(b) else os.path.join(sc["cwd"] or HOME, b)
                for m in CMD_PATH.finditer(cmd):   # any existing file a command names (brace groups expanded)
                    raw = (m.group(1) or m.group(2) or m.group(3) or "").strip()
                    if not raw or "$" in raw or not re.search(r"\.[A-Za-z0-9]{1,6}$|/$", raw.split("\n")[0]):
                        continue
                    for q in brace_expand(raw):
                        q = HOME + q[1:] if q.startswith("~") else q if os.path.isabs(q) else os.path.join(base or sc["cwd"] or HOME, q)
                        if os.path.isfile(q):
                            add(q, n, "命令")
                for m in BASH_WRITE.finditer(cmd):
                    p = (m.group(1) or m.group(2) or m.group(3) or "").strip()
                    if not p or not (re.search(r"\.[A-Za-z0-9]{1,6}$", p) or p.endswith("/")) or p.startswith("/dev/"):
                        continue
                    p = HOME + p[1:] if p.startswith("~") else p if os.path.isabs(p) else os.path.join(base or sc["cwd"] or HOME, p)
                    if p.endswith("/") and m.group(0).lstrip().startswith(("cp", "mv", "rsync")):
                        src = re.findall(r"(?:\"([^\"]+)\"|'([^']+)'|(\S+))", m.group(0))[1:2]
                        p = os.path.join(p, os.path.basename(next((x for x in src[0] if x), ""))) if src else p
                    add(p, n, "写入")
            elif name == "open_canvas":
                u = ((args.get("input") or {}).get("url")) or ""
                if u.startswith("file://"):
                    add(unquote(urlsplit(u).path), n, "打开", (args.get("input") or {}).get("title") or "")
    for n, u, title in sc["canvas"]:
        if u.startswith("file://"):
            add(unquote(urlsplit(u).path), n, "打开", title)
    for p in sc["shutdown_files"]:
        add(p, sc["shutdown_turn"].get(p), "写入")
    WRITE = ("新建", "修改", "写入")
    from datetime import datetime

    def _t(s):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except (ValueError, AttributeError):
            return None
    tts = {k: _t(v) for k, v in sc["turn_ts"].items()}
    last = _t(sc["window"][1] or "")

    def win(k):   # [start of turn k, start of the next turn] (+ slack)
        a = tts.get(k)
        b = next((tts[j] for j in sorted(tts) if j > k and tts[j]), last)
        return (a - 60, (b or a) + 600) if a else None

    def born(p):
        try:
            st = os.stat(p)
            return getattr(st, "st_birthtime", None) or st.st_mtime
        except OSError:
            return None
    # a file a command of turn k named (by path, or by its file name inside a script) and that was created during
    # turn k was made here by that command
    for p, x in ent.items():
        if "命令" in x["how"] and not any(h in x["how"] for h in WRITE):
            b = born(p)
            if b and any((w := win(k)) and w[0] <= b <= w[1] for k in x["turns"]):
                x["how"].append("写入")
                x["by_command"] = True
    handed_dirs0 = {os.path.dirname(p) for p, x in ent.items() if not x["is_dir"] and any(h in x["how"] for h in ("链接", "打开", "发布"))}
    for d in handed_dirs0:
        try:
            files_in = [e for e in os.scandir(d) if e.is_file() and os.path.splitext(e.name)[1].lower() in DOC]
        except OSError:
            continue
        for k, calls in sc["tools"].items():
            w = win(k)
            if not w:
                continue
            text = "\n".join(a.get("command") or "" if isinstance(a, dict) else str(a) for name, a in calls if name == "bash")
            if d not in text and os.path.basename(d) not in text:
                continue
            for e in files_in:
                b = born(e.path)
                stem = os.path.splitext(e.name)[0]
                if b and w[0] <= b <= w[1] and len(stem) >= 4 and stem in text and os.path.realpath(e.path) not in ent:
                    add(e.path, k, "命令")
                    ent[os.path.realpath(e.path)]["how"].append("写入")
                    ent[os.path.realpath(e.path)]["by_command"] = True
    written = [p for p, x in ent.items() if any(h in x["how"] for h in WRITE)]
    bases = _bases(sc["cwd"], written)
    for t in turns:
        for line in (t.get("answer") or "").splitlines():
            for raw, linked in _named_in(line):
                p = _resolve(raw, bases)
                if p:
                    i = line.find(raw)
                    near = line[max(0, i - 14):i] + line[i + len(raw):i + len(raw) + 7] if i >= 0 else ""
                    add(p, t["n"], "链接" if linked or HANDOVER.search(near) else "提到", re.sub(r"\s+", " ", line).strip())
    answers = "\n".join(t.get("answer") or "" for t in turns)
    for p, x in ent.items():
        name, ext = os.path.basename(p), os.path.splitext(p)[1].lower()
        named = any(h in x["how"] for h in ("提到", "链接"))
        handed = any(h in x["how"] for h in ("链接", "打开", "发布"))    # presented to the user as something to open
        made = "新建" in x["how"] or ("写入" in x["how"] and "修改" not in x["how"])
        shown = named or handed
        x["kind"] = "dir" if x["is_dir"] else "doc" if ext in DOC else "script" if ext in SCRIPT else "other"
        if REGISTRY.search(name):
            x["must"], x["why"] = False, "registry"
        elif x["is_dir"]:
            holds = [w for w in written if _under(w, p)]
            x["must"] = shown and bool(holds) and os.path.normpath(p) not in GENERIC_DIRS
            x["why"] = f"folder named in an answer, holds {len(holds)} written files" if x["must"] else "folder"
        elif ext in DOC:
            x["must"] = handed or (named and made)
            x["why"] = ("document handed to the user (link / side panel / published)" if handed else "document made here and named in an answer"
                        if x["must"] else "only edited here (e.g. a hub note) or never named" if named or made else "named only")
        elif ext in SCRIPT:
            run = re.search(rf"(?:python3?|node|bash|sh|zsh|bun|deno|\./)\S*\s*[^\n`]*{re.escape(name)}", answers)
            x["must"] = shown and bool(run)
            x["why"] = "script the user is told to run" if x["must"] else "code"
        else:
            x["must"], x["why"] = False, "other"
    # documents a script wrote in this conversation, next to one it handed over (the other ledgers of a "总集" page)
    handed_dirs = {os.path.dirname(p) for p, x in ent.items() if x.get("must") and not x["is_dir"]}
    for p, x in ent.items():
        if not x.get("must") and x.get("by_command") and x["kind"] == "doc" and os.path.dirname(p) in handed_dirs and not REGISTRY.search(os.path.basename(p)):
            x["must"], x["why"] = True, "made by a command in this conversation, next to a document it handed over"
    # debug artifacts are never deliverables; a folder is one only if this conversation created it (a pre-existing
    # vault folder or config home like ~/.copilot is not something you "got")
    t0 = _t(sc["window"][0] or "")
    for p, x in ent.items():
        if x.get("must") and not x["is_dir"] and is_junk(p, x["how"]):
            x["must"], x["why"] = False, "debug or working artifact"
        if x.get("must") and x["is_dir"]:
            b = born(p)
            if t0 and b and b < t0 - 120:
                x["must"], x["why"] = False, "folder existed before this conversation"
            elif in_state(p):
                x["must"], x["why"] = False, "working folder inside the session folder"
    # nested folders: keep the one that holds the most files written here (ties: the deeper one)
    held = lambda d: sum(1 for w in written if _under(w, d))
    for p, x in ent.items():
        if x["is_dir"] and x["must"]:
            for q, y in ent.items():
                if q != p and y["is_dir"] and y["must"] and (_under(q, p) or _under(p, q)):
                    hp, hq = held(p), held(q)
                    if hp < hq or hp == hq and len(p) < len(q):
                        x["must"], x["why"] = False, f"nested folder; {y['display']} is listed instead"
                        break
    # files inside a must folder are reached through the folder unless they were shown on their own
    dirs = [p for p, x in ent.items() if x["is_dir"] and x["must"]]
    for p, x in ent.items():
        if x["must"] and not x["is_dir"] and x["kind"] == "script" and any(_under(p, d) for d in dirs) and "打开" not in x["how"]:
            x["must"], x["why"] = False, "inside a listed folder"
    import hashlib

    def digest(p):
        try:
            with open(p, "rb") as f:
                return hashlib.sha1(f.read(4 << 20)).hexdigest()
        except OSError:
            return None
    outside = {}
    for p, x in ent.items():   # a session-folder copy with the same content as a file outside it is a working copy
        if not x["is_dir"] and not in_state(p) and x["kind"] == "doc":
            h = digest(p)
            if h:
                outside[h] = p
    for p, x in ent.items():
        if x.get("must") and not x["is_dir"] and in_state(p) and digest(p) in outside:
            x["must"], x["why"] = False, f"working copy of {outside[digest(p)].replace(HOME, '~', 1)}"
    musts = {}
    for p, x in ent.items():
        if x.get("must") and not x["is_dir"]:
            musts.setdefault(os.path.basename(p), []).append(p)
    for name, ps in musts.items():
        outside = [p for p in ps if not in_state(p)]
        if outside:
            for p in ps:
                if p not in outside:
                    ent[p]["must"], ent[p]["why"] = False, "working copy; the copy outside the session folder is listed"
    for x in ent.values():
        x["turns"].sort()
    return sc["spend"], sc["cwd"], sorted(ent.values(), key=lambda x: (x["turns"] or [10 ** 6])[0])


SESSION_RE = re.compile(r"Created session '([^']+)' \(id: ([0-9a-f-]{36})\)")
WD_CN = "日一二三四五六"
WD_EN = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


def _sched(a, lang="zh"):
    """Schedule in words, from save_workflow arguments or its JSON result (camelCase)."""
    g = lambda k: a.get(k) if a.get(k) is not None else a.get(re.sub(r"_(\w)", lambda m: m.group(1).upper(), k))
    iv = str(g("interval") or "")
    hm = f"{int(g('schedule_hour') or 0):02d}:{int(g('schedule_minute') or 0):02d}"
    if g("cron_expression"):
        return f"cron {g('cron_expression')}"
    if lang == "en":
        if g("every_minutes"):
            return f"every {g('every_minutes')} min"
        return {"daily": f"daily {hm}", "weekly": f"{WD_EN[int(g('schedule_day') or 0) % 7]} {hm} weekly", "hourly": "hourly",
                "manual": "manual", "once": f"once ({g('run_at') or ''})"}.get(iv, iv)
    if g("every_minutes"):
        return f"每 {g('every_minutes')} 分钟"
    return {"daily": f"每天 {hm}", "weekly": f"每周{WD_CN[int(g('schedule_day') or 0) % 7]} {hm}", "hourly": "每小时",
            "manual": "手动", "once": f"一次（{g('run_at') or ''}）"}.get(iv, iv)


def background(ev_path, upto=None, cutoff=None, lang="zh"):
    """Sessions and automations this conversation started (from the tool results, so names and ids are exact):
    [{"id": "B1", "kind": "session" | "automation", "name", "ref", "turn", "sched"}]."""
    n, starts, out, seen = 0, {}, [], {}
    with open(ev_path, encoding="utf-8") as f:
        for line in f:
            if cutoff and '"timestamp"' in line:
                m = re.search(r'"timestamp":\s*"([^"]+)"', line)
                if m and m.group(1) >= cutoff:
                    break
            if '"user.message"' not in line and '"tool.execution_' not in line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t, d = e.get("type"), e.get("data") or {}
            if t == "user.message":
                n += 1
                if upto is not None and n > upto:
                    break
            elif t == "tool.execution_start" and d.get("toolName") in ("create_session", "save_workflow", "save_session_automation"):
                starts[d.get("toolCallId")] = (n, d["toolName"], d.get("arguments") or {})
            elif t == "tool.execution_complete" and d.get("toolCallId") in starts:
                tn, name, args = starts.pop(d["toolCallId"])
                r = d.get("result") or {}
                txt = r.get("content") or r.get("detailedContent") or ""
                if not d.get("success", True) and not txt:
                    continue
                if name == "create_session":
                    m = SESSION_RE.search(txt)
                    if m:
                        item = {"kind": "session", "name": m.group(1), "ref": m.group(2), "turn": tn, "sched": ""}
                    else:
                        continue
                else:
                    try:
                        j = json.loads(txt)
                    except (json.JSONDecodeError, TypeError):
                        j = {}
                    ref = j.get("id") or args.get("workflow_id") or ""
                    nm = j.get("name") or args.get("name") or ""
                    if not (ref or nm):
                        continue
                    en = j.get("enabled", args.get("enabled", True))
                    item = {"kind": "automation", "name": nm, "ref": ref, "turn": tn, "sched": _sched({**args, **j}, lang), "enabled": en is not False}
                k = item["ref"] or item["name"]
                if k in seen:   # a later save of the same automation updates it; the first turn stays
                    out[seen[k]].update({x: v for x, v in item.items() if x != "turn" and (v or x == "enabled")})
                else:
                    seen[k] = len(out)
                    out.append(item)
    for i, x in enumerate(out):
        x["id"] = f"B{i + 1}"
    return out


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import pack as PK
    pk = PK.build(sys.argv[1])
    print("spend", pk["spend"], "cwd", pk["cwd"])
    for f in pk["files"]:
        print(f["id"], "MUST" if f.get("must") else "    ", f["display"][:100], f["how"], f["turns"][:4], f.get("why", ""))
