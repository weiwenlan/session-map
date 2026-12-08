"""Deterministic input pack for the briefing/handoff digest (no model).

Everything the writer needs from one session, built only from events.jsonl and the existing materials / figures:
turns (who spoke: user / agent report / subagent prompt), the user's answers in ask_user forms (parse_turns does
not surface them, but they carry several of the user's decisions), materials with stable short ids (L = link,
F = file) and the session's already-drawn figures.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
from core import STATE, parse_turns, session_dir  # noqa: E402
import links as LK  # noqa: E402
import outputs as OUT  # noqa: E402


def local(ts):
    """A timestamp in this computer's local time (or the "timezone" setting)."""
    return core.local_time(ts) if ts else None


def form_opts(p):
    """The choices a form field offered (enum / oneOf / multi-select items), as shown to the user."""
    it = p.get("items") or {}
    vals = p.get("enum") or [o.get("title") or o.get("const") for o in p.get("oneOf") or []] \
        or it.get("enum") or [o.get("title") or o.get("const") for o in it.get("anyOf") or []]
    names = p.get("enumNames") or []
    return [str(names[i] if i < len(names) and names[i] else v) for i, v in enumerate(vals or []) if v not in (None, "")]


def forms(ev_path):
    """{turn: [{"q": message the AI asked, "fields": [field titles], "opts": {field title: [choices]}, "a": the user's
    answer text}]} from ask_user calls."""
    n, pending, out = 0, {}, {}
    with open(ev_path, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t, d = e.get("type"), e.get("data") or {}
            if t == "user.message":
                n += 1
            elif t == "tool.execution_start" and d.get("toolName") == "ask_user":
                args = d.get("arguments") or {}
                props = ((args.get("requestedSchema") or {}).get("properties") or {})
                pending[d.get("toolCallId")] = (n, args.get("message") or "", [p.get("title") or k for k, p in props.items()],
                                                {(p.get("title") or k): form_opts(p) for k, p in props.items() if form_opts(p)})
            elif t == "tool.execution_complete" and d.get("toolCallId") in pending:
                tn, msg, fields, opts = pending.pop(d["toolCallId"])
                r = d.get("result") or {}
                a = (r.get("detailedContent") or r.get("content") or "").strip()
                a = re.sub(r"^User responded:\s*", "", a)
                if a:
                    out.setdefault(tn, []).append({"q": msg, "fields": fields, "opts": opts, "a": a})
    return out


def md_rows(md):
    """Body rows of a Markdown table, cells stripped of ** and ` (links keep their text)."""
    out = []
    for i, ln in enumerate(md.strip().splitlines()):
        if i < 2 or not ln.strip().startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", ln.strip().strip("|"))]
        out.append([re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", c).replace("**", "").replace("`", "") for c in cells])
    return out


def clip(s, head, tail=0):
    s = (s or "").strip()
    if len(s) <= head + tail + 40:
        return s
    return s[:head].rstrip() + "\n…（中间略）…\n" + (s[-tail:].lstrip() if tail else "")


def figures(d):
    idx_p = d / "files" / "figures" / "index.json"
    try:
        idx = json.loads(idx_p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for vid, r in idx.items():
        if r.get("status") not in ("ok", "repaired") or not r.get("file"):
            continue
        try:
            h = (d / "files" / "figures" / r["file"]).read_text(encoding="utf-8")
        except OSError:
            continue
        g = lambda k: (m.group(1) if (m := re.search(rf'data-visual-{k}="([^"]*)"', h)) else "")
        out[vid] = {"title": g("title"), "type": g("type"), "relation": g("relation"), "hash": r.get("hash", ""),
                    "heights": r.get("heights") or {}}
    return out


def out_path(pk):
    """Where the page data goes: <data>/sessions/<id>/digest.json (never into the conversation's own folder)."""
    p = core.data_path(pk["sid"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def stable_ids(items, key, prefix, idmap):
    """Give items ids that never move between runs: known keys keep their id, new keys get the next free number."""
    used = {int(v[len(prefix):]) for v in idmap.values() if v.startswith(prefix)}
    nxt = max(used | {0}) + 1
    for it in items:
        k = it[key]
        if k not in idmap:
            idmap[k] = f"{prefix}{nxt}"
            nxt += 1
        it["id"] = idmap[k]
    return items


def build(sid, idmap_path=None, upto=None, lang=None):
    """upto: pretend the conversation ended after turn N (for measuring incremental updates on real later turns).
    lang: keep this page language (an earlier build's); None = decide (switch file, setting, detection)."""
    d = session_dir(sid) or STATE / sid
    ev = d / "events.jsonl"
    all_turns = parse_turns(ev)
    turns = [t for t in all_turns if t["done"] and (upto is None or t["n"] <= upto)]
    cutoff = next((t["ts"] for t in all_turns if upto is not None and t["n"] == upto + 1), None)
    fm = forms(ev)
    mats = LK.extract(d)
    if upto is not None:
        keep = lambda x: min(x.get("turns") or [0]) <= upto
        mats = {"links": [dict(l, turns=[n for n in l["turns"] if n <= upto]) for l in mats["links"] if keep(l)],
                "files": [dict(f, turns=[n for n in f["turns"] if n <= upto]) for f in mats["files"] if keep(f)],
                "tables": [t for t in mats["tables"] if t["turn"] <= upto]}
    links = [l for l in mats["links"] if l.get("source") != "research"]
    research = [l for l in mats["links"] if l.get("source") == "research"]
    L = [{"id": f"L{i + 1}", "url": l["url"], "title": l.get("title") or l.get("host") or "", "host": l.get("host") or "",
          "turns": l.get("turns") or [], "context": (l.get("context") or "")[:90], "local": bool(l.get("local")),
          "source": l.get("source")} for i, l in enumerate(links)]
    tl0 = [{"n": t["n"], "from": t.get("from", "user"), "answer": t["answer"]} for t in turns]
    lg = core.lang_for(sid, turns, keep=lang)
    spend, cwd, ents = OUT.deliverables(d, tl0, mats["files"], upto=upto, cutoff=cutoff)
    bg = OUT.background(ev, upto=upto, cutoff=cutoff, lang=lg)
    notes = {f["path"]: (f.get("note") or "") for f in mats["files"]}
    F = [{"path": f["path"], "display": f["display"], "how": f["how"], "turns": f["turns"], "is_dir": f["is_dir"],
          "note": (notes.get(f["path"]) or f.get("ctx") or "")[:90], "must": f["must"], "kind": f["kind"], "why": f["why"]} for f in ents]
    idp = Path(idmap_path) if idmap_path else None
    idmap = json.loads(idp.read_text(encoding="utf-8")) if idp and idp.exists() else {}
    stable_ids(F, "path", "F", idmap)
    L = stable_ids(L, "url", "L", idmap)
    if idp:
        idp.parent.mkdir(parents=True, exist_ok=True)
        idp.write_text(json.dumps(idmap, ensure_ascii=False, indent=0), encoding="utf-8")
    F.sort(key=lambda f: int(f["id"][1:]))
    L.sort(key=lambda l: int(l["id"][1:]))
    R = [{"url": l["url"], "title": l.get("title") or l.get("host") or "", "host": l.get("host") or "", "turns": l.get("turns") or []}
         for l in research]
    T = [{"id": t["id"], "turn": t["turn"], "title": t.get("title") or "", "cols": t["cols"], "rows": md_rows(t.get("md") or "")}
         for t in mats["tables"]]
    tl = []
    for t in turns:
        lt = local(t["ts"])
        tl.append({"n": t["n"], "from": t.get("from", "user"), "ts": t["ts"], "local": lt.strftime("%m-%d %H:%M") if lt else "",
                   "user": t["user"], "answer": t["answer"], "forms": fm.get(t["n"], [])})
    texts = {}
    for t in tl:
        extra = "\n".join(x["q"] + "\n" + x["a"] for x in t["forms"])
        texts[t["n"]] = (t["user"] or "") + "\n" + (t["answer"] or "") + ("\n" + extra if extra else "")
    blob = "\n".join((t.get("user") or "") + "\n" + (t.get("answer") or "") for t in all_turns if upto is None or t["n"] <= upto)
    return {"sid": sid, "dir": str(d), "lang": lg, "through": turns[-1]["n"] if turns else 0, "turns": tl, "texts": texts, "blob": blob,
            "links": L, "files": F, "research": R, "tables": T, "figures": figures(d), "spend": spend, "cwd": cwd, "bg": bg,
            "end_ts": turns[-1]["ts"] if turns else "",
            "span": [tl[0]["local"], tl[-1]["local"]] if tl else ["", ""]}


WHO = {"user": "【你】", "agent": "【子会话回报（另一个 AI session 交回来的，不是你说的）】", "subagent": "【子任务提示（AI 派给调研助手的，略）】"}


def transcript(pack, turns=None, user_head=1100, user_tail=320, agent_max=2600, answer_max=2600):
    out = []
    for t in (pack["turns"] if turns is None else turns):
        frm = t["from"]
        head = f"### #{t['n']} · {t['local']}"
        if frm == "user":
            body = WHO["user"] + clip(t["user"], user_head, user_tail)
        elif frm == "agent":
            body = WHO["agent"] + clip(t["user"], agent_max)
        else:
            body = WHO["subagent"]
        parts = [head, body]
        if t["answer"].strip():
            parts.append("【AI】" + clip(t["answer"], answer_max))
        for x in t["forms"]:
            parts.append("【AI 在表单里问】" + clip(x["q"], 700) + "\n【你在表单里答】" + x["a"])
        out.append("\n".join(parts))
    return "\n\n".join(out)


def materials_index(pack):
    lines = ["链接（L）："]
    for l in pack["links"]:
        lines.append(f"{l['id']} {l['title']} | {l['url']} | #{','.join(map(str, l['turns']))}" + (" | 本地" if l["local"] else "")
                     + (f" | {l['context']}" if l["context"] else ""))
    lines.append("文件（F）：标“交付物”的是程序认定的、交到你手上的东西（AI 在回答里给过、在侧栏打开过或发布过的文档 / 页面，让你跑的脚本，写过文件的代码目录）")
    for f in pack["files"]:
        lines.append(f"{f['id']} {f['display']}{'/' if f['is_dir'] else ''} | {'、'.join(f['how'])} | #{','.join(map(str, f['turns'][:6]))}"
                     + (" | 交付物" if f.get("must") else "") + (f" | {f['note']}" if f["note"] else ""))
    if pack.get("bg"):
        lines.append("后台（B）：这段对话另开的 session 和建的定时任务（程序从工具记录里找到的，名字和 ID 准确）")
        for b in pack["bg"]:
            lines.append(f"{b['id']} {'另开的 session' if b['kind'] == 'session' else '定时任务'}「{b['name']}」"
                         + (f" | {b['sched']}" if b.get("sched") else "") + (" | 已停用" if b.get("enabled") is False else "") + f" | #{b['turn']}")
    return "\n".join(lines)


def figures_index(pack):
    return "\n".join(f"{v} {f['type']}「{f['title']}」：{f['relation'][:80]}" for v, f in
                     sorted(pack["figures"].items(), key=lambda x: int(x[0][1:])))


if __name__ == "__main__":
    p = build(sys.argv[1])
    tx = transcript(p)
    print(len(tx), "transcript chars;", len(p["turns"]), "turns;", sum(len(t["forms"]) for t in p["turns"]), "form answers;",
          len(p["links"]), "links;", len(p["files"]), "files;", len(p["research"]), "research;", len(p["figures"]), "figures")
