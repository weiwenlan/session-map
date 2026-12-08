"""对话走向 for the v7.2 page: the conversation as a tree read top to bottom. The conversation is the root; its topics
sit side by side below it; inside a topic, lines (one aspect of the topic each) branch out of the step they grew from and
run down in time order; options the AI offered and nobody took hang off the step as dashed leaves.

The model reads a compact transcript once and names the topics, the lines (each with the step it grew from) and the
user's steps (questions, choices, also those made in forms, pushbacks, topic switches, returns) with the options the AI
offered at each. The program then checks everything against the conversation:
- a step is a turn where the user spoke or answered a form; a sub-session's report or a subagent prompt never is;
- turns that only ask for progress ("继续", "现在什么情况") fold into the step before them, unless they decided something;
- a line grows out of an earlier step of the same topic, or out of the topic itself;
- an option's wording must be found verbatim in that turn's AI answer, form question or form choices, or it is dropped;
- every question row of the page ("你问 → 结果") hangs on some step, so its result stays reachable from the tree;
- ids are F<turn> (and F<turn>.o<k> for options), so they stay put across full runs and incremental updates."""
import json
import re
from collections import Counter

import ops as O   # the digest's quote matching (NFKC, markdown- and whitespace-insensitive)

EDGES = ("开头", "接着聊", "选了选项", "否定纠正", "换话题", "回到旧话题")
OPT_STATUS = ("没聊", "走了", "放弃")
LIMITS = {"label": 10, "out": 16, "opt": 14, "topic": 8, "line": 8}
OPT_MAX = 5
FOLD_FROM = 12       # a tree with more steps than this starts with its earlier, finished side topics folded
RECENT = 8           # ... a side topic counts as finished when it ended before the last this-many steps
STATUSY = re.compile(
    r"^\s*(?:继续(?:吧|做|弄)?|接着(?:做|弄|来)?|你继续|go(?:\s+on)?|continue|keep\s+going|carry\s+on|"
    r"ok(?:ay)?|好的?|嗯+|行|可以|收到|怎么样了?|进展(?:如何|怎么样)?|"
    r"(?:现在|目前)(?:什么|啥|怎么样的?)?(?:情况|状况|进展|状态)?(?:了|呢)?|"
    r"(?:status|status\s+update|any\s+(?:update|news)|what(?:'s| is)\s+the\s+status)|"
    r"nijixu|jixu|\?+|？+)\s*[。.!！?？~～]*\s*$",
    re.I,
)
OPT_LINE = re.compile(r"^\s*(?:[-*•+]\s+)?(?:\*\*)?\s*(?:\d{1,2}\s*[.)、．:：]|[①-⑳]|[A-Fa-f]\s*[.)、．:：]|"
                      r"(?:方案|选项|方向|路线|做法|版本)\s*[A-Fa-f一二三四五六1-9]|"
                      r"(?:option|plan|approach|route|version)\s*[A-Fa-f1-9]\s*[:.)-])",
                      re.I)
QLINE = re.compile(
    r"(?:要不要|还是|是否|需不需要|可以.{0,12}吗|想.{0,10}吗|行吗|好吗|选哪|你看|你定|你选|"
    r"should\s+we|do\s+you\s+want|would\s+you\s+rather|which|shall\s+we|want\s+me\s+to|"
    r"would\s+you\s+like|pick|choose).{0,80}[？?]\s*$",
    re.I,
)
CONFIRM = re.compile(
    r"^\s*(?:要做的?|做吧|你先做吧?|先做吧?|好的?|可以|行|对|是的?|嗯+|go|ok|"
    r"continue|keep\s+going|sounds\s+good|do\s+it|yes\s+please|go\s+ahead|approved|ship\s+it|"
    r"继续(?:吧)?|就这样|按你说的)\s*[。.!！]*\s*$",
    re.I,
)
WHO = {"user": "【你】", "agent": "【子会话回报（另一个 AI session 交回来的，不是你说的）】", "subagent": "【子任务提示（AI 写给调研助手的，不是你说的）】"}


def as_list(x):
    return x if isinstance(x, list) else ([] if x in (None, "") else [x])


def to_int(x):
    try:
        return int(str(x).strip().lstrip("#"))
    except (TypeError, ValueError):
        return None


def chars(s):
    return len(re.sub(r"\s+", "", str(s or "")))


def width(s):
    """Display width in Chinese characters: a Latin letter, digit or ASCII mark counts a little over half of one, so
    "Understand-Anything" fits where 14 Chinese characters fit."""
    s = re.sub(r"\s+", "", str(s or ""))
    return round(sum(0.55 if ord(c) < 0x2E80 else 1 for c in s), 1)


PAIRS = {"“": "”", "「": "」", '"': '"', "『": "』"}


