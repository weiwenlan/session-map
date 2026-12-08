#!/usr/bin/env python3
"""session-digest v3: structured state + ops protocol.

events.jsonl -> (model) ops -> validate -> digest.ops.jsonl -> digest.state.json -> digest.json

Pure functions only (no model calls, no locking); summarize.py and server.py drive them.
"""
import copy
import difflib
import json
import re
import unicodedata

PROTOCOL = "session-digest.ops/v1"
SCHEMA = 6
PREFIX = {"topic": "t", "decision": "d", "todo": "o", "point": "p", "block": "b", "visual": "v"}
TYPE_OF = {v: k for k, v in PREFIX.items()}
ITEM_TYPES = ("decision", "todo", "point")
KINDS = {"explore", "coding", "research", "planning", "mixed"}
STATUSES = {"done", "active", "parked"}
CHANGES = {"新增", "修改", "删除"}
CLOSE_REASONS = {"done", "dropped", "wrong", "obsolete", "merged"}
MAX_BLOCKS = 4
# v5: per-topic figure plan ("图合同"). The drawing itself lives in files/figures/, keyed by plan hash.
VISUAL_TYPES = ("流程图", "对比图", "因果链路图", "方案对照", "参数面板", "时间线", "层级结构", "数据图", "交互示例", "引言卡")
VISUAL_FIELDS = ("vtype", "title", "relation", "evidence", "hedge")
HEDGES = ("示意", "待核实", "概数", "待定")      # uncertainty markers shown inline (v4)
COMPONENTS = ("stages", "compare", "chain", "callout", "spec", "options", "chips")   # v4 figure blocks, need evidence
ICONS = ("spark", "layers", "flow", "target", "shield", "gauge", "book", "chat", "code", "map", "clock", "check",
         "camera", "search", "users", "bolt")
ID_RE = re.compile(r"^([tdopbv])(\d+)$")
URL_RE = re.compile(r"https?://[^\s<>\"'`)\]}，。；、）】]+")
MERMAID_HEADS = ("flowchart", "graph", "sequenceDiagram", "stateDiagram", "classDiagram",
                 "erDiagram", "timeline", "mindmap", "gantt", "journey", "pie")


class OpError(ValueError):
    pass


# ---------------------------------------------------------------- state

def empty_state(revision=0):
    return {"schema": SCHEMA, "revision": revision, "through": 0, "updated": "",
            "kind": "mixed", "title": "", "current": "",
            "seq": {k: 0 for k in TYPE_OF},
            "order": [],          # topic ids, creation order; never reordered
            "ent": {},            # id -> entity
            # v4/v5 extension slots (unused in v3, kept so the schema doesn't break later)
            "template": None,     # scene template id, e.g. "coding-session"
            "ext": {}}


def _new_id(st, typ, forced=None):
    p = PREFIX[typ]
    st["seq"].setdefault(p, 0)   # states created before v5 have no "v" counter
    if forced:
        m = ID_RE.match(forced)
        if not m or m.group(1) != p:
            raise OpError(f"bad forced id {forced}")
        st["seq"][p] = max(st["seq"][p], int(m.group(2)))
        return forced
    st["seq"][p] += 1
    return f"{p}{st['seq'][p]}"


def _id_num(i):
    m = ID_RE.match(i)
    return int(m.group(2)) if m else 0


# ---------------------------------------------------------------- evidence

_STRIP = re.compile(r"[\s*_`#>|~\-\[\]()（）【】「」『』“”\"'‘’.,，。:：;；!！?？、/\\…·]+")


def _norm(s):
    return _STRIP.sub("", unicodedata.normalize("NFKC", str(s or "")).lower())


def _bigrams(s):
    s = _norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def similarity(a, b):
    """max(Jaccard, containment of the shorter text) on character bigrams."""
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    inter = len(A & B)
    j = inter / len(A | B)
    c = inter / min(len(A), len(B)) if min(len(A), len(B)) >= 8 else 0.0
    return max(j, 0.82 * c)


