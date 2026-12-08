#!/usr/bin/env python3
"""Materials layer (v5.1): every link, table and produced file in a session, extracted deterministically.

The digest compresses (a model decides what to keep); this layer keeps everything, so a URL or table the
assistant produced can always be found and clicked again. No model calls. Cached by events.jsonl size+mtime.
"""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

HOME = str(Path.home())
LOCAL_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0", "[::1]"}
# a URL inside markdown link syntax: [text](url) – allows one level of balanced parens in the url
MD_LINK = re.compile(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\((https?://(?:[^\s()<>]|\([^\s()<>]*\))+)\)")
BARE = re.compile(r"https?://[^\s<>\"'`\]\[）】」』《》，。；、！？\u3000]+")
TRAIL = ".,;:!?*_~'\"”’"
PATH_IN_TICKS = re.compile(r"`((?:~|/Users/[^/`\s]+|/home/[^/`\s]+|[A-Za-z]:\\Users\\[^\\`\s]+)[/\\][^`\n]+?)`")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_cache = {}


def clean_url(u):
    """Trim trailing punctuation and unbalanced closing brackets that belong to the sentence, not the URL."""
    while u:
        if u[-1] in TRAIL:
            u = u[:-1]
        elif u[-1] == ")" and u.count("(") < u.count(")"):
            u = u[:-1]
        else:
            break
    return u


def norm(u):
    """Dedupe key: lower-case scheme/host, no fragment, no trailing slash, default ports dropped."""
    try:
        p = urlsplit(u)
    except ValueError:
        return u
    host = (p.hostname or "").lower()
    port = f":{p.port}" if p.port and not ((p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)) else ""
    path = p.path.rstrip("/") or ""
    return urlunsplit((p.scheme.lower(), host + port, path, p.query, ""))


def strip_md(s):
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>~])", r"\1", s)   # markdown escapes like \[ \*
    s = MD_LINK.sub(lambda m: m.group(1), s)
    s = BARE.sub("", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"\*\*|__|~~|^#+\s*|^\s*(?:[-*+]|\d+[.)])\s+|^\s*>\s*", "", s.strip())
    s = re.sub(r"\[\s*\]|\(\s*\)|<\s*>|\\(?=\s|$)", "", s)
    return re.sub(r"\s+", " ", s).strip(" ：:·-—|")


def cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def clip(s, n=80):
    return s if len(s) <= n else s[:n - 1] + "…"


def short_title(u):
    p = urlsplit(u)
    path = p.path.rstrip("/")
    t = (p.hostname or "") + (path if len(path) <= 40 else path[:39] + "…")
    return t or u


def turns_of(events_path):
    """[{n, user, answer (all assistant messages joined), tools:[(name, args)]}] using the page's turn rules."""
    turns, cur = [], None
    with open(events_path, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t, d = e.get("type"), e.get("data") or {}
            if t == "user.message":
                cur = {"n": len(turns) + 1, "user": d.get("content", "") or "", "answers": [], "research": [], "tools": []}
                turns.append(cur)
            elif cur is None:
                continue
            elif t == "assistant.message" and (d.get("content") or "").strip():
                # subagent reports (agentId set) are research the user didn't see verbatim; keep them apart
                (cur["research"] if e.get("agentId") else cur["answers"]).append(d["content"])
            elif t == "tool.execution_start":
                cur["tools"].append((d.get("toolName") or d.get("name") or "", d.get("arguments") or {}))
    for t in turns:
        t["answer"] = "\n\n".join(t.pop("answers"))
        t["research"] = "\n\n".join(t["research"])
    return turns


def _links_in(text):
    """Yield (url, title, context) for every link occurrence in a markdown text."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        is_row = line.lstrip().startswith("|") and line.count("|") >= 2
        seen_here = set()
        for m in MD_LINK.finditer(line):
            u = clean_url(m.group(2))
            seen_here.add(u)
            yield u, strip_md(m.group(1)), _context(line, is_row, u)
        for m in BARE.finditer(line):
            u = clean_url(m.group(0))
            if u in seen_here or any(u in s for s in seen_here):
                continue
            # skip the url part of a markdown link already yielded
            if line[max(0, m.start() - 2):m.start()] == "](":
                continue
            yield u, "", _context(line, is_row, u)


def _context(line, is_row, u):
    if is_row:
        cs = cells(line)
        others = [strip_md(c) for c in cs if u not in c]
        return clip(" · ".join(c for c in others if c))
    return clip(strip_md(line))


def _tables_in(text):
    lines = text.splitlines()
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and TABLE_SEP.match(lines[i + 1]):
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            title = ""
            for k in range(i - 1, max(-1, i - 4), -1):
                if lines[k].strip():
                    title = clip(strip_md(lines[k]), 40)
                    break
            yield {"md": "\n".join(lines[i:j]), "cols": [strip_md(c) for c in cells(lines[i])], "rows": j - i - 2, "title": title}
            i = j
        else:
            i += 1


def _expand(p):
    p = p.strip().rstrip("。，；,.;:)")
    return HOME + p[1:] if p.startswith("~") else p


def extract(session_dir):
    """{links, tables, files, counts} for one session dir (cached by events size + mtime)."""
    d = Path(session_dir)
    ev = d / "events.jsonl"
    st = ev.stat()
    key = (str(ev), st.st_size, st.st_mtime)
    if _cache.get(str(d), {}).get("key") == key:
        return _cache[str(d)]["data"]
    turns = turns_of(ev)
    links, order = {}, []
    tables, tkeys = [], set()
    files, forder = {}, []
    files_dir = (d / "files").resolve()

    def add_file(path, turn, how, note=""):
        p = os.path.normpath(_expand(path))
        if not os.path.isabs(p) or not os.path.exists(p):
            return
        f = files.get(p)
        if not f:
            f = files[p] = {"path": p, "display": p.replace(HOME, "~", 1), "turns": [], "how": [], "note": note,
                            "is_dir": os.path.isdir(p)}
            forder.append(p)
        if turn not in f["turns"]:
            f["turns"].append(turn)
        if how not in f["how"]:
            f["how"].append(how)
        if note and not f["note"]:
            f["note"] = note
        try:   # images inside this session's files/ can be shown through /api/file
            rel = Path(p).resolve().relative_to(files_dir)
            if rel.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                f["thumb"] = str(rel)
        except ValueError:
            pass

    for t in turns:
        n = t["n"]
        for who, text in (("user", t["user"]), ("assistant", t["answer"]), ("research", t["research"])):
            for u, title, ctx in _links_in(text):
                if not u.startswith(("http://", "https://")):
                    continue
                k = norm(u)
                L = links.get(k)
                if not L:
                    host = (urlsplit(u).hostname or "").lower()
                    L = links[k] = {"url": u, "key": k, "title": title or short_title(u), "context": ctx, "host": host,
                                    "turns": [], "from": [], "local": host in LOCAL_HOSTS}
                    order.append(k)
                if who != "research" and L["from"] == ["research"]:
                    L["context"] = ctx or L["context"]     # prefer how the main answer described it
                if title and L["title"] == short_title(L["url"]):
                    L["title"] = title
                if ctx and not L["context"]:
                    L["context"] = ctx
                if n not in L["turns"]:
                    L["turns"].append(n)
                if who not in L["from"]:
                    L["from"].append(who)
            if who == "assistant":
                for tb in _tables_in(text):
                    h = hash(tb["md"])
                    if h not in tkeys:
                        tkeys.add(h)
                        tb.update(turn=n, id=f"tb{len(tables) + 1}")
                        tables.append(tb)
                for m in PATH_IN_TICKS.finditer(text):
                    line = next((l for l in text.splitlines() if m.group(0) in l), "")
                    add_file(m.group(1), n, "提到", clip(strip_md(line.replace(m.group(0), "")), 60))
        for name, args in t["tools"]:
            if name in ("create", "edit") and isinstance(args, dict) and args.get("path"):
                add_file(args["path"], n, "新建" if name == "create" else "修改")
            elif name == "publish_chat_update" and isinstance(args, dict):
                for a in args.get("attachments") or []:
                    fobj = (a or {}).get("file") or (a or {}).get("before") or {}
                    if fobj.get("location") == "session" and fobj.get("path"):
                        add_file(str(d / "files" / fobj["path"]), n, "发布", fobj.get("title") or "")
                    if (a or {}).get("kind") == "link" and a.get("url"):
                        u = a["url"]
                        k = norm(u)
                        if k not in links:
                            links[k] = {"url": u, "key": k, "title": a.get("title") or short_title(u), "context": clip(a.get("description") or ""),
                                        "host": (urlsplit(u).hostname or "").lower(), "turns": [n], "from": ["assistant"],
                                        "local": (urlsplit(u).hostname or "").lower() in LOCAL_HOSTS}
                            order.append(k)
    data = {"links": [links[k] for k in order], "tables": tables, "files": [files[p] for p in forder]}
    for L in data["links"]:   # one source label per link: user > assistant > research
        L["source"] = "user" if "user" in L["from"] else "assistant" if "assistant" in L["from"] else "research"
    data["counts"] = {"links": len(data["links"]), "local": sum(1 for l in data["links"] if l["local"]),
                      "user": sum(1 for l in data["links"] if l["source"] == "user"),
                      "assistant": sum(1 for l in data["links"] if l["source"] == "assistant"),
                      "research": sum(1 for l in data["links"] if l["source"] == "research"),
                      "tables": len(tables), "files": len(data["files"])}
    _cache[str(d)] = {"key": key, "data": data}
    return data


def owner(turn, topics):
    """Topic id for a turn: the most specific topic whose range contains it, else the nearest earlier one."""
    best = None
    for t in topics:
        a, b = (t.get("turns") or [0, 0])[0], (t.get("turns") or [0, 0])[-1]
        if a <= turn <= b and (best is None or a >= best[0]):
            best = (a, t["id"])
    if best:
        return best[1]
    earlier = [(t["turns"][0], t["id"]) for t in topics if t.get("turns") and t["turns"][0] <= turn]
    if earlier:
        return max(earlier)[1]
    return topics[0]["id"] if topics else None


def attach(data, topics):
    """Give every item a `topic` (by its first turn), using the page's ownership rule."""
    for L in data["links"]:
        L["topic"] = owner(L["turns"][0], topics)
    for tb in data["tables"]:
        tb["topic"] = owner(tb["turn"], topics)
    for f in data["files"]:
        f["topic"] = owner(f["turns"][0], topics)
    return data


def safe_file(session_dir, rel):
    """Resolve rel inside <session>/files only (no traversal, no symlink escape, images only)."""
    if not rel or "\x00" in rel or rel.startswith(("/", "~")):
        return None
    base = (Path(session_dir) / "files").resolve()
    try:
        p = (base / rel).resolve()
        p.relative_to(base)
    except (ValueError, OSError):
        return None
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp") or not p.is_file():
        return None
    if p.stat().st_size > 15 * 1024 * 1024:
        return None
    return p