def clean(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    while len(s) >= 2 and PAIRS.get(s[0]) == s[-1] and s.count(s[0]) + s.count(s[-1]) == 2:   # only a pair that wraps it all
        s = s[1:-1].strip()
    return s


def clip(s, head, tail=0):
    s = (s or "").strip()
    if len(s) <= head + tail + 30:
        return s
    return s[:head].rstrip() + " …（略）… " + (s[-tail:].lstrip() if tail else "")


def steps(pk):
    """{turn: 'user' | 'form'}: the turns where the user took a step (their own message, or a form answer, which can sit
    on a turn that started with a sub-session's report)."""
    return {t["n"]: ("user" if t["from"] == "user" else "form") for t in pk["turns"] if t["from"] == "user" or t["forms"]}


def user_words(t):
    """What the user said on a turn: the message (if it's theirs) and their form answers."""
    own = t["user"] if t["from"] == "user" else ""
    return "\n".join([own] + [f["a"] for f in t["forms"]]).strip()


def offer_text(t):
    """Where an option the AI offered can be quoted from: its answer, the form question and the form's choices."""
    parts = [t["answer"] or ""]
    for f in t["forms"]:
        parts.append(f["q"] or "")
        parts += [f"{k}：{' / '.join(v)}" for k, v in (f.get("opts") or {}).items()]
    return "\n".join(parts)


BOLD_ITEM = re.compile(r"^\s*[-*•+]\s+\*\*[^*]{1,40}\*\*")


def option_lines(text, shown=""):
    """Lines of an AI answer that look like choices offered to the user (numbered / lettered items, A/B/C plans, bold
    list items, table rows naming a candidate, a question back to the user); the ones already inside the excerpt are
    skipped."""
    out, seen = [], O._norm(shown)
    for ln in (text or "").splitlines():
        s = ln.strip()
        if len(s) < 4:
            continue
        if s.startswith("|"):
            if re.fullmatch(r"[|:\-\s]+", s) or not re.search(r"\[[^\]]+\]\(|\*\*", s):
                continue
            cells = [re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", c).replace("**", "").replace("`", "").strip() for c in s.strip("|").split("|")]
            v = clip(" · ".join(c for c in cells if c), 90)
        elif OPT_LINE.match(s) or QLINE.search(s) or BOLD_ITEM.match(s):
            v = clip(re.sub(r"\*\*|`", "", s), 90)
        else:
            continue
        k = O._norm(v)[:24]
        if k and k not in seen:
            out.append(v)
            seen += k
        if len(out) >= 14:
            break
    return out


def transcript(pk, turns=None):
    out = []
    for t in (pk["turns"] if turns is None else turns):
        frm = t["from"]
        lines = [f"━━ 第 {t['n']} 轮 · {t['local']} ━━"]   # not "### ": answers carry their own markdown headings
        if frm == "user":
            lines.append(WHO["user"] + clip(t["user"], 380, 140))
        elif frm == "agent":
            lines.append(WHO["agent"] + clip(t["user"], 160))
        else:
            lines.append(WHO["subagent"])
        ans = (t["answer"] or "").strip()
        shown = clip(ans, 360, 640)
        if ans:
            lines.append("【AI】" + shown)
        ol = option_lines(ans, shown)
        if ol:
            lines.append("【AI 列出的选项行（程序从回答里摘的）】\n" + "\n".join("- " + x for x in ol))
        for f in t["forms"]:
            lines.append("【AI 在表单里问】" + clip(f["q"], 520, 200))
            for k, v in (f.get("opts") or {}).items():
                lines.append(f"【表单选项】{k}：{' / '.join(v)}")
            lines.append("【你在表单里答】" + clip(f["a"], 700))
        out.append("\n".join(lines))
    return "\n\n".join(out)


def ledger_index(led):
    asks = [f"{a['id']} · #{a['ev']['turn']} · {a.get('ask', '')} → {(next((f.get('t') for f in a.get('facts') or [] if f.get('ok')), '') or '')[:40]}"
            for a in led.get("asks") or [] if a.get("ok")]
    decs = [f"{d['id']} · #{d['ev']['turn']} · {str(d.get('text') or '')[:44]}" for d in led.get("decisions") or [] if d.get("ok")]
    return "\n".join(asks) or "（无）", "\n".join(decs) or "（无）"


def extract(pk, led, call, costs, prompts, model=None, tag="flow"):
    asks, decs = ledger_index(led)
    p = prompts.FLOW_TASK.replace("{transcript}", transcript(pk)).replace("{asks}", asks).replace("{decisions}", decs)
    return call(p, model, tag, 1, costs)


# ---------------------------------------------------------------- check

def find_offer(pk, turn, quote, byn):
    """Turn whose AI answer / form holds the quote: the stated turn first, then up to 3 turns either way (models
    misnumber); a near-verbatim match (≥ 0.9) only in the stated turn. None = not in the conversation: drop it."""
    q = O._norm(quote)
    if not q or turn is None:
        return None
    for d in (0, -1, 1, -2, 2, -3, 3):   # a form's own choice counts however short it is ("先停")
        t = byn.get(turn + d)
        if t and any(q == O._norm(c) for f in t["forms"] for v in (f.get("opts") or {}).values() for c in v):
            return turn + d
    if len(q) < 4:
        return None
    for d in (0, -1, 1, -2, 2, -3, 3):
        t = byn.get(turn + d)
        if t and q in O._norm(offer_text(t)):
            return turn + d
    t = byn.get(turn)
    if t and O._partial(q, O._norm(offer_text(t))) >= 0.9:
        return turn
    return None


def check(pk, raw, led, bad=None):
    """-> (flow, issues, stats). flow = {"nodes": [...], "lines": {...}, "topics": {...}, "main": topic id}.

    The tree: topics side by side under the conversation; inside a topic, lines (one aspect of it each) that grow out of
    an earlier step of the same topic; steps down each line in time order."""
    st = steps(pk)
    byn = {t["n"]: t for t in pk["turns"]}
    stats, issues = Counter(), []
    bad = bad or (lambda s: "")

    topics, lines = {}, {}
    for t in as_list(raw.get("topics")):
        if isinstance(t, dict) and t.get("id") and str(t["id"]) not in topics:
            topics[str(t["id"])] = {"id": str(t["id"]), "name": clean(t.get("name")), "main": t.get("main") in (True, "true")}
    for l in as_list(raw.get("lines")):
        if isinstance(l, dict) and l.get("id") and str(l["id"]) not in lines:
            lines[str(l["id"])] = {"id": str(l["id"]), "topic": str(l.get("topic") or ""), "name": clean(l.get("name")), "from": to_int(l.get("from"))}

    # 1. nodes: user steps only, one per turn
    nodes = {}
    for x in as_list(raw.get("nodes")):
        if not isinstance(x, dict):
            continue
        n = to_int(x.get("turn"))
        if n not in st:
            stats["dropped_not_user_turn"] += 1
            continue
        mg = {m for m in (to_int(v) for v in as_list(x.get("merged"))) if m in st and m != n}
        if n in nodes:
            nodes[n]["merged"] |= mg
            stats["dup_turn"] += 1
            continue
        nodes[n] = {"turn": n, "label": clean(x.get("label")), "out": clean(x.get("out")), "line": str(x.get("line") or "").strip(),
                    "edge": str(x.get("edge") or "").strip(), "merged": mg, "raw_opts": [o for o in as_list(x.get("options")) if isinstance(o, dict)]}
    if not nodes:
        return {"nodes": [], "lines": {}, "topics": {}, "main": None}, [{"what": "empty"}], stats
    order = sorted(nodes)

    # 2. merged turns: each folds into the step right before it, once; a node can't be merged
    host = {}
    for n in order:
        for m in sorted(nodes[n]["merged"]):
            if m in nodes or m in host:
                continue
            prev = max((k for k in order if k < m), default=None)
            if prev is not None:
                host[m] = prev
                stats["merged_moved"] += prev != n
    # 3. every user step is somewhere: a status-only turn folds into the step before; a real one the model missed is
    # an issue (the fix call adds the node) and folds in meanwhile so the tree stays whole
    ask_turns = {a["ev"]["turn"] for a in led.get("asks") or [] if a.get("ok")}
    for m in sorted(st):
        if m in nodes or m in host:
            continue
        prev = max((k for k in order if k < m), default=None)
        words = user_words(byn[m])
        if STATUSY.match(words or "") and m not in ask_turns:
            stats["status_folded"] += 1
        else:
            issues.append({"what": "missing", "turn": m, "text": clip(words, 80)})
        host[m] = prev if prev is not None else order[0]
    real_ask = {a["ev"]["turn"] for a in led.get("asks") or [] if a.get("ok") and a.get("kind") in ("做事", "研究", "对比", "反馈")}
    dec_turns = {d["ev"]["turn"] for d in led.get("decisions") or [] if d.get("ok")}
    for m, h in host.items():   # a folded turn that decided something, or asked for something real, is a step
        if (m in dec_turns or m in real_ask) and not STATUSY.match(user_words(byn[m]) or "") \
                and not any(i.get("turn") == m for i in issues):
            issues.append({"what": "missing", "turn": m, "text": clip(user_words(byn[m]), 80), "why": "带出了决定或新要求"})
            stats["merged_but_step"] += 1
    for n in order:
        nodes[n]["merged"] = sorted(m for m, h in host.items() if h == n)

    # 4. every step on a known line, every line in a known topic
    for i, n in enumerate(order):
        x = nodes[n]
        if x["line"] in lines:
            continue
        stats["line_fixed"] += 1
        if i == 0:
            lid = x["line"] or "L1"
            lines[lid] = {"id": lid, "topic": next(iter(topics), "t1"), "name": "", "from": None}
            x["line"] = lid
        else:
            x["line"] = nodes[order[i - 1]]["line"]
    for l in lines.values():
        if l["topic"] not in topics:
            stats["topic_fixed"] += 1
            topics[l["topic"] or "t0"] = {"id": l["topic"] or "t0", "name": l["name"], "main": False}
            l["topic"] = l["topic"] or "t0"
    members = {}
    for n in order:
        members.setdefault(nodes[n]["line"], []).append(n)
    lines = {k: dict(v, nodes=members[k]) for k, v in lines.items() if k in members}
    topic_of = {n: lines[nodes[n]["line"]]["topic"] for n in order}
    topics = {k: v for k, v in topics.items() if any(l["topic"] == k for l in lines.values())}
    for x in nodes.values():
        x["topic"] = topic_of[x["turn"]]

    # 5. where a line grows from: an earlier step of the same topic, on another line; otherwise from the topic itself
    for l in lines.values():
        f, first = l["from"], l["nodes"][0]
        if f in host:
            f = host[f]
        if f is not None and (f not in nodes or topic_of[f] != l["topic"] or f >= first or nodes[f]["line"] == l["id"]):
            stats["from_fixed"] += 1
            f = None
        l["from"] = f
    # 5b. a staircase: line after line hangs on the step right before its first step. Drawn, that is one slanted line
    # again, so the fix call looks at those lines once more (it keeps a from it can justify: an option taken there, a
    # correction of that step's result)
    for tid in topics:
        tn = sorted(n for n in order if topic_of[n] == tid)
        stair = [l["id"] for l in sorted((l for l in lines.values() if l["topic"] == tid), key=lambda l: l["nodes"][0])
                 if l["from"] is not None and l["from"] == max((n for n in tn if n < l["nodes"][0]), default=None)
                 and nodes[l["nodes"][0]]["edge"] != "选了选项"]
        if len(stair) >= STAIR:
            issues.append({"what": "stair", "topic": tid, "lines": stair,
                           "turns": sorted({t for lid in stair for t in (lines[lid]["from"], lines[lid]["nodes"][0])})})
            stats["stair_lines"] += len(stair)
    # 6. edges (what kind of step this was); the derived parent is the step before on the same line, or the step the
    # line grew from
    for i, n in enumerate(order):
        x, l = nodes[n], lines[nodes[n]["line"]]
        k = l["nodes"].index(n)
        x["parent"] = l["nodes"][k - 1] if k else l["from"]
        if i == 0:
            x["edge"] = "开头"
        elif x["edge"] not in EDGES or x["edge"] == "开头":
            stats["edge_fixed"] += 1
            x["edge"] = "接着聊"
        first_of_topic = n == min(m for m in order if topic_of[m] == topic_of[n])
        if i and first_of_topic and x["edge"] not in ("换话题", "回到旧话题"):
            x["edge"] = "换话题"

    # 7. options: verified wording, hung on the step at or before the turn that offered them
    raw_by = {n: nodes[n].pop("raw_opts") for n in order}
    for n in order:
        nodes[n]["options"] = []
    for n in order:
        for o in raw_by[n]:
            t0 = to_int(o.get("turn")) or n
            at = find_offer(pk, t0, o.get("quote"), byn)
            if at is None:
                stats["option_unverified"] += 1
                continue
            home = max((k for k in order if k <= at), default=order[0])
            stats["option_moved"] += home != n
            status = str(o.get("status") or "").strip()
            status = status if status in OPT_STATUS else "没聊"
            by = to_int(o.get("by"))
            if by in host:
                by = host[by]
            if by is not None and (by not in nodes or by <= home):
                by = None
            text = clean(o.get("text"))
            if text:
                nodes[home]["options"].append({"text": text, "turn": at, "quote": clean(o.get("quote")), "status": status, "by": by})
    first_open = []   # the same open option offered again later: keep the first time it was offered
    for n in order:
        for o in list(nodes[n]["options"]):
            if o["status"] != "没聊":
                continue
            dup = next((f for f in first_open if O.similarity(o["text"] + o["quote"], f["text"] + f["quote"]) >= 0.6
                        or O._norm(o["text"]) and (O._norm(o["text"]) in O._norm(f["text"] + f["quote"]) or O._norm(f["text"]) in O._norm(o["text"] + o["quote"]))), None)
            if dup:
                nodes[n]["options"].remove(o)
                dup.setdefault("again", []).append(o["turn"])
                stats["option_dup_later"] += 1
            else:
                first_open.append(o)
    for n in order:
        seen, keep = set(), []
        for o in nodes[n]["options"]:
            k = O._norm(o["text"])
            if k in seen:
                stats["option_dup"] += 1
                continue
            seen.add(k)
            keep.append(o)
        if len(keep) > OPT_MAX:
            stats["option_capped"] += len(keep) - OPT_MAX
            keep = [o for o in keep if o["status"] != "放弃"][:OPT_MAX] or keep[:OPT_MAX]
        for k, o in enumerate(keep, 1):
            o["id"] = f"F{n}.o{k}"
        nodes[n]["options"] = keep

    # 8. the main topic is the model's, unless it is a small side of the conversation
    size = Counter(topic_of.values())
    main = next((k for k, t in topics.items() if t["main"]), None)
    biggest = max(size, key=lambda k: (size[k], max(n for n in order if topic_of[n] == k)))
    if main is None or 3 * size[main] < size[biggest]:
        main = biggest
        stats["main_picked"] += 1
    for k, t in topics.items():
        t["main"] = k == main
        if not t["name"]:
            t["name"] = nodes[min(n for n in order if topic_of[n] == k)]["label"][:LIMITS["topic"]]
            stats["topic_named_from_label"] += 1
    for l in lines.values():
        if not l["name"]:
            l["name"] = nodes[l["nodes"][0]]["label"][:LIMITS["line"]]
            stats["line_named_from_label"] += 1

    # 9. wording: lengths and the page's no-internal-code rule (the fix call rewrites these)
    for n in order:
        x = nodes[n]
        for k in ("label", "out"):
            v = x[k]
            why = "空的" if not v else (f"超过 {LIMITS[k]} 字" if width(v) > LIMITS[k] else bad(v))
            if not why and k == "label" and CONFIRM.match(v):
                why = "只是一句确认：写清你确认了做什么（例如“批准做导图”）"
            if why:
                issues.append({"what": k, "turn": n, "text": v, "why": why})
        for o in x["options"]:
            if width(o["text"]) > LIMITS["opt"] or bad(o["text"]):
                issues.append({"what": "opt", "turn": n, "id": o["id"], "text": o["text"], "why": bad(o["text"]) or f"超过 {LIMITS['opt']} 字"})
    for kind, coll in (("topic", topics), ("line", lines)):
        for t in coll.values():
            if width(t["name"]) > LIMITS[kind] or bad(t["name"]):
                issues.append({"what": kind, "id": t["id"], "text": t["name"], "why": bad(t["name"]) or f"超过 {LIMITS[kind]} 字"})
    stats["nodes"], stats["lines"], stats["topics"] = len(order), len(lines), len(topics)
    stats["options"] = sum(len(nodes[n]["options"]) for n in order)
    stats["open"] = sum(o["status"] == "没聊" for n in order for o in nodes[n]["options"])
    flow = {"nodes": [nodes[n] for n in order], "lines": lines, "topics": topics, "main": main}
    return flow, issues, dict(stats)


STAIR = 3   # this many lines in one topic, each on the step right before it, is a staircase


def to_raw(flow):
    """A checked flow back in the model's shape (for a repair round or an incremental update)."""
    return {"topics": [{"id": t["id"], "name": t["name"], "main": t["id"] == flow["main"]} for t in flow["topics"].values()],
            "lines": [{"id": l["id"], "topic": l["topic"], "name": l["name"], "from": l["from"]} for l in flow["lines"].values()],
            "nodes": [{"turn": x["turn"], "line": x["line"], "label": x["label"], "out": x["out"], "edge": x["edge"], "merged": x["merged"],
                       "options": [{"text": o["text"], "turn": o["turn"], "quote": o["quote"], "status": o["status"], "by": o["by"]} for o in x["options"]]}
                      for x in flow["nodes"]]}


def fix(pk, flow, issues, call, costs, prompts, model=None, tag="flow-fix"):
    """One repair call for the items the check flagged (missing steps, over-long or coded wording). Returns raw."""
    raw = to_raw(flow)
    byn = {t["n"]: t for t in pk["turns"]}
    need = sorted({i["turn"] for i in issues if i.get("turn")} | {n for i in issues if i.get("turn") for n in (i["turn"] - 1, i["turn"] + 1) if n in byn}
                  | {n for i in issues for n in i.get("turns") or [] if n in byn})
    items = []
    for i in issues:
        if i["what"] == "missing":
            items.append(f"- 第 {i['turn']} 轮是你的一步（你说：{i['text']}），图上没有节点：补一个节点，放进它所属的子线（或新开一条子线）")
        elif i["what"] in ("label", "out"):
            items.append(f"- 节点 #{i['turn']} 的 {i['what']}「{i['text']}」{i['why']}")
        elif i["what"] == "opt":
            items.append(f"- 节点 #{i['turn']} 的选项 {i['id']}「{i['text']}」{i['why']}（只改 text）")
        elif i["what"] in ("topic", "line"):
            items.append(f"- {'话题' if i['what'] == 'topic' else '子线'} {i['id']} 的名字「{i['text']}」{i['why']}")
        elif i["what"] == "stair":
            ls = {l["id"]: l for l in raw["lines"]}
            first = {l: min(x["turn"] for x in raw["nodes"] if x["line"] == l) for l in i["lines"]}
            items.append(f"- 话题 {i['topic']} 里的子线 " + "、".join(f"{l}「{ls[l]['name']}」（第一步 #{first[l]}，from #{ls[l]['from']}）" for l in i["lines"])
                         + " 一条接一条，每条都挂在它第一步的前一步上，画出来又是一条斜线。逐条看它第一步的内容接的是哪一步：选了那一步 AI 给的方向，"
                           "或者在纠正、追问那一步的结果，from 保持；只是同一件东西的另一个方面，from 改成这件东西定下来或做出来的那一步，没有这样一步就写 null。"
                           "只改 from，不要合并或删掉子线")
    if not items:
        return raw
    p = (prompts.FLOW_FIX_TASK.replace("{transcript}", transcript(pk, [byn[n] for n in need]))
         .replace("{flow}", json.dumps(raw, ensure_ascii=False)).replace("{items}", "\n".join(items)))
    j = call(p, model, tag, 1, costs)
    byt = {x["turn"]: x for x in raw["nodes"]}
    for y in as_list(j.get("nodes")):
        if not isinstance(y, dict) or to_int(y.get("turn")) is None:
            continue
        n = to_int(y.get("turn"))
        if n in byt:
            for k in ("label", "out", "line", "edge"):
                if y.get(k):
                    byt[n][k] = y[k]
            for o in as_list(y.get("options")):
                if isinstance(o, dict) and o.get("id") and o.get("text"):
                    k = to_int(str(o["id"]).split(".o")[-1])
                    if k and 1 <= k <= len(byt[n]["options"]):
                        byt[n]["options"][k - 1]["text"] = o["text"]
        else:
            y = {k: y.get(k) for k in ("turn", "line", "label", "out", "edge", "merged", "options")}
            y["turn"] = n
            byt[n] = y
            raw["nodes"].append(y)
    for coll in ("topics", "lines"):
        named = {str(t.get("id")): t for t in as_list(j.get(coll)) if isinstance(t, dict) and t.get("id")}
        for t in raw[coll]:
            if t["id"] in named and named[t["id"]].get("name"):
                t["name"] = named[t["id"]]["name"]
            if coll == "lines" and t["id"] in named and "from" in named[t["id"]]:
                t["from"] = named[t["id"]]["from"]
        have = {t["id"] for t in raw[coll]}
        for k, t in named.items():   # a new line (or topic) for a step that was missing
            if k not in have:
                raw[coll].append({kk: t.get(kk) for kk in (("id", "name", "main") if coll == "topics" else ("id", "topic", "name", "from"))})
    for x in raw["nodes"]:   # merged turns that just became nodes are no longer merged anywhere
        x["merged"] = [m for m in as_list(x.get("merged")) if m not in byt]
    raw["nodes"].sort(key=lambda x: to_int(x.get("turn")) or 0)
    return raw


def build(pk, led, call, costs, prompts, model=None, bad=None):
    """extract → check → (one repair round) → check. -> (flow, stats)"""
    raw = extract(pk, led, call, costs, prompts, model)
    flow, issues, stats = check(pk, raw, led, bad)
    stats = {"first": stats, "issues_first": len(issues)}
    raw2 = raw
    if issues and flow["nodes"]:
        raw2 = fix(pk, flow, issues, call, costs, prompts, model)
        flow, issues, s2 = check(pk, raw2, led, bad)
        stats["after_fix"] = s2
    stats["issues_left"] = [i for i in issues][:12]
    flow["raw"] = raw2
    return finish(flow), stats


def finish(flow):
    """Whatever is still too long is cut at a natural break, never mid-word without a mark."""
    for x in flow["nodes"]:
        for k in ("label", "out"):
            x[k] = shorten(x[k], LIMITS[k])
        for o in x["options"]:
            o["text"] = shorten(o["text"], LIMITS["opt"])
    for kind, coll in (("topic", "topics"), ("line", "lines")):
        for t in flow[coll].values():
            t["name"] = shorten(t["name"], LIMITS[kind])
    return flow


def refix(pk, flow, led, call, costs, prompts, model=None, bad=None):
    """The stored raw output checked with the current rules; one repair call only if something is flagged."""
    raw = flow.get("raw") or to_raw(flow)
    f2, issues, stats = check(pk, raw, led, bad)
    out = {"recheck": stats, "issues_first": len(issues)}
    if issues and f2["nodes"]:
        raw = fix(pk, f2, issues, call, costs, prompts, model)
        f2, issues, out["after_fix"] = check(pk, raw, led, bad)
    f2["raw"] = raw
    out["issues_left"] = issues[:12]
    return finish(f2), out


def recheck(pk, flow, led, bad=None):
    """The stored raw output checked again with the current rules (no model call)."""
    raw = flow.get("raw") or to_raw(flow)
    f2, issues, stats = check(pk, raw, led, bad)
    f2["raw"] = raw
    return finish(f2), {"recheck": stats, "issues_left": issues[:12]}


def shorten(s, n):
    s = clean(s)
    if width(s) <= n:
        return s
    k = len(s)
    while k > 1 and width(s[:k]) > n - 1:
        k -= 1
    cut = s[:k]
    m = max(cut.rfind(c) for c in "，,；;、 ：:")
    return (cut[:m] if m >= k // 2 else cut).rstrip("，,；;、 ：:") + "…"


# ---------------------------------------------------------------- incremental

def new_issues(issues, old, flow, new_turns):
    """The issues an incremental update repairs: those its new turns brought (a new step, a new option, a new topic or
    line, a staircase that a new line made). What the tree already had was given its repair at the full build; sending
    it again on every update only pays for the same answer."""
    new = set(new_turns)
    had = set(old.get("topics") or {}) | set(old.get("lines") or {})
    opts = {o["id"] for x in flow["nodes"] for o in x["options"] if o["turn"] in new}
    return [i for i in issues if i["what"] == "empty" or i.get("turn") in new or new & set(i.get("turns") or [])
            or (i["what"] == "opt" and i.get("id") in opts) or (i["what"] in ("topic", "line") and i.get("id") not in had)]


def update(pk, flow, led, new_turns, call, costs, prompts, model=None, bad=None):
    """New turns attach to the tree: the model sees the topics and lines, the last steps of each line, every open
    option and the new turns, and returns the new steps (on an old line or a new one) and which old options they took
    up; the whole tree is checked again (ids are turns, so nothing moves)."""
    raw = to_raw(flow)
    last = {}
    for x in raw["nodes"]:
        last.setdefault(x["line"], []).append(x)
    keep = {x["turn"] for xs in last.values() for x in xs[-3:]} | {x["turn"] for x in raw["nodes"] if any(o["status"] == "没聊" for o in x["options"])}
    ctx = {"topics": raw["topics"], "lines": raw["lines"], "nodes": [x for x in raw["nodes"] if x["turn"] in keep]}
    byn = {t["n"]: t for t in pk["turns"]}
    p = (prompts.FLOW_UPDATE_TASK.replace("{flow}", json.dumps(ctx, ensure_ascii=False))
         .replace("{transcript}", transcript(pk, [byn[n] for n in new_turns if n in byn])))
    j = call(p, model, "flow-update", 1, costs)
    byt = {x["turn"]: x for x in raw["nodes"]}
    for u in as_list(j.get("taken")):   # an old option that a new step picked up
        if not isinstance(u, dict):
            continue
        oid, by = str(u.get("id") or ""), to_int(u.get("by"))
        m = re.match(r"F(\d+)\.o(\d+)$", oid)
        if m and int(m.group(1)) in byt and by:
            ops_ = byt[int(m.group(1))]["options"]
            k = int(m.group(2))
            if 1 <= k <= len(ops_):
                ops_[k - 1]["status"], ops_[k - 1]["by"] = str(u.get("status") or "走了"), by
    for y in as_list(j.get("nodes")):
        if isinstance(y, dict) and to_int(y.get("turn")) in set(new_turns) and to_int(y.get("turn")) not in byt:
            raw["nodes"].append({k: y.get(k) for k in ("turn", "line", "label", "out", "edge", "merged", "options")})
    for coll, keys in (("topics", ("id", "name", "main")), ("lines", ("id", "topic", "name", "from"))):
        have = {t["id"] for t in raw[coll]}
        for t in as_list(j.get(coll)):
            if isinstance(t, dict) and t.get("id") and t["id"] not in have:
                raw[coll].append({k: (t.get(k) if k != "main" else False) for k in keys})
    raw["nodes"].sort(key=lambda x: to_int(x.get("turn")) or 0)
    flow2, issues, stats = check(pk, raw, led, bad)
    fresh = new_issues(issues, flow, flow2, new_turns)
    out = {"update": stats, "issues_first": len(issues), "issues_old": len(issues) - len(fresh)}
    if fresh and flow2["nodes"]:   # the same repair as a full build, with the same (cheap) model; only when flagged
        raw = fix(pk, flow2, fresh, call, costs, prompts, model, tag="flow-update-fix")
        flow2, issues, out["after_fix"] = check(pk, raw, led, bad)
    flow2["raw"] = raw
    out["issues_left"] = issues[:8]
    return finish(flow2), out


# ---------------------------------------------------------------- what the page draws

def link(flow, res, led, same=None):
    """flow (checked) + the resolved page -> the tree's data: topics (in time order; an earlier, finished side topic
    folds on a long tree), lines with the step they grew from, steps with their question rows, decisions and to-dos,
    the open branches. Layout (columns, coordinates) is the page's job."""
    if not flow or not flow.get("nodes"):
        return None
    nodes = [dict(x, options=[dict(o) for o in x["options"]]) for x in sorted(flow["nodes"], key=lambda x: x["turn"])]
    turns = [x["turn"] for x in nodes]
    pos = {n: i for i, n in enumerate(turns)}
    at = {x["turn"]: x for x in nodes}
    owner = {}
    for x in nodes:
        owner[x["turn"]] = x["turn"]
        for m in x["merged"]:
            owner[m] = x["turn"]

    def host(t):
        if t in owner:
            return owner[t]
        prev = [n for n in turns if n <= (t or 0)]
        return prev[-1] if prev else turns[0]

    for x in nodes:
        x.update(id=f"F{x['turn']}", asks=[], decs=[], todos=[], parent=f"F{x['parent']}" if x.get("parent") else None)
        for o in x["options"]:
            o["by"] = f"F{o['by']}" if o.get("by") else None
    for a in res.get("asks") or []:
        at[host(a.get("ask_turn") or 0)]["asks"].append(a["id"])
    dturn = {d["id"]: d["ev"]["turn"] for d in led.get("decisions") or [] if d.get("ok")}
    for coll in ("decisions", "decisions_more", "decisions_minor", "decisions_old"):
        for d in res.get(coll) or []:
            at[host(dturn.get(d["id"]) or min(d.get("turns") or [0]))]["decs"].append(d["id"])
    todo_rows = [t for t in res.get("todos") or []] + [r for tb in res.get("todo_tables") or [] for r in tb.get("rows") or [] if not r.get("done")]
    for t in todo_rows:
        if t.get("no") and t.get("turns"):
            n = at[host(min(t["turns"]))]
            if t["no"] not in n["todos"]:
                n["todos"].append(t["no"])
    for x in nodes:   # an open branch that is also on the to-do list points there instead of repeating it
        fork = any(o["status"] == "走了" for o in x["options"])
        for o in x["options"]:
            if o["status"] != "没聊":
                continue
            for t in todo_rows:
                if t.get("no") and ((same and same(o["text"], t.get("text", ""))) or O.similarity(o["quote"], f"{t.get('text', '')} {t.get('rec', '')}") >= 0.5
                                    or O.similarity(o["text"], t.get("text", "")) >= 0.55):
                    o["todo"] = t["no"]
                    break
            o["prio"] = 0 if o.get("todo") else 1 if fork else 2
    # a gap: other steps came in between (you came back to this line, or the line started later than its fork point)
    for x in nodes:
        p = x.get("parent")
        x["gap"] = bool(p) and pos[x["turn"]] - pos[int(p[1:])] > 1
    lines, topics = {}, {}
    for lid, l in flow["lines"].items():
        ns = [n for n in l["nodes"] if n in at]
        if ns:
            lines[lid] = {"id": lid, "topic": l["topic"], "name": l["name"], "from": f"F{l['from']}" if l.get("from") else None,
                          "nodes": [f"F{n}" for n in ns], "first": ns[0]}
    for tid, t in flow["topics"].items():
        ns = [x["turn"] for x in nodes if x["topic"] == tid]
        if ns:
            topics[tid] = {"id": tid, "name": t["name"], "main": tid == flow.get("main"), "first": ns[0], "last": ns[-1], "n": len(ns),
                           "lines": [l["id"] for l in sorted(lines.values(), key=lambda l: l["first"]) if l["topic"] == tid],
                           "open": sum(o["status"] == "没聊" for x in nodes if x["topic"] == tid for o in x["options"]),
                           "decs": [d for x in nodes if x["topic"] == tid for d in x["decs"]]}
    order = sorted(topics, key=lambda k: topics[k]["first"])
    long_tree = len(nodes) > FOLD_FROM
    for k in order:   # a finished side topic (ended before the last few steps) starts folded on a long tree
        t = topics[k]
        t["fold"] = long_tree and not t["main"] and pos[t["last"]] < len(nodes) - RECENT
    opened = [{"id": o["id"], "node": x["id"], "topic": x["topic"], "text": o["text"], "turn": o["turn"], "todo": o.get("todo"), "prio": o["prio"]}
              for x in nodes for o in x["options"] if o["status"] == "没聊"]
    opened.sort(key=lambda o: (topics[o["topic"]]["first"], o["prio"], o["turn"]))
    return {"nodes": nodes, "lines": lines, "topics": topics, "order": order, "main": flow.get("main"), "open": opened, "now": nodes[-1]["id"]}