def _partial(q, t):
    """Fuzzy containment score of q in t (0..1)."""
    if not q or not t:
        return 0.0
    sm = difflib.SequenceMatcher(None, q, t, autojunk=False)
    m = sm.find_longest_match(0, len(q), 0, len(t))
    if m.size == 0:
        return 0.0
    lo = max(0, m.b - m.a - 4)
    win = t[lo:lo + len(q) + 8]
    blocks = difflib.SequenceMatcher(None, q, win, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / len(q)


def verify_evidence(ev, texts, hi, default_turn=None, threshold=0.85):
    """ev={turn, quote}; texts={turn: raw text}. Returns normalized evidence with status.

    The quote must be findable in the stated turn's original text (fuzzy, markdown/whitespace
    insensitive). If it's found in another turn instead, the turn is corrected.
    """
    if not isinstance(ev, dict):
        ev = {}
    quote = str(ev.get("quote") or "").strip().strip("“”\"'「」…").strip()
    try:
        turn = int(ev.get("turn") or default_turn or 0)
    except (TypeError, ValueError):
        turn = int(default_turn or 0)
    turn = turn if 1 <= turn <= hi else (default_turn or hi)
    out = {"turn": turn, "quote": quote[:200]}
    q = _norm(quote)
    if len(q) < 4:
        out["status"] = "unverified" if quote else "none"
        return out
    order = [turn] + sorted((n for n in texts if n != turn and n <= hi), key=lambda n: (abs(n - turn), -n))
    for n in order:
        if q in _norm(texts.get(n, "")):
            out.update(turn=n, status="verified")
            if n != turn:
                out["moved_from"] = turn
            return out
    best, at = 0.0, turn
    for n in order:
        s = _partial(q, _norm(texts.get(n, "")))
        if s > best:
            best, at = s, n
    if best >= threshold:
        out.update(turn=at, status="verified", match=round(best, 2))
        if at != turn:
            out["moved_from"] = turn
    else:
        out.update(status="unverified", match=round(best, 2))
    return out


# ---------------------------------------------------------------- blocks

def _url_ok(u, urls):
    u = str(u or "").strip()
    return u.startswith(("http://", "https://")) and (u in urls or u.rstrip("/") in urls)


def _turn(v, hi):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= hi else None


def _hedge(v):
    return v if v in HEDGES else None


def _s(v, n):
    return str(v or "").strip()[:n]


def _list(v, lo, hi_n):
    v = v if isinstance(v, list) else []
    return v[:hi_n] if len(v) >= lo else None


def clean_component(b):
    """v4 figure blocks. The model only fills data; rendering is fixed. Returns None if unusable."""
    t = b.get("type")
    out = {"type": t}
    if b.get("title"):
        out["title"] = _s(b["title"], 40)
    if t == "stages":
        items = []
        for x in _list(b.get("items"), 2, 6) or []:
            if isinstance(x, dict) and _s(x.get("name"), 24):
                it = {"name": _s(x["name"], 24)}
                for f, n in (("lead", 120), ("badge", 16)):
                    if x.get(f):
                        it[f] = _s(x[f], n)
                pts = [_s(p, 80) for p in (x.get("points") or [])[:4] if _s(p, 80)]
                if pts:
                    it["points"] = pts
                if x.get("state") in ("pain", "tbd", "done"):
                    it["state"] = x["state"]
                items.append(it)
        if len(items) < 2:
            return None
        out["items"] = items
    elif t == "compare":
        cols = []
        for x in _list(b.get("cols"), 2, 3) or []:
            if isinstance(x, dict) and _s(x.get("name"), 24):
                pts = [_s(p, 80) for p in (x.get("points") or [])[:6] if _s(p, 80)]
                if pts:
                    c = {"name": _s(x["name"], 24), "points": pts}
                    if x.get("tag"):
                        c["tag"] = _s(x["tag"], 16)
                    cols.append(c)
        if len(cols) < 2:
            return None
        out["cols"] = cols
        if b.get("verdict"):
            out["verdict"] = _s(b["verdict"], 120)
    elif t == "chain":
        steps = []
        for x in _list(b.get("steps"), 2, 6) or []:
            x = {"text": x} if isinstance(x, str) else x
            if isinstance(x, dict) and _s(x.get("text"), 60):
                st = {"text": _s(x["text"], 60)}
                if x.get("note"):
                    st["note"] = _s(x["note"], 80)
                steps.append(st)
        if len(steps) < 2:
            return None
        out["steps"] = steps
        if b.get("result"):
            out["result"] = _s(b["result"], 120)
    elif t == "callout":
        if not _s(b.get("text"), 240):
            return None
        out.update(tone=b.get("tone") if b.get("tone") in ("ok", "warn", "info") else "info", text=_s(b["text"], 240))
    elif t == "spec":
        items = []
        for x in _list(b.get("items"), 2, 12) or []:
            if isinstance(x, dict) and _s(x.get("k"), 20) and _s(x.get("v"), 60):
                it = {"k": _s(x["k"], 20), "v": _s(x["v"], 60)}
                if x.get("bad"):
                    it["bad"] = True
                items.append(it)
        if len(items) < 2:
            return None
        out["items"] = items
    elif t == "options":
        items = []
        for i, x in enumerate(_list(b.get("items"), 2, 3) or []):
            if isinstance(x, dict) and _s(x.get("name"), 30):
                it = {"tag": _s(x.get("tag") or "ABC"[i], 8), "name": _s(x["name"], 30)}
                if x.get("desc"):
                    it["desc"] = _s(x["desc"], 140)
                if x.get("pick") and not any(y.get("pick") for y in items):
                    it["pick"] = True
                items.append(it)
        if len(items) < 2:
            return None
        out["items"] = items
        if b.get("note"):
            out["note"] = _s(b["note"], 140)
    elif t == "chips":
        items = []
        for x in _list(b.get("items"), 2, 12) or []:
            x = {"t": x} if isinstance(x, str) else x
            if isinstance(x, dict) and _s(x.get("t"), 24):
                it = {"t": _s(x["t"], 24)}
                if x.get("note"):
                    it["note"] = _s(x["note"], 40)
                items.append(it)
        if len(items) < 2:
            return None
        out["items"] = items
    else:
        return None
    return out


def clean_block(b, urls, hi):
    if not isinstance(b, dict):
        return None
    t = b.get("type")
    if t in COMPONENTS:
        return clean_component(b)
    if t == "table":
        cols = [str(c) for c in b.get("cols") or []]
        rows = [[str(c) for c in r] for r in b.get("rows") or [] if isinstance(r, list)]
        out = {"type": t, "cols": cols, "rows": rows}
        if b.get("title"):
            out["title"] = str(b["title"])[:40]
        return out if cols and rows else None
    if t in ("links", "sources"):
        items = []
        for x in b.get("items") or []:
            if isinstance(x, dict) and _url_ok(x.get("u"), urls):
                it = {"t": str(x.get("t") or x["u"]), "u": str(x["u"]).strip()}
                if t == "sources" and x.get("note"):
                    it["note"] = str(x["note"])
                items.append(it)
        return {"type": t, "items": items} if items else None
    if t == "files":
        items = []
        for x in b.get("items") or []:
            if isinstance(x, dict) and str(x.get("path", "")).strip():
                it = {"path": str(x["path"]).strip(),
                      "change": x.get("change") if x.get("change") in CHANGES else "修改"}
                if x.get("note"):
                    it["note"] = str(x["note"])
                items.append(it)
        return {"type": t, "items": items} if items else None
    if t == "steps":
        items = [{"text": str(x.get("text")).strip(), "done": bool(x.get("done"))}
                 for x in b.get("items") or [] if isinstance(x, dict) and str(x.get("text") or "").strip()]
        return {"type": t, "items": items} if items else None
    if t == "mermaid":
        code = str(b.get("code") or "").strip()
        return {"type": t, "code": code} if code.startswith(MERMAID_HEADS) else None
    if t == "quote":
        text = str(b.get("text") or "").strip()
        if not text:
            return None
        q = {"type": t, "text": text}
        n = _turn(b.get("turn"), hi)
        if n:
            q["turn"] = n
        return q
    return None


def collect_urls(texts, extra=None):
    blob = "\n".join(texts.values()) + "\n" + json.dumps(extra or {}, ensure_ascii=False)
    urls = set()
    for u in URL_RE.findall(blob):
        u = u.rstrip(".,;:!?*_")
        urls.update((u, u.rstrip("/")))
    return urls


# ---------------------------------------------------------------- validation (model op -> normalized op)

class Ctx:
    """What validation needs to know about the batch being applied."""

    def __init__(self, texts, lo, hi, urls=None, rev=0):
        self.texts, self.lo, self.hi = texts, lo, hi
        self.urls = urls if urls is not None else collect_urls(texts)
        self.rev = rev
        self.refs = {}
        self.user_turns = None   # v6: turns the person actually wrote (ask_turn must be one of them); None = don't check


def _txt(v, n=400):
    return str(v or "").strip()[:n]


def _live(e):
    return e.get("state", "live") == "live"


def _resolve_topic(st, ctx, ref):
    ref = str(ref or "").strip()
    tid = ctx.refs.get(ref, ref)
    e = st["ent"].get(tid)
    if not e or e["type"] != "topic":
        raise OpError(f"unknown topic {ref!r}")
    if not _live(e):
        raise OpError(f"topic {tid} was {e.get('reason') or e['state']} into {e.get('into', '?')}; use that topic")
    return tid


def _get(st, i, types=None):
    e = st["ent"].get(str(i or ""))
    if not e:
        raise OpError(f"unknown id {i!r}")
    if types and e["type"] not in types:
        raise OpError(f"{i} is a {e['type']}, expected {'/'.join(types)}")
    return e


def _visual_fields(out, op, ctx, default_turn, new, cur=None):
    """Shared checks for a visual plan: fixed type list, a one-line title and relation, verified-or-flagged evidence."""
    vt = op.get("vtype") or op.get("visual_type")
    if new or vt:
        if vt not in VISUAL_TYPES:
            raise OpError(f"visual type must be one of {'/'.join(VISUAL_TYPES)}")
        if not cur or vt != cur.get("vtype"):
            out["vtype"] = vt
    for f, n in (("title", 30), ("relation", 120)):
        v = _txt(op.get(f), n)
        if new and not v:
            raise OpError(f"visual without {f}")
        if v and (not cur or v != cur.get(f)):
            out[f] = v
    if new or op.get("evidence"):
        out["evidence"] = verify_evidence(op.get("evidence"), ctx.texts, ctx.hi, default_turn)
    if _hedge(op.get("hedge")) and (not cur or op["hedge"] != cur.get("hedge")):
        out["hedge"] = op["hedge"]
    return out


def visual_hash(v):
    """Plan hash: redraw only when what the figure must say changes."""
    import hashlib
    ev = v.get("evidence") or {}
    raw = json.dumps([v.get("vtype"), v.get("title"), v.get("relation"), ev.get("quote"), v.get("hedge")], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


ASK_MAX, TITLE_MAX, WHY_MAX, POINT_MAX = 30, 28, 60, 40
OWNERS = ("user", "agent")
LEVELS = ("user", "impl")
USE_KINDS = ("url", "path", "cmd", "say")


def _local_up(u):
    """A local page is usable only if it answers now (1 s)."""
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(u, method="GET"), timeout=1) as r:
            return r.status < 400
    except Exception:
        return False


def clean_use(items, texts, urls=None, limit=5):
    """v6.2 "你能用的": things the user can click or copy. Every item must be real:
    url  -> http(s), said in the conversation (or the digest page itself); a local one must answer right now
    path -> exists on this machine;  cmd / say -> appears verbatim in the conversation."""
    import os
    blob = "\n".join((texts or {}).values())
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        k, v, t = it.get("kind"), str(it.get("v") or "").strip(), _txt(it.get("t"), 30)
        if k not in USE_KINDS or not v or len(v) > 300:
            continue
        if k == "url":
            if not re.match(r"https?://", v):
                continue
            if re.match(r"https?://(127\.0\.0\.1|localhost):47850/(v|api)/", v):   # old debug views / internal endpoints are not for the user
                continue
            local = re.match(r"https?://(127\.0\.0\.1|localhost)(:\d+)?", v)
            said = v in blob or v.rstrip("/") in blob or (urls and (v in urls or v.rstrip("/") in urls))
            if local:
                if not ((said or v.startswith("http://127.0.0.1:47850")) and _local_up(v)):
                    continue
            elif not said:
                continue
        elif k == "path":
            if not os.path.exists(os.path.expanduser(v)):
                continue
        elif v not in blob:
            continue
        if any(x["v"] == v for x in out):
            continue
        out.append({"t": t or v[:30], "kind": k, "v": v})
        if len(out) == limit:
            break
    return out   # v6 budgets (chars); over-budget text is kept but linted


def _owner_fields(out, op, typ, cur):
    """v6.2: who a decision / todo belongs to (owner user|agent) and, for decisions, whether it is the user's own call
    or an implementation choice (level user|impl). Only the person's explicit stance or adoption makes it user-level."""
    if typ in ("decision", "todo") and op.get("owner") in OWNERS and op["owner"] != cur.get("owner"):
        out["owner"] = op["owner"]
    if typ == "decision" and op.get("level") in LEVELS and op["level"] != cur.get("level"):
        out["level"] = op["level"]


def _topic_v6(out, op, ctx, st, cur):
    """v6 topic fields: ask (the user's question, paraphrased) + ask_turn, why (cause / turn of events), key (<=3 item ids shown)."""
    cur = cur or {}
    if op.get("ask") and _txt(op["ask"], 80) != cur.get("ask"):
        out["ask"] = _txt(op["ask"], 80)
    t = _turn(op.get("ask_turn"), ctx.hi)
    if t and ctx.user_turns is not None and t not in ctx.user_turns:
        t = max([n for n in ctx.user_turns if n <= t] or [0]) or None   # a session report / subagent prompt is not the ask
    if t and t != cur.get("ask_turn"):
        out["ask_turn"] = t
    if op.get("why") and _txt(op["why"], 160) != cur.get("why"):
        out["why"] = _txt(op["why"], 160)
    if "obsolete" in op and _txt(op.get("obsolete"), 80) != (cur.get("obsolete") or ""):   # v6.2: the section's result was replaced later
        out["obsolete"] = _txt(op.get("obsolete"), 80)
    if op.get("ask_label") in ("问", "说") and op["ask_label"] != cur.get("ask_label"):
        out["ask_label"] = op["ask_label"]
    if op.get("tag") and _txt(op["tag"], 16) != cur.get("tag"):
        out["tag"] = _txt(op["tag"], 16)
    if isinstance(op.get("use"), list):
        u = clean_use(op["use"], ctx.texts, ctx.urls)
        if u != cur.get("use"):
            out["use"] = u
    if op.get("fig"):   # reuse a figure: a live visual shown by this topic (its own or a merged topic's)
        f = str(op["fig"])
        e = st["ent"].get(f)
        if e and e["type"] == "visual" and _live(e) and (cur.get("id") is None or owner_topic(st, e["topic"]) == cur.get("id")) and f != cur.get("fig"):
            out["fig"] = f
    if isinstance(op.get("steps"), list):   # v6.1 evolution table: one visible line per step "#a–b what → why"
        steps = []
        for x in op["steps"][:10]:
            if not isinstance(x, dict) or not _txt(x.get("what"), 60):
                continue
            r = [n for n in (_turn(v, ctx.hi) for v in (x.get("turns") or [])[:2]) if n]
            if not r:
                continue
            steps.append({"turns": [min(r), max(r)], "what": _txt(x["what"], 60), "why": _txt(x.get("why"), 60)})
        steps.sort(key=lambda x: x["turns"])
        if steps != cur.get("steps"):
            out["steps"] = steps
    if isinstance(op.get("key"), list):
        tid = cur.get("id")
        key = []
        for k in op["key"][:4]:
            k = ctx.refs.get(str(k), str(k))
            e = st["ent"].get(k)
            if e and e["type"] in ("decision", "point") and _live(e) and (tid is None or owner_topic(st, k) == tid) and k not in key:
                key.append(k)
        if key != cur.get("key"):
            out["key"] = key


def validate(st, op, ctx):
    """Turn one model op into a normalized, fully-resolved op, or raise OpError. Does not mutate st."""
    if not isinstance(op, dict):
        raise OpError("op is not an object")
    kind = op.get("op")
    hi = ctx.hi
    if kind == "meta":
        out = {"op": "meta"}
        if op.get("title"):
            out["title"] = _txt(op["title"], 60)
        if op.get("current"):
            out["current"] = _txt(op["current"], 200)
        if op.get("kind") in KINDS:
            out["kind"] = op["kind"]
        if len(out) == 1:
            raise OpError("empty meta")
        return out

    if kind == "add":
        typ = op.get("type")
        if typ == "topic":
            title = _txt(op.get("title"), 80)
            if not title:
                raise OpError("topic without title")
            r = [x for x in (_turn(v, hi) for v in (op.get("turns") or [])[:2]) if x]
            a, b = (min(r), max(r)) if r else (ctx.lo, hi)
            fixed = None
            if a < ctx.lo:   # a new topic can't take over already-digested turns (no moving history)
                fixed, a = f"turns start {a}->{ctx.lo}", ctx.lo
                b = max(a, b)
            out = {"op": "add", "type": "topic", "title": title,
                   "short": _txt(op.get("short") or title, 16), "turns": [a, b],
                   "status": op.get("status") if op.get("status") in STATUSES else "active",
                   "verdict": _txt(op.get("verdict"), 300), "summary": _txt(op.get("summary"), 600)}
            _topic_v6(out, op, ctx, st, None)
            if out["verdict"]:
                out["verdict_ev"] = verify_evidence(op.get("evidence"), ctx.texts, hi, b)
            if op.get("ref"):
                out["ref"] = _txt(op["ref"], 40)
            if _hedge(op.get("hedge")):
                out["hedge"] = op["hedge"]
            if fixed:
                out["fixed"] = fixed
            return out
        if typ in ITEM_TYPES:
            tid = _resolve_topic(st, ctx, op.get("topic"))
            text = _txt(op.get("text"), 400)
            if not text:
                raise OpError(f"{typ} without text")
            nt = _norm(text)
            for e in st["ent"].values():
                if e["type"] == typ and e.get("topic") == tid and _live(e) and _norm(e["text"]) == nt:
                    raise OpError(f"duplicate of {e['id']}")
                if (typ == "point" and e["type"] in ("point", "decision") and e.get("topic") == tid and _live(e)
                        and len(nt) >= 10 and similarity(e["text"], text) >= 0.7):
                    raise OpError(f"near-duplicate of {e['id']} (say each fact once)")
            turn = _turn(op.get("turn"), hi) or (_turn((op.get("evidence") or {}).get("turn"), hi)
                                                   if isinstance(op.get("evidence"), dict) else None) or hi
            out = {"op": "add", "type": typ, "topic": tid, "text": text, "turn": turn}
            _owner_fields(out, op, typ, {})
            if op.get("ref"):
                out["ref"] = _txt(op["ref"], 40)
            if typ != "point" or op.get("evidence"):
                out["evidence"] = verify_evidence(op.get("evidence"), ctx.texts, hi, turn)
                if out["evidence"]["status"] == "verified":
                    out["turn"] = out["evidence"]["turn"]
            if _hedge(op.get("hedge")):
                out["hedge"] = op["hedge"]
            return out
        if typ == "block":
            tid = _resolve_topic(st, ctx, op.get("topic"))
            b = clean_block(op.get("block"), ctx.urls, hi)
            if not b:
                raise OpError("invalid block")
            live = [e for e in st["ent"].values() if e["type"] == "block" and e.get("topic") == tid and _live(e)]
            if len(live) >= MAX_BLOCKS:
                raise OpError(f"topic {tid} already has {MAX_BLOCKS} blocks")
            out = {"op": "add", "type": "block", "topic": tid, "block": b}
            if b["type"] in COMPONENTS:   # figures must trace back to the transcript
                out["evidence"] = verify_evidence(op.get("evidence"), ctx.texts, hi, st["ent"][tid]["turns"][1])
            if _hedge(op.get("hedge")):
                out["hedge"] = op["hedge"]
            return out
        if typ == "visual":
            tid = _resolve_topic(st, ctx, op.get("topic"))
            if any(e["type"] == "visual" and e.get("topic") == tid and _live(e) for e in st["ent"].values()):
                raise OpError(f"topic {tid} already has a visual; use update or supersede")
            return _visual_fields({"op": "add", "type": "visual", "topic": tid}, op, ctx, st["ent"][tid]["turns"][1], new=True)
        raise OpError(f"add: unknown type {typ!r}")

    if kind == "update":
        e = _get(st, ctx.refs.get(str(op.get("id") or ""), op.get("id")))
        typ = e["type"]
        if not _live(e):
            raise OpError(f"{e['id']} is {e['state']}; can't update")
        out = {"op": "update", "id": e["id"]}
        if typ == "topic":
            for f, n in (("title", 80), ("short", 16), ("verdict", 300), ("summary", 600)):
                if op.get(f) and _txt(op[f], n) != e.get(f):
                    out[f] = _txt(op[f], n)
            if op.get("status") in STATUSES and op["status"] != e["status"]:
                out["status"] = op["status"]
            _topic_v6(out, op, ctx, st, e)
            if _hedge(op.get("hedge")) and op["hedge"] != e.get("hedge"):
                out["hedge"] = op["hedge"]
            if op.get("turns"):
                r = [x for x in (_turn(v, hi) for v in (op.get("turns") or [])[:2]) if x]
                if r and max(r) > e["turns"][1]:
                    out["turns"] = [e["turns"][0], max(r)]   # start never moves; only extend
            if "verdict" in out:
                out["verdict_ev"] = verify_evidence(op.get("evidence"), ctx.texts, hi, out.get("turns", e["turns"])[1])
            if len(out) == 2:
                raise OpError(f"update {e['id']}: nothing changed")
            return out
        if typ in ITEM_TYPES:
            if op.get("topic") and _resolve_topic(st, ctx, op["topic"]) != e["topic"]:
                raise OpError("items can't move between topics")
            if op.get("text") and _txt(op["text"]) != e["text"]:
                if typ == "decision":
                    raise OpError("decision text can't be rewritten; use supersede")
                out["text"] = _txt(op["text"])
            if op.get("evidence"):
                out["evidence"] = verify_evidence(op["evidence"], ctx.texts, hi, e.get("turn"))
            if _hedge(op.get("hedge")) and op["hedge"] != e.get("hedge"):
                out["hedge"] = op["hedge"]   # allowed on decisions too: it qualifies, it doesn't rewrite
            _owner_fields(out, op, typ, e)
            if len(out) == 2:
                raise OpError(f"update {e['id']}: nothing changed")
            return out
        if typ == "visual":
            out = _visual_fields(out, op, ctx, e["evidence"]["turn"] if e.get("evidence") else hi, new=False, cur=e)
            if len(out) == 2:
                raise OpError(f"update {e['id']}: nothing changed")
            return out
        if typ == "block":
            b = clean_block(op.get("block"), ctx.urls, hi)
            if not b:
                raise OpError("invalid block")
            if b["type"] != e["block"]["type"]:
                raise OpError("block type can't change")
            out = {"op": "update", "id": e["id"]}
            if b != e["block"]:
                out["block"] = b
            if op.get("evidence"):
                out["evidence"] = verify_evidence(op["evidence"], ctx.texts, hi, st["ent"][e["topic"]]["turns"][1])
            if _hedge(op.get("hedge")) and op["hedge"] != e.get("hedge"):
                out["hedge"] = op["hedge"]
            if len(out) == 2:
                raise OpError(f"update {e['id']}: nothing changed")
            return out
        raise OpError("bad update target")

    if kind == "close":
        e = _get(st, op.get("id"))
        if e["type"] == "topic" and op.get("reason") == "merged":
            if not _live(e) and not e.get("into"):   # a merged topic may be re-routed to another live topic (v6.2 regrouping)
                raise OpError(f"{e['id']} already {e['state']}")
            into = _resolve_topic(st, ctx, op.get("into"))
            if into == e["id"] or not _live(st["ent"][into]):
                raise OpError("merge target must be another live topic")
            out = {"op": "close", "id": e["id"], "reason": "merged", "into": into}
            if op.get("note"):
                out["note"] = _txt(op["note"], 200)
            return out
        if e["type"] == "topic":
            if e["status"] == "done":
                raise OpError(f"{e['id']} already done")
            return {"op": "update", "id": e["id"], "status": "done"}
        if not _live(e):
            raise OpError(f"{e['id']} already {e['state']}")
        reason = op.get("reason") if op.get("reason") in CLOSE_REASONS else ("done" if e["type"] == "todo" else "obsolete")
        out = {"op": "close", "id": e["id"], "reason": reason}
        t = _turn(op.get("turn"), hi)
        if t:
            out["turn"] = t
        if op.get("note"):
            out["note"] = _txt(op["note"], 200)
        return out

    if kind == "supersede" and str(op.get("id", "")).startswith("v"):
        e = _get(st, op.get("id"), ("visual",))
        if not _live(e):
            raise OpError(f"{e['id']} already {e['state']}")
        out = _visual_fields({"op": "supersede", "id": e["id"], "type": "visual", "topic": e["topic"],
                              "reason": _txt(op.get("reason"), 200)}, op, ctx, e["evidence"]["turn"], new=True)
        return out

    if kind == "supersede":
        e = _get(st, op.get("id"), ITEM_TYPES)
        if not _live(e):
            raise OpError(f"{e['id']} already {e['state']}")
        text = _txt(op.get("text"))
        if not text:
            raise OpError("supersede without new text")
        turn = _turn(op.get("turn"), hi) or hi
        ev = verify_evidence(op.get("evidence"), ctx.texts, hi, turn)
        if ev["status"] == "verified":
            turn = ev["turn"]
        out = {"op": "supersede", "id": e["id"], "type": e["type"], "topic": e["topic"],
               "text": text, "turn": turn, "evidence": ev, "reason": _txt(op.get("reason"), 200)}
        if _hedge(op.get("hedge")):
            out["hedge"] = op["hedge"]
        return out

    raise OpError(f"unknown op {kind!r}")


# ---------------------------------------------------------------- apply (normalized op -> state); deterministic, used by replay

def apply_op(st, nop, rev):
    k = nop["op"]
    ent = st["ent"]
    if k == "meta":
        for f in ("title", "current", "kind"):
            if f in nop:
                st[f] = nop[f]
        return
    if k == "add":
        typ = nop["type"]
        i = _new_id(st, typ, nop.get("id"))
        nop["id"] = i
        base = {"id": i, "type": typ, "created": rev, "updated": rev, "origin": nop.get("origin", "model"),
                "locked": False, "state": "live"}
        if typ == "topic":
            base.update({f: copy.deepcopy(nop[f]) for f in ("title", "short", "turns", "status", "verdict", "summary")})
            base.update({f: copy.deepcopy(nop[f]) for f in ("ask", "ask_turn", "why", "key", "steps", "ask_label", "tag", "use", "fig", "obsolete") if f in nop})
            if nop.get("verdict_ev"):
                base["verdict_ev"] = nop["verdict_ev"]
            st["order"].append(i)
        elif typ == "block":
            base.update(topic=nop["topic"], block=copy.deepcopy(nop["block"]))
            if "evidence" in nop:
                base["evidence"] = nop["evidence"]
        elif typ == "visual":
            base.update(topic=nop["topic"], **{f: copy.deepcopy(nop[f]) for f in ("vtype", "title", "relation", "evidence") if f in nop})
        else:
            base.update(topic=nop["topic"], text=nop["text"], turn=nop["turn"])
            if "evidence" in nop:
                base["evidence"] = nop["evidence"]
            for f in ("owner", "level"):
                if f in nop:
                    base[f] = nop[f]
        if nop.get("hedge"):
            base["hedge"] = nop["hedge"]
        ent[i] = base
        return
    e = ent[nop["id"]]
    if k == "update":
        prev = {}
        for f, v in nop.items():
            if f in ("op", "id", "prev"):
                continue
            prev[f] = copy.deepcopy(e.get(f))
            e[f] = copy.deepcopy(v)
        nop.setdefault("prev", prev)
        e["updated"] = rev
        return
    if k == "close":
        e["state"], e["reason"], e["updated"] = "closed", nop["reason"], rev
        if nop.get("turn"):
            e["closed_turn"] = nop["turn"]
        if nop.get("note"):
            e["note"] = nop["note"]
        if nop.get("into"):
            e["into"] = nop["into"]
        return
    if k == "supersede" and nop["type"] == "visual":
        ni = _new_id(st, "visual", nop.get("new_id"))
        nop["new_id"] = ni
        ent[ni] = {"id": ni, "type": "visual", "topic": nop["topic"], "created": rev, "updated": rev, "origin": "model",
                   "locked": False, "state": "live", "supersedes": e["id"],
                   **{f: copy.deepcopy(nop[f]) for f in VISUAL_FIELDS if f in nop}}
        e.update(state="superseded", by=ni, updated=rev)
        return
    if k == "supersede":
        ni = _new_id(st, nop["type"], nop.get("new_id"))
        nop["new_id"] = ni
        ent[ni] = {"id": ni, "type": nop["type"], "topic": nop["topic"], "text": nop["text"], "turn": nop["turn"],
                   "evidence": nop["evidence"], "created": rev, "updated": rev, "origin": "model",
                   "locked": False, "state": "live", "supersedes": e["id"]}
        if nop.get("hedge"):
            ent[ni]["hedge"] = nop["hedge"]
        e.update(state="superseded", by=ni, updated=rev)
        if nop.get("reason"):
            e["reason"] = nop["reason"]
        return
    raise OpError(f"apply: unknown op {k}")


def apply_batch(st, ops, ctx):
    """Validate + apply model ops one by one. Invalid ops are rejected, valid ones applied.

    Returns (new_state, applied, rejected). The input state is never mutated.
    """
    st = copy.deepcopy(st)
    rev = st["revision"] + 1
    ctx.rev = rev
    applied, rejected = [], []
    if not isinstance(ops, list):
        raise OpError("ops is not a list")
    for op in ops:
        try:
            nop = validate(st, op, ctx)
            tgt = st["ent"].get(nop.get("id", ""))
            if tgt and tgt.get("locked"):
                raise OpError(f"{tgt['id']} is locked by user")
            apply_op(st, nop, rev)
            if nop.get("ref"):
                ctx.refs[nop["ref"]] = nop["id"]
            applied.append(nop)
        except OpError as e:
            rejected.append({"op": op, "why": str(e)})
        except Exception as e:  # never let one weird op break the batch
            rejected.append({"op": op, "why": f"internal: {type(e).__name__}: {e}"})
    st["revision"] = rev
    return st, applied, rejected


# ---------------------------------------------------------------- migration v1/v2 -> v3

def migrate(d, through=None):
    """One-shot import of a v1/v2 digest.json into a v3 state. Ids are assigned in reading order."""
    st = empty_state()
    if not d:
        return st
    if d.get("schema") == SCHEMA and "ent" in d:
        return copy.deepcopy(d)
    st["kind"] = d.get("kind") if d.get("kind") in KINDS else "mixed"
    st["title"] = str(d.get("title") or "")
    st["current"] = str(d.get("current") or "")
    st["through"] = int(through if through is not None else d.get("through") or 0)
    st["updated"] = str(d.get("updated") or "")
    topics = [t for t in d.get("topics") or [] if isinstance(t, dict) and (t.get("title") or t.get("short"))]
    v2items = any(isinstance(t.get("decisions"), list) or isinstance(t.get("open"), list) for t in topics)
    tids = []
    rev = 1
    hi = max(st["through"], 1)
    for i, t in enumerate(topics):
        r = [int(x) for x in (t.get("turns") or []) if str(x).lstrip("-").isdigit()]
        turns = [min(r), max(r)] if r else [hi, hi]
        nop = {"op": "add", "type": "topic", "origin": "migrated", "title": str(t.get("title") or t.get("short")),
               "short": str(t.get("short") or t.get("title"))[:16], "turns": turns,
               "status": t.get("status") if t.get("status") in STATUSES else ("active" if i == len(topics) - 1 else "done"),
               "verdict": str(t.get("verdict") or ""), "summary": str(t.get("summary") or "")}
        apply_op(st, nop, rev)
        tids.append(nop["id"])

    def owner(item):
        n = item.get("topic")
        if isinstance(n, int) and 1 <= n <= len(tids):
            return tids[n - 1]
        turn = item.get("turn")
        for j, t in enumerate(topics):
            r = t.get("turns") or []
            if len(r) >= 2 and isinstance(turn, int) and r[0] <= turn <= r[-1]:
                return tids[j]
        return tids[-1] if tids else None

    def add_item(typ, tid, x):
        x = {"text": x} if isinstance(x, str) else x
        if not isinstance(x, dict) or not str(x.get("text") or "").strip() or not tid:
            return
        turn = x.get("turn") if isinstance(x.get("turn"), int) else st["ent"][tid]["turns"][1]
        apply_op(st, {"op": "add", "type": typ, "origin": "migrated", "topic": tid, "text": str(x["text"]).strip(),
                      "turn": turn, "evidence": {"turn": turn, "quote": "", "status": "legacy"}}, rev)

    for j, t in enumerate(topics):
        tid = tids[j]
        if v2items:
            for x in t.get("decisions") or []:
                add_item("decision", tid, x)
            for x in t.get("open") or []:
                add_item("todo", tid, x)
        for p in t.get("points") or []:
            if str(p).strip():
                apply_op(st, {"op": "add", "type": "point", "origin": "migrated", "topic": tid, "text": str(p).strip(),
                              "turn": st["ent"][tid]["turns"][1]}, rev)
        blocks = list(t.get("blocks") or [])
        if isinstance(t.get("table"), dict):
            blocks.append({"type": "table", **t["table"]})
        if isinstance(t.get("links"), list):
            blocks.append({"type": "links", "items": t["links"]})
        for b in blocks:
            if isinstance(b, dict) and b.get("type"):
                apply_op(st, {"op": "add", "type": "block", "origin": "migrated", "topic": tid,
                              "block": {k: v for k, v in b.items() if k != "id"}}, rev)
    if not v2items:
        for x in d.get("decisions") or []:
            add_item("decision", owner(x if isinstance(x, dict) else {}), x)
        for x in d.get("open") or []:
            add_item("todo", owner(x if isinstance(x, dict) else {}), x)
    st["revision"] = rev
    return st


# ---------------------------------------------------------------- materialize state -> digest.json (v3, v2-compatible)

def _item_view(e):
    v = {"id": e["id"], "text": e["text"], "turn": e.get("turn"), "rev": e["created"], "urev": e["updated"]}
    ev = e.get("evidence")
    if ev:
        v["evidence"] = ev
        if ev.get("status") == "unverified" or (ev.get("status") == "none" and e["type"] != "point"):
            v["unverified"] = True
    if e.get("supersedes"):
        v["supersedes"] = e["supersedes"]
    if e.get("hedge"):
        v["hedge"] = e["hedge"]
    for f in ("owner", "level"):
        if e.get(f):
            v[f] = e[f]
    return v


def _block_view(e):
    v = dict(e["block"], id=e["id"])
    if e.get("evidence"):
        v["evidence"] = e["evidence"]
        if e["evidence"].get("status") in ("unverified", "none"):
            v["unverified"] = True
    if e.get("hedge"):
        v["hedge"] = e["hedge"]
    return v


def materialize(st):
    ent = st["ent"]
    by_topic = {}
    for i in sorted(ent, key=lambda i: (i[0], _id_num(i))):
        e = ent[i]
        if e["type"] != "topic":
            by_topic.setdefault(e.get("topic"), []).append(e)
    topics = []
    merged = {}
    for tid in st["order"]:
        t = ent[tid]
        if not _live(t) and t.get("into") and owner_topic(st, tid):
            kids = by_topic.get(tid, [])
            merged.setdefault(owner_topic(st, tid), []).append({
                "id": tid, "title": t["title"], "turns": list(t["turns"]),
                "items": [dict(_item_view(e), type=e["type"]) for e in kids if e["type"] in ("decision", "point") and _live(e)]})
    for idx, tid in enumerate(st["order"]):
        t = ent[tid]
        if not _live(t):
            continue
        kids = by_topic.get(tid, []) + [e for m in merged.get(tid, []) for e in by_topic.get(m["id"], []) if e["type"] == "todo"]
        live = lambda typ: [e for e in kids if e["type"] == typ and _live(e)]
        tv = {"id": tid, "title": t["title"], "short": t["short"], "turns": list(t["turns"]),
              "status": t["status"], "verdict": t.get("verdict", ""), "summary": t.get("summary", ""),
              "points": [e["text"] for e in live("point")],
              "point_items": [_item_view(e) for e in live("point")],
              "decisions": [_item_view(e) for e in live("decision")],
              "open": [_item_view(e) for e in live("todo")],
              "blocks": [_block_view(e) for e in live("block")],
              "closed": [dict(_item_view(e), type=e["type"], state=e["state"], reason=e.get("reason", ""),
                              by=e.get("by")) for e in kids if e["type"] in ITEM_TYPES and not _live(e)],
              "rev": t["created"], "urev": max([t["updated"]] + [e["updated"] for e in kids])}
        if t.get("verdict_ev"):
            tv["verdict_ev"] = t["verdict_ev"]
        for f in ("ask", "ask_turn", "why", "steps", "ask_label", "tag", "use", "obsolete"):
            if t.get(f):
                tv[f] = copy.deepcopy(t[f])
        if t.get("key"):
            tv["key"] = [k for k in t["key"] if k in ent and _live(ent[k])]
        if merged.get(tid):
            tv["merged"] = merged[tid]
        if t.get("hedge"):
            tv["hedge"] = t["hedge"]
        vis = live("visual")
        if t.get("fig") and t["fig"] in ent and _live(ent[t["fig"]]):
            vis = [ent[t["fig"]]]
        if vis:
            v = vis[0]
            tv["visual"] = {"id": v["id"], "type": v.get("vtype"), "title": v.get("title", ""), "relation": v.get("relation", ""),
                            "evidence": v.get("evidence"), "hedge": v.get("hedge"), "hash": visual_hash(v)}
        topics.append(tv)
    out = {"schema": SCHEMA, "revision": st["revision"], "kind": st["kind"], "title": st["title"],
           "current": st["current"], "through": st["through"], "updated": st["updated"],
           "template": st.get("template"), "topics": topics}
    out["decisions"] = [dict(x, topic=i + 1, topic_id=t["id"]) for i, t in enumerate(topics) for x in t["decisions"]]
    out["open"] = [dict(x, topic=i + 1, topic_id=t["id"]) for i, t in enumerate(topics) for x in t["open"]]
    return out


# ---------------------------------------------------------------- replay + changes

def replay(records):
    st = None
    for r in records:
        if r.get("kind") in ("migrate", "reset"):
            st = copy.deepcopy(r["state"])
            continue
        if r.get("kind") not in ("ops", None):   # e.g. "figure" events: drawing log, not state
            continue
        if st is None:
            st = empty_state()
        for nop in r.get("ops") or []:
            apply_op(st, copy.deepcopy(nop), r["rev"])
        st["revision"] = r["rev"]
        if r.get("through") is not None:
            st["through"] = r["through"]
        if r.get("at"):
            st["updated"] = r["at"]
    return st


def strip_volatile(st):
    s = copy.deepcopy(st)
    s.pop("updated", None)
    return s


def changes_since(records, st, since):
    """Aggregate ops after revision `since` into one entry per entity. No model calls."""
    floor = 0
    for r in records:
        if r.get("kind") in ("migrate", "reset"):
            floor = r["rev"]
    reset = since < floor and any(r.get("kind") == "reset" and r["rev"] > since for r in records)
    since = max(since, floor)
    rank = {"added": 3, "superseded": 2, "closed": 2, "updated": 1}
    agg, order, turns = {}, [], []
    for r in records:
        if r.get("kind") != "ops" or r["rev"] <= since:
            continue
        if r.get("turns"):
            turns.append(r["turns"])
        for nop in r.get("ops") or []:
            k = nop["op"]
            if k == "meta":
                continue
            if k == "add":
                i, ch = nop["id"], "added"
            elif k == "supersede":
                for i, ch in ((nop["id"], "superseded"), (nop["new_id"], "added")):
                    if i not in agg:
                        order.append(i)
                    if rank[ch] > rank.get(agg.get(i, {}).get("change"), 0):
                        agg[i] = {"change": ch, "rev": r["rev"]}
                continue
            elif k == "close":
                i, ch = nop["id"], "closed"
            else:
                i, ch = nop["id"], "updated"
                if "status" in nop and nop["status"] == "done" and len([f for f in nop if f not in ("op", "id", "prev")]) == 1:
                    ch = "closed"
            if i not in agg:
                order.append(i)
            if rank[ch] > rank.get(agg.get(i, {}).get("change"), 0):
                agg[i] = {"change": ch, "rev": r["rev"]}
            else:
                agg[i]["rev"] = max(agg[i]["rev"], r["rev"])
    ent = st["ent"]
    out = []
    for i in order:
        e = ent.get(i)
        if not e:
            continue
        tid = i if e["type"] == "topic" else e.get("topic")
        t = ent.get(tid, {})
        c = {"id": i, "type": e["type"], "change": agg[i]["change"], "rev": agg[i]["rev"],
             "topic": tid, "topic_short": t.get("short", ""), "state": e.get("state", "live")}
        if e["type"] == "topic":
            c.update(text=e["title"], verdict=e.get("verdict", ""), turn=e["turns"][1], status=e["status"])
        elif e["type"] == "block":
            c.update(text=e["block"]["type"], turn=t.get("turns", [0, 0])[1])
        elif e["type"] == "visual":
            c.update(text=f"{e.get('vtype')}：{e.get('title')}", turn=(e.get("evidence") or {}).get("turn"))
        else:
            c.update(text=e["text"], turn=e.get("turn"))
            if e.get("evidence"):
                c["evidence"] = e["evidence"]
            if e.get("by"):
                c["by"] = e["by"]
                c["by_text"] = ent.get(e["by"], {}).get("text", "")
        out.append(c)
    return {"since": since, "revision": st["revision"], "reset": reset, "batches": turns, "changes": out}


def read_records(path):
    recs = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        recs.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    except FileNotFoundError:
        pass
    return recs


def check_invariants(records):
    """Monotonicity across revisions: ids never disappear, never change type/topic, topic start never moves,
    topic order is append-only. Returns a list of violations (empty = ok)."""
    bad = []
    st = None
    prev = None
    for r in records:
        if r.get("kind") not in ("ops", "migrate", "reset", None):
            continue
        if r.get("kind") in ("migrate", "reset"):
            st, prev = copy.deepcopy(r["state"]), None
        else:
            st = st or empty_state()
            for nop in r.get("ops") or []:
                apply_op(st, copy.deepcopy(nop), r["rev"])
            st["revision"] = r["rev"]
        if prev:
            for i, e in prev["ent"].items():
                n = st["ent"].get(i)
                if not n:
                    bad.append(f"rev {r['rev']}: {i} disappeared")
                    continue
                if n["type"] != e["type"] or n.get("topic") != e.get("topic"):
                    bad.append(f"rev {r['rev']}: {i} changed type/topic")
                if e["type"] == "topic" and n["turns"][0] != e["turns"][0]:
                    bad.append(f"rev {r['rev']}: {i} start moved {e['turns'][0]}->{n['turns'][0]}")
                if e["type"] != "topic" and e.get("text") and n.get("text") != e.get("text") and e["type"] == "decision":
                    bad.append(f"rev {r['rev']}: decision {i} text rewritten")
                if _live(e) is False and _live(n):
                    bad.append(f"rev {r['rev']}: {i} resurrected")
            if st["order"][:len(prev["order"])] != prev["order"]:
                bad.append(f"rev {r['rev']}: topic order changed")
        prev = copy.deepcopy(st)
    return bad


# ---------------------------------------------------------------- overview (v4): recap/cover framing, cached in digest.overview.json

ROWS = ("你要的", "定了什么", "手上有", "还剩")
ROW_TYPES = {"你要的": ("topic",), "定了什么": ("decision",), "手上有": ("topic", "material"), "还剩": ("todo",)}
ROW_MAX = {"你要的": 3, "定了什么": 5, "手上有": 3, "还剩": 3}
# "定了什么" holds standing decisions about the thing itself, not how the work was organised
PROCESS = re.compile(r"调研|研究|调查|并行|分.{0,2}路|评测|试跑|开\s*\d*\s*个|交给|另开|session 做|预算|上限|credits|先.{1,10}再|等.{1,12}(做完|完成|结束)")


def live_order(st):
    return [t for t in st["order"] if _live(st["ent"][t])]


def clean_rows(rows, st, materials=None):
    """Status header (v6): four fixed rows, <=3 items each; every item points at a live topic / decision / todo,
    or a produced file / link of the materials layer (F<n> / L<n>). Unknown targets are dropped."""
    ent = st["ent"]
    mats = materials or {}
    out = []
    by = {r.get("label"): r for r in rows or [] if isinstance(r, dict)}
    for label in ROWS:
        items, cap = [], ROW_MAX[label]
        for it in (by.get(label) or {}).get("items") or []:
            if not isinstance(it, dict) or not _s(it.get("t"), 40):
                continue
            to = str(it.get("to") or "")
            e = ent.get(to)
            ok = False
            if e and _live(e) and e["type"] in ROW_TYPES[label] and owner_topic(st, to):
                ok = not (label == "定了什么" and (PROCESS.search(e["text"]) or PROCESS.search(it["t"])))   # a task or process is not a decision
            elif "material" in ROW_TYPES[label] and re.fullmatch(r"F\d+", to):
                ok = int(to[1:]) < len(mats.get("files") or [])
            elif "material" in ROW_TYPES[label] and re.fullmatch(r"L\d+", to):
                ok = int(to[1:]) < len(mats.get("links") or [])
            if ok and to not in [x["to"] for x in items]:
                items.append({"t": _s(it["t"], 40), "to": to})
            if len(items) == cap:
                break
        out.append({"label": label, "items": items})
    return out


def owner_topic(st, i):
    """Live topic that shows entity i on the page (its own topic, or the topic it was merged into)."""
    ent = st["ent"]
    e = ent.get(i)
    if not e:
        return None
    t = e if e["type"] == "topic" else ent.get(e.get("topic"))
    for _ in range(5):
        if not t:
            return None
        if _live(t):
            return t["id"]
        t = ent.get(t.get("into"))
    return None


def lint(st):
    """v6 writing-rule violations on live topics (logged, never blocking): budgets, numbers repeated across
    fields of one topic, internal codenames in title / why."""
    bad = []
    ent = st["ent"]
    code = re.compile(r"(?<![A-Za-z])v\d+(?:\.\d+)?(?![A-Za-z])|(?<![A-Za-z])ops?(?![A-Za-z])|schema|hook|block|catalog|骨架|方向\s*[A-C](?![A-Za-z])", re.I)
    num = re.compile(r"(?<![\d.,A-Za-z])\d[\d,]*(?:\.\d+)?")
    for tid in live_order(st):
        t = ent[tid]
        for f, n in (("title", TITLE_MAX), ("ask", ASK_MAX), ("why", WHY_MAX)):
            if len(t.get(f) or "") > n:
                bad.append(f"{tid}.{f} {len(t[f])}>{n}")
        for f in ("title", "why"):
            c = code.findall(t.get(f) or "")
            if c:
                bad.append(f"{tid}.{f} codename {','.join(c)}")
        shown = [("title", t.get("title")), ("why", t.get("why") or t.get("verdict"))] + \
                [(k, ent[k]["text"]) for k in t.get("key") or [] if k in ent]
        seen = {}
        for f, txt in shown:
            for m in num.findall(txt or ""):
                m = m.replace(",", "")
                if len(m) >= 2 and m in seen and seen[m] != f:
                    bad.append(f"{tid} number {m} in {seen[m]} and {f}")
                seen.setdefault(m, f)
        for x in t.get("steps") or []:
            if len(x["what"]) + len(x.get("why") or "") > POINT_MAX:
                bad.append(f"{tid}.step #{x['turns'][0]} {len(x['what']) + len(x.get('why') or '')}>{POINT_MAX}")
        for k in t.get("key") or []:
            if k in ent and len(ent[k]["text"]) > POINT_MAX:
                bad.append(f"{k} {len(ent[k]['text'])}>{POINT_MAX}")
    return bad


def clean_overview(o, st, materials=None):
    """Validate a model-written overview against the current state. Parts must cover every topic once, in order."""
    if not isinstance(o, dict):
        raise OpError("overview is not an object")
    order = live_order(st)
    out = {"schema": 2, "kicker": _s(o.get("kicker"), 20), "title": _s(o.get("title") or o.get("headline"), 40),
           "lede": _s(o.get("lede"), 90), "summary": _s(o.get("summary"), 260),
           "insight": re.sub(r"^(观察|洞察)[：:]\s*", "", _s(o.get("insight"), 220))}
    if not out["title"]:
        raise OpError("overview without title")
    seen, parts = set(), []
    for p in o.get("parts") or []:
        if not isinstance(p, dict):
            continue
        ts = [t for t in (p.get("topics") or []) if t in order and t not in seen]
        if not ts:
            continue
        seen.update(ts)
        parts.append({"title": _s(p.get("title"), 14) or f"Part {len(parts) + 1}", "topics": ts})
    missing = [t for t in order if t not in seen]
    if missing:
        if parts:
            parts[-1]["topics"] += missing
        else:
            parts = [{"title": "全部话题", "topics": missing}]
    rank = {t: (st["ent"][t]["turns"][0], i) for i, t in enumerate(order)}   # reading order = where a topic starts
    for p in parts:
        p["topics"].sort(key=rank.get)
    parts.sort(key=lambda p: rank[p["topics"][0]])
    out["parts"] = parts
    concepts = []
    for c in (o.get("concepts") or [])[:3]:
        if isinstance(c, dict) and _s(c.get("name"), 10):
            concepts.append({"name": _s(c["name"], 10), "desc": _s(c.get("desc"), 30),
                             "icon": c.get("icon") if c.get("icon") in ICONS else "spark"})
    out["concepts"] = concepts
    out["headline"] = _s(o.get("headline"), 40)
    out["rows"] = clean_rows(o.get("rows"), st, materials)
    out["n_topics"] = len(order)
    out["revision"] = st["revision"]
    return out


def overview_fallback(st):
    """Rule-based framing used until (or instead of) the model overview: chronological parts of <=3 topics."""
    order = live_order(st)
    parts = [{"title": f"第 {i // 3 + 1} 段", "topics": order[i:i + 3]} for i in range(0, len(order), 3)]
    return {"schema": 1, "fallback": True, "kicker": "", "title": st.get("title", ""), "lede": st.get("current", ""),
            "summary": "", "insight": "", "parts": parts, "concepts": [], "n_topics": len(order),
            "revision": st["revision"]}
