#!/usr/bin/env python3
"""Briefing + handoff digest of one conversation (normally started by run.py; sd.py rebuild starts it from scratch).

  python3 engine/writer.py <sid>                       full build: extract (3 calls) → state audit (2 calls) → write →
                                                      (completeness audit → revise) ×2 → row fixes → deterministic finish
  python3 engine/writer.py <sid> --stage update [--tier economy|quality]
                                                      incremental: only turns after the cached ledger
  python3 engine/writer.py <sid> --stage revise [--feedback f.txt]    one more revise round on the cached page
  python3 engine/writer.py <sid> --stage audit-state   re-check the state ledger
  python3 engine/writer.py <sid> --stage flow          redo only the conversation map on the cached ledger
Then render.py builds the page (<data>/sessions/<id>/page.html, see core.py).

The ledger is the single source of the structured parts (decisions, open items, key numbers, dated items,
checklists, outputs); code lays them out, so they can't drift, repeat or be dropped. Every fact carries a verbatim
quote that code verifies (ops.verify_evidence); unverified facts never reach the page. The model writes only the
head, the "你问 → 结果" rows and 0–3 data figures, and code lints those (jumps instead of content, numbers without a
scope, old values shown as current, status-only rows, unlabeled links, codes in 现在 …) and repairs them row by row.
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import pack as PK  # noqa: E402
import llm  # noqa: E402
import ops as O  # noqa: E402
import prompts as T  # noqa: E402
import outputs as OUT  # noqa: E402
import flow as FL  # noqa: E402
import i18n as I18N  # noqa: E402

SCHEMA_NAME = "brief/7.2"
TODO_MAX = {"date": 4, "pick": 3, "chk": 12, "do": 3, "check": 2}   # visible "要你做的" per group / checklist; the rest fold (hard caps, in code)
TODO_KINDS = ("拍板", "答复", "确认", "去办")
KEYNUM_MAX = 3
TOP_DEC_MAX = 3
DEC_MAX = 8              # visible key decisions (top ones first); lower-ranked ones fold, with their reasons
FIG_MAX = 3
POINTS_MAX = 8
CHECK_STATUS = ("已预订", "已付款", "已购买", "已完成", "已决定（未预订）", "已决定（未购买）", "未办", "待查", "不需要")
DONE_STATUS = ("已预订", "已付款", "已购买", "已完成", "不需要")
RUN_STATUS = ("在跑", "已结束", "不确定")
NOW_KEYS = ("who", "doing", "until", "see")
BUDGET = {"title": 30, "lede": 70, ("now", "who"): 10, ("now", "doing"): 40, ("now", "until"): 30, ("now", "see"): 24, ("asks", "ask"): 20,
          ("asks", "result"): 72, ("asks", "points"): 36, ("asks", "more"): 60, ("groups", "title"): 12, ("figs", "title"): 24}
CODE = re.compile(r"(?<![A-Za-z])v\d+(?:\.\d+)?(?![A-Za-z])|(?<![A-Za-z])ops?(?![A-Za-z])|schema|hook|block|catalog|normalize"
                  r"|骨架|方向\s*[A-C](?![A-Za-z])", re.I)
VAGUE = re.compile(r"另一版|另一个版本|那一版|这一版|对方那版|第\s*\d+\s*轮|(?<![A-Za-z])r\d+(?![A-Za-z\d])|挑战者|\d+\s*\+\s*\d+\s*个")
FILLER = re.compile(r"讨论了|总之|总而言之|值得注意|赋能|闭环|护城河|革命性|重要的是|进一步|AI 建议|综上")
NUM = re.compile(r"(?<![\d.,A-Za-z#/\-:])(?<![A-Za-z] )\d[\d,]*(?:\.\d+)?(?:\s?%|万|倍|k(?![A-Za-z]))?(?![\d/\-:月日号点时])")
MONEY = re.compile(r"(?:US\$|\$|¥|￥)\s?\d[\d,]*(?:\.\d+)?(?:\s?[kK万])?|\d[\d,]*(?:\.\d+)?\s?(?:美元|美金|元|刀)(?![A-Za-z])")
CREDITS = re.compile(r"\d[\d,]*(?:\.\d+)?\s?(?:cr\b|credits?\b|AI credits)", re.I)
SCOPE = re.compile(r"总|合计|共计|一共|累计|全程|每|人均|日均|单次|一次|初估|最终|截至|两人|一人|三人|全家|余额|额度|上限|下限|平均|中位|→|原|曾|改为|降到|涨到"
                  r"|total|upfront|per\s+(?:person|month|day|run|item)|monthly|weekly|annual|one[-\s]?time|cumulative|as\s+of|stored|month|year|day", re.I)
ORDINAL_N = re.compile(r"(\d+|[一二两三四五六七八九十]+)\s*(?:条|点|项|处|个)\s*(差异|区别|不同|要点|理由|原因|结论|建议|发现|风险|教训|规则)?")
CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
SUPERSEDED_ROW = re.compile(r"^[（(]后来被取代[）)]")
REL_TIME = re.compile(r"今天|明天|昨天|今晚|明早|本周末|这周末|下周|本周|这周|刚才|预计还要|还要\s*\d+(?:\s*[-–~]\s*\d+)?\s*(?:个)?(?:小时|分钟)")
ITEM_NO = re.compile(r"第\s*\d+(?:\s*[、,，和]\s*\d+)*\s*(?:项|条|个|件)")
BARE_NOS = re.compile(r"(?<![\d/.:-])\d{1,2}\s*[、,，]\s*\d{1,2}(?:\s*[、,，]\s*\d{1,2})*(?![\d/.:-])(?!\s*(?:月|日|号|点|年|元|美元|%|个月|天|晚|人|位))")
JUMP = re.compile(r"(?:按|改按|照|依|根据|见|参见|同)\s*\[(?:D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]")
REF = re.compile(r"\[(D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]")
TAIL_REFS = re.compile(r"(?:\s*\[(?:D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\])+\s*[。；.;]?\s*$")
# words of the ledger, not of the reader: "台账未提", "src", fact ids like A3.2
INTERNAL = re.compile(r"台账|未提及?|(?<![A-Za-z])(?:src|ledger)(?![A-Za-z])|(?<![A-Za-z0-9])[A-Z]\d+\.\d+(?![\d.])")
# "没有遗留问题" while the page still lists things for you to do
NOLEFT = re.compile(r"没有遗留|无遗留|都已?完成|全部完成|全部做完|都做完|没有要你|没有待办|无待办|不用你(?:再)?做|无需你|没有.{0,4}要你|都已交付|全部交付|没有后续|无后续|没有剩下")
# "…了吗？" is a check, not a choice
CHECKQ = re.compile(r"(?:了吗|了没有|了没|成功了吗|对不对|还在不在|有没有.{0,10}(?:下来|成功|同步|生效|到账|打开|装上))[？?]?$")
METHOD = re.compile(r"改用|换成|选用|采用|选定|选了|照.{1,10}(?:做|实现)|做成|用.{1,14}(?:做|实现|导入|同步|部署|管理)")


def fill(tmpl, **kw):
    for k, v in kw.items():
        tmpl = tmpl.replace("{" + k + "}", str(v))
    return tmpl


def chars(s):
    return I18N.width(s)


def nums(s):
    out = []
    for m in NUM.finditer(str(s or "")):
        n = m.group(0).replace(",", "").replace(" ", "")
        if len(re.sub(r"\D", "", n)) >= 2 or not n.isdigit():
            out.append(n)
    return out


def cn_int(s):
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if len(s) == 2 and s[0] == "十":
        return 10 + CN_NUM.get(s[1], 0)
    if len(s) == 2 and s[1] == "十":
        return CN_NUM.get(s[0], 0) * 10
    return CN_NUM.get(s, 0)


def as_list(x):
    return x if isinstance(x, list) else [] if x in (None, "") else [x]


def id_list(x):
    """A list of ids, whether the model wrote ["N3"] or [{"id":"N3"}] / [{"ref":"O1"}]."""
    return [str(v.get("id") or v.get("ref") or "") if isinstance(v, dict) else str(v) for v in as_list(x)]


def norm_use(u):
    if isinstance(u, dict):
        return {"ref": str(u.get("ref") or "").strip(), "label": str(u.get("label") or "").strip()}
    return {"ref": str(u or "").strip(), "label": ""}


def norm_q(s):
    return re.sub(r"[\s（）()·:：,，]", "", str(s or "")).lower()


def norm_status(s):
    s = str(s or "").strip().replace("(", "（").replace(")", "）")
    return {"已决定未预订": "已决定（未预订）", "已决定": "已决定（未预订）", "已订": "已预订", "已决定未购买": "已决定（未购买）", "已决定（未买）": "已决定（未购买）",
            "已买": "已购买"}.get(s, s)


ASAP = ("尽快", "ASAP", "立即", "现在", "马上")


def parse_date(s):
    if str(s or "").strip() in ASAP:
        return ("ASAP", "ASAP")
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2})(?:\s*(?:\.\.|–|—|~|至|到)\s*(\d{4}-\d{2}-\d{2}))?\s*$", str(s or ""))
    if not m:
        return None
    try:
        a = date.fromisoformat(m.group(1))
        b = date.fromisoformat(m.group(2)) if m.group(2) else a
    except ValueError:
        return None
    return (a, b) if b >= a else (b, a)


def span_dates(pk):
    ts = [t["ts"][:10] for t in pk["turns"] if t.get("ts")]
    return (ts[0], ts[-1]) if ts else ("", "")


# ---------------------------------------------------------------- refs

def norm_url(u):
    u = str(u or "").strip()
    return u if re.match(r"https?://", u) else "http://" + u


def ref_ok(pk, ref):
    """A usable thing: L*/F* id, cmd:<text said verbatim in the conversation>, url:<local page or one said in the conversation>."""
    ref = str(ref or "").strip()
    if re.fullmatch(r"L\d+", ref):
        return any(l["id"] == ref for l in pk["links"])
    if re.fullmatch(r"F\d+", ref):
        f = next((f for f in pk["files"] if f["id"] == ref), None)
        return bool(f) and Path(f["path"]).exists()
    if ref.startswith("cmd:"):
        return len(ref) > 5 and ref[4:].strip() in pk["blob"] and not re.search(r"<[^>]+>", ref)
    if ref.startswith("url:"):
        u = norm_url(ref[4:])
        return u in pk["blob"] or u.rstrip("/") in pk["blob"] or bool(re.match(r"https?://(127\.0\.0\.1|localhost)", u))
    return False


def ref_key(pk, ref):
    """Identity of a usable thing across spellings (L3 and url:<the same url> are the same thing)."""
    ref = str(ref or "").strip()
    if re.fullmatch(r"L\d+", ref):
        l = next((l for l in pk["links"] if l["id"] == ref), None)
        return "u:" + norm_url(l["url"]).rstrip("/") if l else ref
    if ref.startswith("url:"):
        return "u:" + norm_url(ref[4:]).rstrip("/")
    return ref


def ref_label(pk, ref):
    ref = str(ref or "").strip()
    if re.fullmatch(r"L\d+", ref):
        l = next((l for l in pk["links"] if l["id"] == ref), None)
        return f"{l['title']}（{l['url']}）" if l else ref
    if re.fullmatch(r"F\d+", ref):
        f = next((f for f in pk["files"] if f["id"] == ref), None)
        return f["display"] if f else ref
    return ref.split(":", 1)[1].strip() if ref.startswith(("cmd:", "url:")) else ref


def use_of(pk, ref, label=""):
    ref = str(ref or "").strip()
    if re.fullmatch(r"L\d+", ref):
        l = next((l for l in pk["links"] if l["id"] == ref), None)
        if not l:
            return None
        return {"kind": "url", "v": l["url"], "label": label, "name": l["title"], "host": l["host"], "local": l["local"]}
    if re.fullmatch(r"F\d+", ref):
        f = next((f for f in pk["files"] if f["id"] == ref), None)
        if not f:
            return None
        return {"kind": "path", "v": f["display"], "label": label, "name": Path(f["display"]).name, "dir": f["is_dir"]}
    if ref.startswith("cmd:"):
        return {"kind": "cmd", "v": ref[4:].strip(), "label": label}
    if ref.startswith("url:"):
        u = norm_url(ref[4:])
        host = re.sub(r"^https?://([^/]+).*$", r"\1", u)
        return {"kind": "url", "v": u, "label": label, "name": re.sub(r"^https?://", "", u), "host": host,
                "local": bool(re.match(r"https?://(127\.0\.0\.1|localhost)", u))}
    return None


def bad_label(label, pk, ref):
    """A label must say what the thing is for, not repeat its file name, host or URL."""
    s = str(label or "").strip()
    if not s:
        return "没有标签"
    if re.search(r"https?://|/|\\|\.[A-Za-z]{2,5}$", s):
        return "标签写成了路径或文件名"
    u = use_of(pk, ref)
    if u and u.get("host") and s.lower().replace("www.", "") == u["host"].lower().replace("www.", ""):
        return "标签写成了网站名"
    if chars(s) > 10:
        return "标签超过 8 字"
    if CODE.search(s) or VAGUE.search(s):
        return f"标签里有内部叫法「{(CODE.search(s) or VAGUE.search(s)).group(0)}」"
    return ""


# ---------------------------------------------------------------- 1. extract + verify

def prefix_for(pk, turns=None):
    a, b = span_dates(pk)
    return fill(T.PREFIX, transcript=PK.transcript(pk, turns), materials=PK.materials_index(pk), start=a, end=b)


def extract(pk, costs):
    pre = prefix_for(pk)
    with ThreadPoolExecutor(3) as ex:
        fa = ex.submit(llm.call_json, pre + T.ASKS_TASK, None, "extract-asks", 1, costs)
        fc = ex.submit(llm.call_json, pre + fill(T.STATE_TASK, what="决定、待定事项、数字", rules=T.CORE_RULES, json=T.CORE_JSON), None, "extract-core", 1, costs)
        ft = ex.submit(llm.call_json, pre + fill(T.STATE_TASK, what="产出、带日期的待办、清单", rules=T.THINGS_RULES, json=T.THINGS_JSON), None, "extract-things", 1, costs)
        a, c, t = fa.result(), fc.result(), ft.result()
    raw = {"asks": a.get("asks") or []}
    for k in ("decisions", "pending", "numbers", "bluf_hint", "decided_hint", "arc"):
        raw[k] = c.get(k)
    for k in ("outputs", "dated", "checklists"):
        raw[k] = t.get(k) or []
    return raw


def _ev(pk, turn, quote):
    return O.verify_evidence({"turn": turn, "quote": quote}, pk["texts"], pk["through"])


def quote_spot(pk, n, quote):
    """Which part of turn n holds the quote: 'forms', 'answer' (the AI to the user) or 'user' (the user's message, or a
    sub-session's report / a subagent prompt on non-user turns)."""
    t = next((t for t in pk["turns"] if t["n"] == n), None)
    if not t:
        return ""
    q = O._norm(quote)
    for part, text in (("forms", "\n".join(f["q"] + "\n" + f["a"] for f in t["forms"])), ("answer", t["answer"]), ("user", t["user"])):
        if q and q in O._norm(text):
            return part
    return "fuzzy"


VOLATILE = ("ev", "ok", "ref_ok", "why_bad", "owner_fixed", "state_ev", "dropped_ok", "_d", "ev_from")


def todo_kind(p):
    """拍板 / 答复 / 确认 / 去办. A "…了吗？" is a check whatever the model called it; an action without a question mark
    is something to go and do."""
    k = str(p.get("kind") or "").strip()
    q = str(p.get("q") or p.get("text") or "").strip()
    if CHECKQ.search(q):
        return "确认"
    if k in TODO_KINDS:
        return k
    if not re.search(r"[？?]$", q):
        return "去办"
    return "拍板" if p.get("rec") or as_list(p.get("options")) else "答复"


def strip_volatile(raw):
    """The raw ledger without anything verify() computes (so it can be re-verified or shown to the model)."""
    def cl(x):
        return {k: v for k, v in x.items() if k not in VOLATILE} if isinstance(x, dict) else x
    out = {k: v for k, v in raw.items() if k != "verify"}
    out["asks"] = [cl(a) | {"facts": [cl(f) for f in a.get("facts") or []]} for a in raw.get("asks") or [] if isinstance(a, dict)]
    for k in ("decisions", "pending", "numbers", "outputs", "dated", "runs"):
        out[k] = [cl(x) for x in raw.get(k) or [] if isinstance(x, dict)]
    out["checklists"] = [cl(k) | {"items": [cl(i) for i in k.get("items") or [] if isinstance(i, dict)]} for k in raw.get("checklists") or [] if isinstance(k, dict)]
    return out


def verify(pk, led):
    """Attach verified evidence to every fact; unverified facts are marked and never reach the page. Ownership rules
    in code: an ask / a user decision must rest on the user's own words; "等你决定的" may only hold questions the AI put
    to the user (a question inside a sub-session's report is addressed to the main AI); a "放弃了" needs its own quote."""
    led = strip_volatile(led)
    stats = {"verified": 0, "unverified": 0, "moved": 0, "owner_fixed": 0, "dropped_cleared": 0}
    users = {t["n"] for t in pk["turns"] if t["from"] == "user" or t["forms"]}
    frm = {t["n"]: t["from"] for t in pk["turns"]}
    files = {f["id"]: f for f in pk["files"]}

    def check(x, turn_key="turn"):
        e = _ev(pk, x.get(turn_key), x.get("quote"))
        x["ev"] = e
        ok = e.get("status") == "verified"
        stats["verified" if ok else "unverified"] += 1
        stats["moved"] += bool(e.get("moved_from"))
        return ok

    for a in led["asks"]:
        a["ok"] = check(a, "ask_turn")
        if a["ok"] and a["ev"]["turn"] not in users:
            a["ok"] = False
            a["why_bad"] = "ask quote is not from the user's own turn"
        for f in a.get("facts") or []:
            f["ok"] = check(f)
            f["state"] = "被取代" if str(f.get("state") or "") == "被取代" else "有效"
        a["use"] = [u for u in (norm_use(x) for x in as_list(a.get("use"))) if ref_ok(pk, u["ref"])]
    for d in led.get("decisions") or []:
        d["ok"] = check(d)
        if d["ok"] and d["ev"]["turn"] not in users:
            d["ok"] = False
            d["why_bad"] = "decision quote is not from the user's own turn"
        if d.get("dropped"):
            e = _ev(pk, d.get("dropped_turn") or d.get("turn"), d.get("dropped_quote"))
            d["dropped_ok"] = e.get("status") == "verified"
            stats["dropped_cleared"] += not d["dropped_ok"]
    for p in led.get("pending") or []:
        p["ok"] = check(p)
        if p["ok"] and p.get("owner") == "你" and frm.get(p["ev"]["turn"]) != "user" \
                and quote_spot(pk, p["ev"]["turn"], p["ev"]["quote"]) == "user":
            p["owner"] = "AI"
            p["owner_fixed"] = "asked inside a sub-session report, never put to the user"
            stats["owner_fixed"] += 1
        p["kind"] = todo_kind(p)
    for o in led.get("outputs") or []:
        o["ok"] = check(o)
        o["ref_ok"] = ref_ok(pk, o.get("ref"))
        f = files.get(str(o.get("ref") or ""))
        if not o["ok"] and o["ref_ok"] and f and f.get("must"):   # a deliverable's existence is its own evidence
            o["ok"], o["ev"], o["ev_from"] = True, {"status": "verified", "turn": (f["turns"] or [1])[0], "quote": ""}, "deliverable"
    for n in led.get("numbers") or []:
        n["ok"] = check(n)
    for t in led.get("dated") or []:
        t["ok"] = check(t)
        d = parse_date(t.get("date"))
        t["_d"] = (["ASAP", "ASAP"] if d[0] == "ASAP" else [d[0].isoformat(), d[1].isoformat()]) if d else None
        t["ok"] = t["ok"] and bool(d)
    bg = {b["id"] for b in pk.get("bg") or []}
    for r in led.get("runs") or []:
        r["ok"] = check(r)
        r["status"] = r.get("status") if r.get("status") in RUN_STATUS else "不确定"
        if r.get("ref") and r["ref"] not in bg:
            r["ref"] = ""
    for i, k in enumerate(led.get("checklists") or []):
        k["id"] = k.get("id") or f"K{i + 1}"
        for j, it in enumerate(k.get("items") or []):
            it["id"] = f"{k['id']}.{j + 1}"
            it["status"] = norm_status(it.get("status"))
            it["ok"] = check(it) and it["status"] in CHECK_STATUS
        k["ok"] = sum(1 for it in k.get("items") or [] if it.get("ok")) >= 2
    led["verify"] = stats
    return led


def index(led):
    """ledger id -> (item, verified turn) for everything that passed verification."""
    ix = {}
    for a in led["asks"]:
        if a.get("ok"):
            ix[a["id"]] = (a, a["ev"]["turn"])
            for f in a.get("facts") or []:
                if f.get("ok"):
                    ix[f["id"]] = (f, f["ev"]["turn"])
    for k in ("decisions", "pending", "outputs", "numbers", "dated", "runs"):
        for x in led.get(k) or []:
            if x.get("ok") and (k != "outputs" or x.get("ref_ok")):
                ix[x["id"]] = (x, x["ev"]["turn"])
    for k in led.get("checklists") or []:
        if k.get("ok"):
            its = [it for it in k.get("items") or [] if it.get("ok")]
            ix[k["id"]] = (k, min(it["ev"]["turn"] for it in its))
            for it in its:
                ix[it["id"]] = (it, it["ev"]["turn"])
    return ix


def ask_kind(led, aid):
    a = next((a for a in led["asks"] if a.get("id") == aid), None)
    return (a or {}).get("kind", "")


# ---------------------------------------------------------------- ledger checks (fed to the state audit)

TIME_RX = re.compile(r"\d{1,2}:\d{2}|\b[AP]M\b|周[一二三四五六日天]|星期|\d+月\d+日", re.I)
SLASH = re.compile(r"(?<![\d.])(\d{1,2})/(\d{1,2})(?![\d.])")
COUNTY = re.compile(r"读者|人|位|票|评审|选|题|次|项|个|通过|胜|局|场|分|份|条|本|张")


def timeish(v, ctx=""):
    """A date or a time of day, not a quantity. "12/12" is a date only without count context ("12/12 位读者选它" is a
    fraction)."""
    v = str(v or "")
    if TIME_RX.search(v):
        return True
    m = SLASH.search(v)
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    if not (1 <= a <= 12 and 1 <= b <= 31) or COUNTY.search(v + " " + str(ctx or "")):
        return False
    return True


TIMEISH = TIME_RX   # kept for callers that only need times of day
REASONY = re.compile(r"^(因为|由于|目前|现在|机票在涨|价格在涨|还能省|如果|可能)")


def _vis_fields():
    """Ledger fields that code prints on the page verbatim (so internal codes must never be in them)."""
    return (("decisions", ("text", "why", "dropped")), ("pending", ("q", "rec", "why", "how", "say")),
            ("numbers", ("quantity", "scope", "includes", "vs")), ("outputs", ("label", "how")), ("dated", ("what",)),
            ("runs", ("what", "done_when")))


def ledger_lint(pk, led):
    core, things = [], []
    key_decs = {d["id"] for d in led.get("decisions") or [] if d.get("ok") and d.get("state") != "被取代" and (d.get("weight") != "过程" or d.get("dropped_ok"))}
    for p in led.get("pending") or []:
        if not p.get("ok") or p.get("owner") != "你" or p.get("state") != "仍有效":
            continue
        q, rec = str(p.get("q") or p.get("text") or "").strip(), str(p.get("rec") or "").strip()
        kind = p.get("kind") or todo_kind(p)
        opts = [o for o in as_list(p.get("options")) if isinstance(o, dict) and o.get("opt") and o.get("cost")]
        if kind in ("拍板", "答复", "确认") and not re.search(r"[？?]$", q):
            core.append(f"{p['id']} 的 q 要写成问句（以“？”结尾）：{q[:30]}")
        if kind == "拍板" and CHECKQ.search(q):
            core.append(f"{p['id']}「{q[:24]}」是问“办好了没有”，不是要你选：kind 写确认")
        m = BARE_NOS.search(f"{rec} {p.get('say', '')} {p.get('how', '')}") or ITEM_NO.search(f"{rec} {p.get('say', '')} {p.get('how', '')}")
        if m:
            core.append(f"{p['id']} 用编号指事项「{m.group(0)}」（页面有自己的编号，读者对不上）：写出是哪几件事的名字")
        if kind not in ("拍板", "答复"):
            continue
        if re.search(r"没有建议|无建议|暂无建议|没有推荐|没法建议", rec):
            core.append(f"{p['id']} 不能写“没有建议”：写一个具体动作，或者 rec 留空、列 2–3 个选项和各自的代价")
        elif kind == "拍板" and not rec and len(opts) < 2:
            core.append(f"{p['id']} 既没有建议（rec），也没有 2–3 个带代价的选项（options）")
        elif rec and (rec == str(p.get("why") or "").strip() or REASONY.match(rec)):
            core.append(f"{p['id']} 的 rec 写成了理由或背景：「{rec[:24]}」，改成一个具体动作（动词开头）")
    nums_ok = [n for n in led.get("numbers") or [] if n.get("ok")]
    ids = {n["id"] for n in led.get("numbers") or []}
    by_q = {}
    for n in nums_ok:
        if n.get("status") == "当前":   # the same quantity in the same scope (每人 vs 两人合计 are two scopes of one budget)
            by_q.setdefault((qkey(n.get("quantity")), norm_q(n.get("scope"))), []).append(n)
    for (q, _), ns in by_q.items():
        if q and len(ns) > 1:
            core.append(f"同一个量「{ns[0].get('quantity')}」有 {len(ns)} 个当前值（{'、'.join(n['id'] + ' ' + str(n.get('quantity')) + '=' + str(n.get('value')) for n in ns)}）：只留最后一个为当前，其余标被取代并写 replaced_by；口径不同（含税 / 不含税）写进 scope 或 includes")
    keys = [n for n in nums_ok if n.get("key") in (True, "true")]
    if len(keys) > KEYNUM_MAX:
        core.append(f"key=true 的数字有 {len(keys)} 个，最多 {KEYNUM_MAX} 个：只留你回来最想先看到的最终数字")
    for n in keys:
        v, ctx = str(n.get("value") or ""), f"{n.get('quantity', '')} {n.get('scope', '')}"
        if n.get("status") != "当前":
            core.append(f"{n['id']} 是被取代的旧值，不能 key=true")
        if timeish(v, ctx) or not re.search(r"\d", v):
            core.append(f"{n['id']}「{v}」是日期或时刻，不是数字：key=false，日期放进带日期的待办")
        if not str(n.get("scope") or "").strip():
            core.append(f"{n['id']}（key）没写口径 scope（总额 / 每人 / 两人合计 / 日均 / 每轮 …）")
        if not key_eligible(n, key_decs):
            core.append(f"{n['id']}「{n.get('quantity', '')} {v}」（key）不是你要 AI 算、估、查、比的那个量的最终值（final）：key=false；只是解释某个决定的数字写进那条决定的理由")
        if TOTALISH.search(str(n.get("quantity") or "")) and not str(n.get("includes") or "").strip():
            core.append(f"{n['id']}「{n.get('quantity', '')}」是总数（key）：includes 写清算进了什么、没算什么（例如“含税；不含必须另买的 PC”）")
        if COUNTISH.search(str(n.get("quantity") or "")) and n.get("final") not in (True, "true"):
            core.append(f"{n['id']}「{n.get('quantity', '')} {v}」是东西的个数：除非你问的就是这个数，key=false")
        if n.get("status") == "当前" and not keynum_ok(n) and not timeish(v, ctx):
            core.append(f"{n['id']}「{v}」不是一个值：key 数字只写一个对象的一个量，对比拆成几条")
    for n in nums_ok:
        if n.get("status") == "被取代" and n.get("replaced_by") and n["replaced_by"] not in ids:
            core.append(f"{n['id']} 的 replaced_by={n['replaced_by']} 不存在")
    leak = re.compile(r"(?<![A-Za-z0-9])[LFONDB]\d+(?![\d.])")
    for k, fields in _vis_fields():
        for x in led.get(k) or []:
            if not x.get("ok") or (k == "pending" and (x.get("state") != "仍有效" or x.get("owner") != "你")):
                continue
            dest = things if k in ("outputs", "dated", "runs") else core
            for fld in fields:
                txt = str(x.get(fld) or "")
                m = leak.search(txt)
                if m and fld != "label":
                    dest.append(f"{x['id']} 的 {fld} 写了资料编号 {m.group(0)}：句子里写名称（文件名、页面名），编号只放 ref")
                m = CODE.search(txt) or VAGUE.search(txt) or INTERNAL.search(txt)
                if m and not (k == "outputs" and fld == "label"):
                    dest.append(f"{x['id']} 的 {fld} 有内部叫法「{m.group(0)}」：说人话（版本号写成是哪一版、哪种做法）")
                if pk.get("lang") == "en":
                    leak_reason = I18N.leak_reason(txt, "en")
                    if leak_reason:
                        dest.append(f"{x['id']} 的 {fld} 含{leak_reason}：reader-visible text must be rewritten in English")
    for k in led.get("checklists") or []:
        for it in k.get("items") or []:
            m = it.get("ok") and (CODE.search(f"{it.get('item', '')} {it.get('note', '')}") or INTERNAL.search(f"{it.get('item', '')} {it.get('note', '')}"))
            if m:
                things.append(f"{it['id']} 有内部叫法「{m.group(0)}」：说人话")
    old_vals = {}
    for n in led.get("numbers") or []:
        if n.get("ok") and n.get("status") == "被取代":
            for v in nums(n.get("value")):
                if len(re.sub(r"\D", "", v)) >= 3:
                    old_vals[v] = n
    for k, fields in (("pending", ("q", "rec", "why", "how", "say")), ("decisions", ("text", "why")), ("dated", ("what",))):
        for x in led.get(k) or []:
            if x.get("ok") and (k != "pending" or x.get("state") == "仍有效"):
                for fld in fields:
                    m = REL_TIME.search(str(x.get(fld) or ""))
                    if m:
                        (things if k == "dated" else core).append(f"{x['id']} 的 {fld} 写了相对时间「{m.group(0)}」：页面之后很多天才会被打开，写具体日期")
    asks_t = [(a["id"], norm_q(a.get("ask")), norm_q(a.get("quote"))) for a in led["asks"] if a.get("ok")]
    tops = []
    for d in led.get("decisions") or []:
        if not d.get("ok") or d.get("state") == "被取代":
            continue
        txt = f"{d.get('text', '')} {d.get('why', '')}"
        for v in set(nums(txt)):
            n = old_vals.get(v)
            if n and "→" not in txt and not re.search(r"原|曾|初估|改为|降到|涨到", txt):
                core.append(f"{d['id']} 的 why 写了旧值 {v}（{n.get('quantity', '')}，已被 {n.get('replaced_by') or '新值'} 取代）：换成当前值，或写成“旧 → 新（原因）”")
        t = norm_q(d.get("text"))
        tasky = re.match(r"(?:帮我|把|给|做|写|生成|导出|研究|查|整理|打开|建|加|装|换|改|画|列|出)", str(d.get("text") or "").strip()) \
            and not re.search(r"\d|只|不|每|按|用|别|先|后|最多|至少|以内|以上", str(d.get("text") or ""))
        hit = next((aid for aid, aq, qq in asks_t if t and tasky and not d.get("dropped_ok")
                    and max(bigram_sim(t, aq)[0] if aq else 0, bigram_sim(t, qq)[0] if qq else 0) >= 0.8), None)
        if hit:
            core.append(f"{d['id']}「{str(d.get('text', ''))[:24]}」几乎就是你的请求 {hit} 的原话：如果只是你要 AI 做的事，删掉这条；如果是你定下的规则、或在几个做法里选了一个，写清选了什么、放弃了什么")
        if d.get("weight") == "过程" and (d.get("dropped_ok") or METHOD.search(str(d.get("text") or ""))):
            core.append(f"{d['id']}「{str(d.get('text', ''))[:24]}」是在选做法、工具或实现方式：weight 写关键（过程只指 AI 怎么干活、怎么排版）")
        if d.get("top") in (True, "true"):
            tops.append(d["id"])
    cur = [d for d in led.get("decisions") or [] if d.get("ok") and d.get("state") != "被取代"]
    for d in cur:
        if not d.get("dropped_ok"):
            continue
        dn = norm_q(d.get("dropped"))
        hit = next((e for e in cur if e is not d and e["ev"]["turn"] > d["ev"]["turn"] and dn and bigram_sim(dn, norm_q(e.get("text")))[0] >= 0.6), None)
        if hit:
            core.append(f"{d['id']} 放弃了「{str(d.get('dropped'))[:20]}」，但后来的 {hit['id']}「{str(hit.get('text'))[:20]}」又采用了它：{d['id']} 改成被取代（superseded_by={hit['id']}），或把放弃项写清不是同一件事")
    undone = re.compile(r"未\s*push|没\s*push|未提交|没提交|还没做|没做完|未完成|待验证|还没验证|没测|未测|没跑|还没跑")
    pend_txt = [norm_q(f"{p.get('q', '')} {p.get('rec', '')} {p.get('how', '')}") for p in led.get("pending") or [] if p.get("ok")]
    for a in led["asks"]:
        if not a.get("ok") or a.get("status") == "被取代":
            continue
        for f in a.get("facts") or []:
            m = f.get("ok") and f.get("state") != "被取代" and undone.search(str(f.get("t") or ""))
            if m and not any(bigram_sim(norm_q(f.get("t")), q)[0] >= 0.35 for q in pend_txt):
                core.append(f"{f['id']}「{str(f.get('t'))[:30]}」说还有事没办完（{m.group(0)}），待定事项里没有：要有人办就加一条 pending（写清 owner），已经办了就不用管")
    if len(tops) > TOP_DEC_MAX:
        core.append(f"top=true 的决定有 {len(tops)} 条（{'、'.join(tops)}），最多 {TOP_DEC_MAX} 条：只留整段对话最重要的 2–3 条")
    for d in led.get("decisions") or []:
        if d.get("ok") and d.get("dropped") and not d.get("dropped_ok"):
            core.append(f"{d['id']} 的 dropped「{str(d.get('dropped'))[:20]}」找不到原文（dropped_quote 不是逐字原文）：给出原文，或者对话里没出现过这个备选就把 dropped 写空")
        if d.get("ok") and d.get("weight") not in ("关键", "过程"):
            core.append(f"{d['id']} 没写 weight（关键 / 过程）")
    refd = {str(o.get("ref") or "") for o in led.get("outputs") or [] if o.get("ok") and o.get("ref_ok")}
    for f in pk["files"]:
        if f.get("must") and f["id"] not in refd:
            things.append(f"交付物 {f['id']}（{f['display']}）没有对应的产出条目：加一条，label 写用途")
    files = {f["id"]: f for f in pk["files"]}
    labels = {}
    for o in led.get("outputs") or []:
        if not (o.get("ok") and o.get("ref_ok")):
            continue
        f = files.get(str(o.get("ref") or ""))
        if f and not f.get("must") and (f["is_dir"] or OUT.is_junk(f["path"], f["how"])):
            things.append(f"{o['id']}（{f['display']}）是{'早就存在的目录' if f['is_dir'] else 'AI 自己用的中间文件'}，不是给你的产出：删掉这条")
            continue
        b = bad_label(o.get("label"), pk, o.get("ref"))
        if b:
            things.append(f"{o['id']} 的 label「{o.get('label', '')}」{b}：写用途（≤8 字）")
        labels.setdefault(str(o.get("label") or "").strip(), []).append(o["id"])
    for lb, os_ in labels.items():
        if lb and len(os_) > 1:
            things.append(f"{'、'.join(os_)} 的 label 都是「{lb}」：改成能区分的用途")
    for t in led.get("dated") or []:
        if t.get("ev", {}).get("status") == "verified" and not t.get("_d"):
            things.append(f"{t['id']} 的 date「{t.get('date')}」不是 YYYY-MM-DD 或 YYYY-MM-DD..YYYY-MM-DD")
    for k in led.get("checklists") or []:
        for it in k.get("items") or []:
            if it.get("status") not in CHECK_STATUS:
                things.append(f"{it['id']}「{it.get('item', '')}」的 status「{it.get('status')}」不在固定词表里（{' / '.join(CHECK_STATUS)}）")
    runs = [r for r in led.get("runs") or [] if r.get("ok")]
    for r in runs:
        if r.get("status") == "在跑" and not str(r.get("done_when") or "").strip():
            things.append(f"{r['id']}「{r.get('what', '')}」在跑：done_when 写清怎么算做完、结果出在哪")
    covered = {r.get("ref") for r in led.get("runs") or []}
    for b in pk.get("bg") or []:
        if b["id"] not in covered and b.get("enabled") is not False:
            things.append(f"后台 {b['id']}「{b['name']}」没有对应的 runs 条目：写一条，status 写它最后是不是还在跑（在跑 / 已结束 / 不确定）")
    return core, things


LEDGER_HARD = ("内部叫法", "资料编号", "相对时间", "不能写“没有建议”", "写成了理由", "是问“办好了没有”", "includes 写清", "原话：如果只是", "是在选做法", "用编号指事项",
               "不是给你的产出", "要写成问句", "没有对应的 runs", "含中文", "含中文标点", "reader-visible text")


def asks_text(led):
    L = []
    for a in led["asks"]:
        if not a.get("ok"):
            continue
        L.append(f"{a['id']} #{a['ev']['turn']} [{a.get('kind', '')} · {a.get('status', '')}] 你问「{a.get('ask', '')}」")
        for f in a.get("facts") or []:
            if f.get("ok"):
                L.append(f"  {f['id']} [{f.get('kind', '')} #{f['ev']['turn']}{' · 已标被取代' if f.get('state') == '被取代' else ''}] {f.get('t', '')}")
    return "\n".join(L)


def apply_asks_audit(pk, raw, j):
    """Superseded marks from the asks audit, each needing its own verified later quote. -> counts"""
    asks = {a.get("id"): a for a in raw["asks"] if isinstance(a, dict)}
    facts = {f.get("id"): (a, f) for a in raw["asks"] if isinstance(a, dict) for f in a.get("facts") or [] if isinstance(f, dict)}
    n = {"facts": 0, "asks": 0, "status": 0, "unverified": 0}

    def ev_after(x, t0):
        e = _ev(pk, x.get("turn"), x.get("quote"))
        ok = e.get("status") == "verified" and (not t0 or e.get("turn", 0) >= t0)
        n["unverified"] += not ok
        return ok
    for x in as_list(j.get("facts")):
        if not isinstance(x, dict) or x.get("id") not in facts:
            continue
        a, f = facts[x["id"]]
        if ev_after(x, int(f.get("turn") or 0)):
            f["state"], f["by"] = "被取代", str(x.get("by") or "")
            f["why_changed"] = str(x.get("why") or "")
            n["facts"] += 1
    for x in as_list(j.get("asks")):
        a = asks.get((x or {}).get("id")) if isinstance(x, dict) else None
        if a and ev_after(x, int(a.get("ask_turn") or 0)):
            a["status"], a["now"] = "被取代", str(x.get("now") or a.get("now") or "")
            n["asks"] += 1
    for x in as_list(j.get("status")):
        a = asks.get((x or {}).get("id")) if isinstance(x, dict) else None
        if a and x.get("status") in ("已完成", "进行中", "没做", "被取代") and ev_after(x, int(a.get("ask_turn") or 0)):
            a["status"] = x["status"]
            n["status"] += 1
    return n


def audit_state(pk, raw, costs, model=None):
    """Second look at the ledger: three parallel calls (decisions / open items / numbers; outputs / dated / checklists /
    background runs; superseded facts and asks), the deterministic ledger issues as must-fix items; then a targeted
    fix of whatever hard ledger issue is left."""
    raw = strip_volatile(raw)
    led = verify(pk, raw)
    core_iss, things_iss = ledger_lint(pk, led)
    pre = prefix_for(pk)
    prev_c = {k: raw.get(k) or [] for k in ("decisions", "pending", "numbers")}
    prev_t = {k: raw.get(k) or [] for k in ("outputs", "dated", "checklists", "runs")}
    pc = pre + fill(T.STATE_AUDIT_TASK, what="决定、待定事项、数字", state=json.dumps(prev_c, ensure_ascii=False, indent=0),
                    issues="\n".join(f"- {i}" for i in core_iss) or "（无）", rules=T.CORE_RULES, special=T.CORE_SPECIAL, json=T.CORE_JSON)
    pt = pre + fill(T.STATE_AUDIT_TASK, what="产出、带日期的待办、清单、后台", state=json.dumps(prev_t, ensure_ascii=False, indent=0),
                    issues="\n".join(f"- {i}" for i in things_iss) or "（无）", rules=T.THINGS_RULES, special=T.THINGS_SPECIAL, json=T.THINGS_JSON)
    pa = pre + fill(T.ASKS_AUDIT_TASK, asks=asks_text(led))
    with ThreadPoolExecutor(3) as ex:
        fc = ex.submit(llm.call_json, pc, model, "audit-core", 1, costs)
        ft = ex.submit(llm.call_json, pt, model, "audit-things", 1, costs)
        fa = ex.submit(llm.call_json, pa, model, "audit-asks", 1, costs)
        c, t, aa = fc.result(), ft.result(), fa.result()
    new = dict(raw)
    for k in ("decisions", "pending", "numbers"):
        new[k] = c.get(k) or raw.get(k) or []
    for k in ("outputs", "dated", "checklists", "runs"):
        new[k] = t.get(k) if isinstance(t.get(k), list) else raw.get(k) or []
    for k in ("bluf_hint", "decided_hint", "arc"):
        if c.get(k):
            new[k] = c[k]
    na = apply_asks_audit(pk, new, aa)
    new, nf = fix_ledger(pk, new, costs, model)
    return new, {"core_issues": len(core_iss), "things_issues": len(things_iss), "asks_audit": na, "ledger_fix": nf}


def todo_candidates(led):
    """[(id, label, text)]: every open task you own, from the three places the ledger keeps them."""
    out = []
    for p in led.get("pending") or []:
        if p.get("ok") and p.get("owner") == "你" and p.get("state") == "仍有效":
            out.append((p["id"], f"待定 · {p.get('kind', '')}", str(p.get("q") or p.get("text") or "")))
    for t in led.get("dated") or []:
        if t.get("ok") and t.get("status") not in ("已办", "不用办") and t.get("owner") != "AI":
            out.append((t["id"], f"日期 {t['_d'][0]}", str(t.get("what") or "")))
    for k in led.get("checklists") or []:
        if not k.get("ok"):
            continue
        for it in k.get("items") or []:
            if it.get("ok") and it.get("status") not in DONE_STATUS and it.get("owner") != "AI":
                out.append((it["id"], f"清单「{k.get('title', '')}」 · {it.get('status', '')}", str(it.get("item") or "") + (f"（{it['note']}）" if it.get("note") else "")))
    return out


def merge_todos(pk, raw, costs, model=None):
    """One small call (no transcript): which open tasks, written in different places and words, are the same task.
    The groups are kept in the ledger (todo_merge); code merges them, a checklist line staying the home of its task."""
    led = verify(pk, raw)
    c = todo_candidates(led)
    if len(c) < 2:
        raw["todo_merge"] = []
        return raw, {"candidates": len(c), "groups": 0}
    tabs = "；".join(f"{k['id']}「{k.get('title', '')}」" for k in led.get("checklists") or [] if k.get("ok"))
    j = llm.call_json(fill(T.TODO_MERGE_TASK, items=(f"清单：{tabs}\n" if tabs else "") + "\n".join(f"{i} [{lab}] {t}" for i, lab, t in c)),
                      model, "merge-todos", 1, costs)
    ids = {i for i, _, _ in c}
    groups, used = [], set()
    for g in as_list(j.get("groups")):
        if not isinstance(g, dict):
            continue
        members = [x for x in [str(g.get("keep") or "")] + id_list(g.get("same")) if x in ids and x not in used]
        members = list(dict.fromkeys(members))
        if len(members) < 2:
            continue
        rows = [x for x in members if x.startswith("K")]
        keep = rows[0] if rows else members[0]   # a checklist line is the home of its task
        groups.append([keep] + [x for x in members if x != keep])
        used |= set(members)
    raw["todo_merge"] = groups
    chk_ids = {str(k.get("id")) for k in led.get("checklists") or [] if k.get("ok")}
    raw["todo_join"] = {str(x.get("id")): str(x.get("to")) for x in as_list(j.get("join")) if isinstance(x, dict)
                        and str(x.get("id")) in ids and not str(x.get("id")).startswith("K") and str(x.get("to")) in chk_ids and str(x.get("id")) not in used}
    raw["todo_parts"] = {str(x.get("of")): [i for i in id_list(x.get("items")) if i in ids and i != str(x.get("of"))]
                         for x in as_list(j.get("parts")) if isinstance(x, dict) and str(x.get("of")) in ids}
    raw["todo_parts"] = {k: v for k, v in raw["todo_parts"].items() if v}
    return raw, {"candidates": len(c), "groups": len(groups), "merged": sum(len(g) - 1 for g in groups), "joined": len(raw["todo_join"])}


LEDGER_SECTIONS = {"D": "decisions", "P": "pending", "N": "numbers", "O": "outputs", "T": "dated", "R": "runs"}


def fix_ledger(pk, raw, costs, model=None):
    """Targeted repair of the ledger items that still break a hard rule (internal codes in text the page prints verbatim,
    a total without what it includes, a check filed as a choice …): only those items go to the model."""
    led = verify(pk, raw)
    core, things = ledger_lint(pk, led)
    hard = [i for i in core + things if any(h in i for h in LEDGER_HARD)]
    by_id = {}
    for i in hard:
        m = re.match(r"(?:交付物 |后台 )?([DPNOTRBF]\d+|K\d+\.\d+)", i)
        if m:
            by_id.setdefault(m.group(1), []).append(i)
    items, missing_runs = [], []
    for iid, iss in by_id.items():
        if iid[0] in ("B", "F"):
            missing_runs += iss
            continue
        if iid.startswith("K"):
            k = next((k for k in raw.get("checklists") or [] if iid.startswith(str(k.get("id")) + ".")), None)
            if k:
                items.append({"section": "checklists", **{x: v for x, v in k.items() if x not in VOLATILE}})
            continue
        sec = LEDGER_SECTIONS.get(iid[0])
        x = next((x for x in raw.get(sec) or [] if x.get("id") == iid), None) if sec else None
        if x:
            items.append({"section": sec, **{k: v for k, v in x.items() if k not in VOLATILE}})
    if not items and not missing_runs:
        return raw, {"issues": len(hard), "items": 0}
    p = fill(T.FIX_LEDGER_TASK, ledger=ledger_text(led, pk), items=json.dumps(items, ensure_ascii=False, indent=0),
             issues="\n".join(f"- {i}" for i in hard), rules=T.CORE_RULES + "\n" + T.THINGS_RULES, materials=PK.materials_index(pk) if missing_runs else "（略）")
    j = llm.call_json(p, model, "fix-ledger", 1, costs)
    n = 0
    for it in as_list(j.get("items")):
        if not isinstance(it, dict) or not it.get("id"):
            continue
        sec = it.pop("section", None) or ("checklists" if str(it["id"]).startswith("K") else LEDGER_SECTIONS.get(str(it["id"])[0]))
        if sec not in ("decisions", "pending", "numbers", "outputs", "dated", "runs", "checklists"):
            continue
        lst = raw.setdefault(sec, [])
        if it.get("delete"):
            raw[sec] = [x for x in lst if x.get("id") != it["id"]]
        elif any(x.get("id") == it["id"] for x in lst):
            raw[sec] = [it if x.get("id") == it["id"] else x for x in lst]
        else:
            lst.append(it)
        n += 1
    return raw, {"issues": len(hard), "items": len(items), "changed": n}


# ---------------------------------------------------------------- the ledger as the writer sees it

def ledger_text(led, pk):
    L = ["【问题台账】（A = 你问过的问题；facts 的 w=3 最重要；kind=答案 的是研究 / 对比类问题的核心答案；标了“已被取代”的是旧事实，不能写成现在的结果）"]
    for a in led["asks"]:
        if not a.get("ok"):
            continue
        L.append(f"{a['id']} #{a['ev']['turn']} [{a.get('kind', '')}] 你问「{a.get('ask', '')}」（原话：{a.get('quote', '')}）状态：{a.get('status', '')}"
                 + (f" · 后来改成：{a['now']}" if a.get("status") == "被取代" and a.get("now") else "")
                 + (f" · 可用：{'、'.join(u['ref'] + '=' + u['label'] for u in a['use'])}" if a.get("use") else ""))
        for f in a.get("facts") or []:
            if f.get("ok"):
                old = f" · 已被取代{(' → ' + str(f['by'])) if f.get('by') else ''}" if f.get("state") == "被取代" else ""
                L.append(f"  {f['id']} [{f.get('kind', '')} w{f.get('w', 1)} #{f['ev']['turn']}{old}] {f.get('t', '')}")
    L.append("【决定】（程序排版：关键的可见、top 的排最前；过程性的和被取代的折叠）")
    for d in led.get("decisions") or []:
        if d.get("ok"):
            L.append(f"{d['id']} [{d.get('state', '')} · {d.get('weight', '')}{' · top' if d.get('top') in (True, 'true') else ''} · {d.get('how', '')} #{d['ev']['turn']}] {d.get('text', '')} | 为什么：{d.get('why', '')}"
                     + (f" | 放弃：{d.get('dropped', '')}" if d.get("dropped_ok") else "") + (f" | 被 {d['superseded_by']} 取代" if d.get("superseded_by") else ""))
    L.append("【待定事项】（程序排进“要你做的”：owner=你、仍有效 的）")
    for p in led.get("pending") or []:
        if p.get("ok"):
            L.append(f"{p['id']} [{p.get('kind', '')} · {p.get('owner', '')} · {p.get('state', '')} #{p['ev']['turn']}] {p.get('q') or p.get('text', '')}"
                     + (f" | 建议：{p['rec']}" if p.get("rec") else "") + (f" | {p['why']}" if p.get("why") else ""))
    if any(r.get("ok") for r in led.get("runs") or []):
        L.append("【后台】（程序排进“现在”：status=在跑 / 不确定 的）")
        bg = {b["id"]: b for b in pk.get("bg") or []}
        for r in led.get("runs") or []:
            if r.get("ok"):
                b = bg.get(r.get("ref") or "")
                L.append(f"{r['id']} [{r.get('status', '')} #{r['ev']['turn']}] {r.get('what', '')} | 做完的标志：{r.get('done_when', '')}"
                         + (f" | {'另开的 session' if b['kind'] == 'session' else '定时任务'}「{b['name']}」{(' ' + b['sched']) if b.get('sched') else ''}" if b else ""))
    L.append("【产出】（程序排版：用途标签 + 路径 / 链接）")
    for o in led.get("outputs") or []:
        if o.get("ok") and o.get("ref_ok"):
            L.append(f"{o['id']} [{o.get('state', '')}{' · top' if o.get('top') in (True, 'true') else ''} #{o['ev']['turn']}] {o.get('label', '')}：{ref_label(pk, o.get('ref'))} | {o.get('how', '')}")
    L.append("【数字】（key=true 的当前值由程序放在首屏）")
    for n in led.get("numbers") or []:
        if n.get("ok"):
            L.append(f"{n['id']} [#{n['ev']['turn']} · {n.get('status', '')}{' · key' if n.get('key') in (True, 'true') else ''}{' · final' if n.get('final') in (True, 'true') else ''}] {n.get('quantity', '')}（{n.get('scope', '')}）= {n.get('value', '')}"
                     + (f" | 算进：{n['includes']}" if n.get("includes") else "") + (f" | 对比：{n['vs']}" if n.get("vs") else "")
                     + (f" | 被 {n['replaced_by']} 取代：{n.get('why_changed', '')}" if n.get("replaced_by") else "") + (f" | 影响 {n['for']}" if n.get("for") else ""))
    L.append("【日期】（程序排进“要你做的”）")
    for t in led.get("dated") or []:
        if t.get("ok"):
            L.append(f"{t['id']} {t['_d'][0]}{'..' + t['_d'][1] if t['_d'][1] != t['_d'][0] else ''} [{t.get('status', '')} · {t.get('owner', '')}] {t.get('what', '')}")
    L.append("【清单】（程序排进“要你做的”）")
    for k in led.get("checklists") or []:
        if k.get("ok"):
            L.append(f"{k['id']} {k.get('title', '')}：" + "；".join(f"{it['id']} {it.get('item', '')}={it.get('status', '')}" for it in k["items"] if it.get("ok")))
    for k, lab in (("bluf_hint", "一句话（草稿）"), ("decided_hint", "最重要的决定（草稿）"), ("arc", "对话地图（草稿）")):
        if led.get(k):
            L.append(f"【{lab}】{led[k]}")
    return "\n".join(L)


# ---------------------------------------------------------------- deterministic blocks (from the ledger)

CIRC = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳㉑㉒㉓㉔㉕㉖㉗㉘㉙㉚"
CIRC_A = "ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩ"


def auto_label(f, lang="zh"):
    """Fallback label for a deliverable the ledger missed: the file or folder name without dates and extension."""
    n = Path(f["display"]).name
    n = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", n)
    n = re.sub(r"[-_ ]?\d{4}-\d{2}-\d{2}|[-_ ]?v\d+(?:\.\d+)?", "", n).strip(" -_")
    return (n[:18] or I18N.tr(lang, "file")) if not f["is_dir"] else ((n[:14] + " ") if n[:14] else "") + I18N.tr(lang, "directory")


def bigram_sim(a, b):
    """(overlap / shorter, overlap / longer) of character bigrams."""
    A = {a[i:i + 2] for i in range(len(a) - 1)}
    B_ = {b[i:i + 2] for i in range(len(b) - 1)}
    o = len(A & B_)
    return o / max(1, min(len(A), len(B_))), o / max(1, max(len(A), len(B_)))


def keynum_ok(n):
    v = str(n.get("value") or "")
    ctx = f"{n.get('quantity', '')} {n.get('scope', '')}"
    return bool(n.get("ok") and n.get("status") == "当前" and re.search(r"\d", v) and not timeish(v, ctx)
                and len(re.findall(r"\d[\d,.]*", v)) <= 2 and not re.search(r"\bvs\b|对比|比较", v, re.I))


TOTALISH = re.compile(r"总|合计|一共|整套|全部|预算|累计")
# numbers about the machinery, not about what you asked for: versions, sizes, token counts, run times
SECONDARY = re.compile(r"版本|大小|体积|token|日志|上下文|占用|耗时|用时|行数|字数", re.I)
VERSIONISH = re.compile(r"^\s*v?\d+\.\d+\.\d+")
COUNTISH = re.compile(r"(?:个数|总数|数量|条数|篇数|个|条|篇|项|次)$")


def qkey(q):
    """A quantity with its wording noise removed, so "整套总价" and "整套含税总价" are the same quantity."""
    return re.sub(r"含税|税后|税前|未税|不含税|大约|约|最终|最新|当前|总|合计|价格?|金额|费用|的|·|\s", "", str(q or "")).lower()


def key_eligible(n, key_decs):
    """A first-screen number is the final value of something you asked for; a number that only explains a decision
    already made belongs with that decision."""
    return n.get("final") in (True, "true")


ID_AFTER_VERB = re.compile(r"(打开|见|用|看|在|跑|编辑|改|查看|参考|放在|存到|写进|发送|导出|复制)\s*([LFO]\d+)(?![\d.])")


YOU = re.compile(r"用户(?=说|要|认为|觉得|希望|没|不|想|只|最|在|选|定|已|的话|自己|本人|表示|提到|决定|同意|否|答|问|反馈|给|让|跳过|喜欢|偏好|更|也|还|对|把|用|会|可以|明确)")


def deref(text, pk, led):
    """Material / output ids that leaked into a sentence ("打开 F13") become the names they stand for; "用户…" becomes "你…"."""
    text = YOU.sub("你", str(text)) if text and "用户" in str(text) else text
    if not text or not re.search(r"[LFO]\d", str(text)):
        return text
    outs = {o.get("id"): o for o in led.get("outputs") or []}

    def name(i):
        if i.startswith("F"):
            f = next((f for f in pk["files"] if f["id"] == i), None)
            return Path(f["display"]).name if f else None
        if i.startswith("L"):
            l = next((l for l in pk["links"] if l["id"] == i), None)
            return l["title"] if l else None
        o = outs.get(i)
        return o.get("label") if o else None
    return ID_AFTER_VERB.sub(lambda m: m.group(1) + " " + (name(m.group(2)) or m.group(2)), str(text))


def blocks(pk, led, pick=None):
    B = {}
    dr = lambda t: deref(t, pk, led)
    nums = [n for n in led.get("numbers") or [] if n.get("ok")]
    byid = {n["id"]: n for n in nums}

    # decisions first: key numbers and to-dos refer to them
    decs = sorted([d for d in led.get("decisions") or [] if d.get("ok")], key=lambda d: d["ev"]["turn"])
    live = [d for d in decs if d.get("state") != "被取代"]
    key_d = [d for d in live if d.get("weight") != "过程" or d.get("dropped_ok")]   # a choice between alternatives is never "过程"
    minor = [d for d in live if d not in key_d]
    old = [d for d in decs if d.get("state") == "被取代"]
    rk = lambda d: int(d.get("rank")) if str(d.get("rank") or "").strip().isdigit() else 99
    tops = [d for d in key_d if d.get("top") in (True, "true")][:TOP_DEC_MAX]
    rest = sorted([d for d in key_d if d not in tops], key=lambda d: (rk(d), d["ev"]["turn"]))
    vis = sorted(rest[:max(0, DEC_MAX - len(tops))], key=lambda d: d["ev"]["turn"])
    more = sorted(rest[max(0, DEC_MAX - len(tops)):], key=lambda d: d["ev"]["turn"])
    order = tops + vis + more
    lab = {}
    for i, d in enumerate(order):
        lab[d["id"]] = CIRC[i] if i < len(CIRC) else f"({i + 1})"
    for i, d in enumerate(minor + old):
        lab[d["id"]] = CIRC_A[i] if i < len(CIRC_A) else f"({chr(97 + i % 26)})"
    mk = lambda d, where: {"id": d["id"], "no": lab[d["id"]], "text": dr(d.get("text", "")), "why": dr(d.get("why", "")),
                           "dropped": dr(d.get("dropped", "")) if d.get("dropped_ok") else "", "how": d.get("how", ""), "where": where,
                           "top": d in tops, "by": lab.get(d.get("superseded_by") or "", "") if d.get("state") == "被取代" else "",
                           "by_id": str(d.get("superseded_by") or "") if d.get("state") == "被取代" else "",
                           "turns": [d["ev"]["turn"]]}
    B["decisions"] = [mk(d, "key") for d in tops + vis]
    B["decisions_more"] = [mk(d, "more") for d in more]
    B["decisions_minor"] = [mk(d, "minor") for d in minor]
    B["decisions_old"] = [mk(d, "old") for d in old]
    B["dec_labels"] = lab
    key_decs = {d["id"] for d in key_d}

    def chain(n):
        prev, seen, frontier = [], {n["id"]}, [n["id"]]
        while frontier:
            cur = frontier.pop()
            for m in nums:
                if m["id"] not in seen and m.get("status") == "被取代" and m.get("replaced_by") == cur:
                    seen.add(m["id"])
                    prev.append(m)
                    frontier.append(m["id"])
        for m in nums:
            if m["id"] not in seen and m.get("status") == "被取代" and qkey(m.get("quantity")) == qkey(n.get("quantity")) and qkey(n.get("quantity")):
                seen.add(m["id"])
                prev.append(m)
        return sorted(prev, key=lambda m: m["ev"]["turn"])

    def elig(n):
        lb = f"{n.get('quantity', '')} {n.get('scope', '')} {n.get('includes', '')}"
        return keynum_ok(n) and key_eligible(n, key_decs) and not (CODE.search(lb) or VAGUE.search(lb) or INTERNAL.search(lb)) \
            and not SECONDARY.search(str(n.get("quantity") or "")) and not VERSIONISH.search(str(n.get("value") or "")) \
            and not re.search(r"tokens?\b|\b[KM]B\b", str(n.get("value") or ""), re.I)
    picked = [byid[i] for i in id_list(pick) if i in byid and elig(byid[i])]
    cand = picked or [n for n in nums if n.get("key") in (True, "true") and elig(n)]
    keys, seen_q = [], set()
    for n in cand:   # one card per quantity
        q = qkey(n.get("quantity"))
        if q and q in seen_q:
            continue
        seen_q.add(q)
        keys.append(n)
    keys = keys[:KEYNUM_MAX]
    vals = [norm_q(n.get("value")) for n in keys]
    asof = lambda v: v if parse_date(v) and parse_date(v)[0] != "ASAP" else ""
    B["keynums"] = [{"id": n["id"], "label": n.get("quantity", ""), "value": n.get("value", ""),
                     "scope": "" if str(n.get("scope") or "").strip() in ("单次", "一次", "无") or str(n.get("scope") or "").strip() in ("总额", "总计", "合计")
                     and re.search(r"\d\s*(?:首|个|条|篇|本|次|项|张|位|人)\s*$", str(n.get("value") or "")) else n.get("scope", ""),
                     "includes": dr(str(n.get("includes") or "").strip()),
                     "vs": "" if any(v and v in norm_q(n.get("vs")) for v in vals if v != norm_q(n.get("value"))) or not re.search(r"\d", str(n.get("vs") or ""))
                     else dr(str(n.get("vs") or "").strip()),
                     "as_of": asof(str(n.get("as_of") or "")),
                     "for": lab.get(str(n.get("for") or ""), ""), "for_id": str(n.get("for") or ""),
                     # chain() walks back from the current value (newest first); the card reads old → new
                     "hist": [{"id": m["id"], "value": m.get("value", ""), "why": m.get("why_changed", "")}
                              for m in sorted(reversed(chain(n)), key=lambda m: m["ev"]["turn"])
                              if norm_q(m.get("value")) and norm_q(m.get("value")) not in norm_q(f"{n.get('vs', '')} {n.get('includes', '')} {n.get('value', '')}")],
                     "turns": sorted({n["ev"]["turn"]} | {m["ev"]["turn"] for m in chain(n)})} for n in keys]

    B["todos"], B["todo_tables"], B["todos_ai"], B["todo_labels"] = [], [], [], {}

    bg = {b["id"]: b for b in pk.get("bg") or []}
    runs = []
    for r in led.get("runs") or []:
        if not r.get("ok") or r.get("status") == "已结束":
            continue
        b = bg.get(r.get("ref") or "")
        if b and b.get("enabled") is False:
            continue
        runs.append({"id": r["id"], "what": dr(r.get("what", "")), "done_when": dr(r.get("done_when", "")), "status": r.get("status", ""),
                     "kind": (b or {}).get("kind", ""), "name": (b or {}).get("name", ""), "ref": (b or {}).get("ref", ""),
                     "sched": (b or {}).get("sched", ""), "turns": [r["ev"]["turn"]]})
    for r in runs:
        r["done_when"] = I18N.join(
            (c for c in re.split(r"[；;]", r["done_when"])
             if c.strip() and not re.fullmatch(r"\s*(?:常驻服务|定时任务)?[，,]?\s*(?:没有|无)结束点\s*", c)),
            pk.get("lang"),
        ).strip("；， ;")
    B["unsure_runs"] = [r for r in runs if r["status"] == "不确定"]
    runs = [r for r in runs if r["status"] != "不确定"]
    B["runs"] = runs
    B["todos"], B["todo_tables"], B["todos_ai"], B["todo_labels"] = todo_list(pk, led, dr, B["unsure_runs"])

    files = {f["id"]: f for f in pk["files"]}
    keep_file = lambda f: f is None or f.get("must") or not (f["is_dir"] or OUT.is_junk(f["path"], f["how"]))
    outs, seen = [], set()
    for o in led.get("outputs") or []:
        if not (o.get("ok") and o.get("ref_ok")) or o.get("state") not in (None, "", "可用"):
            continue
        f = files.get(str(o.get("ref") or ""))
        if not keep_file(f):
            continue
        k = ref_key(pk, o.get("ref"))
        if k in seen:
            continue
        seen.add(k)
        lb = o.get("label", "") if not bad_label(o.get("label"), pk, o.get("ref")) else ""
        outs.append({"id": o["id"], "ref": o.get("ref"), "label": lb or (auto_label(f, pk.get("lang")) if f else ""), "kind": o.get("kind", ""), "how": dr(o.get("how", "")),
                     "top": o.get("top") in (True, "true"), "turns": [o["ev"]["turn"]], "auto": False})
    for f in pk["files"]:
        if f.get("must") and f["id"] not in seen:
            seen.add(f["id"])
            outs.append({"id": "X" + f["id"], "ref": f["id"], "label": auto_label(f, pk.get("lang")), "kind": "代码目录" if f["is_dir"] else "", "how": "",
                         "top": False, "turns": (f["turns"] or [])[:1], "auto": True})
    pick_o = {}
    for o in outs:
        u = use_of(pk, o["ref"])
        if not u or u["kind"] != "path":
            continue
        nm = Path(u["v"]).name.lower()
        prev = pick_o.get(nm)
        if prev is None or "/.copilot/session-state/" in use_of(pk, prev["ref"])["v"] and "/.copilot/session-state/" not in u["v"]:
            pick_o[nm] = o
    keep_ids = {id(o) for o in pick_o.values()}
    B["outputs"] = [o for o in outs if id(o) in keep_ids or (use_of(pk, o["ref"]) or {}).get("kind") != "path"]
    return B


def norm_todo(s):
    return re.sub(r"要不要|是否|需不需要|吗|呢|请|一下|先|再|[？?！!]", "", norm_q(s))


CJK = re.compile(r"[\u4e00-\u9fff]")
PLACEHOLDER = re.compile(r"(?<![A-Za-z0-9])[XxＸ]{1,3}(?![A-Za-z0-9])|某[个些天日处项]?|<[^>]+>|…|\.\.\.|＿|__|[：:]\s*$")


def cjk_share(a, b):
    """Share of the shorter text's Chinese characters that the longer one also has."""
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    cs = set(CJK.findall(s))
    return len(cs & set(CJK.findall(l))) / len(cs) if cs else 0.0


def same_todo(a, b):
    """Two to-do texts (already normalized) that name the same task: most of the shorter one's bigrams are in the
    longer, or (Chinese) nearly all of the shorter one's characters are ("挑第 5 天早茶酒楼" ~ "出发前挑一家第 5 天饮早茶的酒楼")."""
    if not a or not b:
        return False
    sh, lo = bigram_sim(a, b)
    if sh >= 0.62 and lo >= 0.28:
        return True
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    cs, cl = set(CJK.findall(s)), set(CJK.findall(l))
    share = len(cs & cl) / len(cs) if cs else 0
    return len(cs) >= 4 and share >= 0.85 or len(cs) >= 6 and len(cl) >= 1.5 * len(cs) and share >= 0.65


def todo_list(pk, led, dr, unsure=()):
    """The one "要你做的" list. Each open task you own appears once: a checklist line is the home of its task (a dated
    or open item naming the same task merges into that line, bringing its date, advice and say), the rest sit in
    groups: dated (by date), choices, things to go and do, checks. Same-task links come from the merge call
    (todo_merge, catches paraphrases) and then from text similarity. One numbering in display order, visible first.
    -> (open items, checklist tables, things the AI still owes, {ledger id: number})"""
    ai = []

    def rank(x):
        try:
            return int(x.get("rank") or 99)
        except (TypeError, ValueError):
            return 99

    def absorb(it, other):
        it["ids"] += [i for i in other["ids"] if i not in it["ids"]]
        it["turns"] = sorted(set(it["turns"]) | set(other["turns"]))
        it["_keys"] += other["_keys"]
        it["date"] = it["date"] or other["date"]
        for k in ("rec", "why", "how", "say", "note"):
            if other.get(k) and not it.get(k):
                it[k] = other[k]
        if not it.get("options") and other.get("options") and not it.get("rec"):
            it["options"] = other["options"]
        if other.get("use"):
            it["use"] = (it.get("use") or []) + [u for u in other["use"] if u not in (it.get("use") or [])]
        it["rank"] = min(it["rank"], other["rank"])
        if other["kind"] in ("拍板", "答复") and it["kind"] in ("去办", "确认"):
            it["kind"] = other["kind"]

    def find(text, pool, skip=None):   # the closest item naming the same task (not just the first that matches)
        t, best, top = norm_todo(text), None, 0.0
        for it in pool:
            if it is skip:
                continue
            for k in it["_keys"]:
                if same_todo(t, k):
                    sc = sum(bigram_sim(t, k)) + cjk_share(t, k)
                    if sc > top:
                        best, top = it, sc
        return best
    pend = []
    later = re.compile(r"不急|以后再|有空再|有空时|等.{0,12}(?:时|的时候|之后)再|暂不|可选|随时|觉得.{0,6}(?:慢|贵|需要)时|只是|不影响|可有可无|顺手|锦上添花")
    for p in sorted([p for p in led.get("pending") or [] if p.get("ok") and p.get("owner") == "你" and p.get("state") == "仍有效"],
                    key=lambda p: (rank(p), p["ev"]["turn"])):
        q = dr(p.get("q") or p.get("text", ""))
        rec = str(p.get("rec") or "").strip()
        rec = "" if re.search(r"没有建议|无建议|暂无建议|没有推荐", rec) else rec
        opts = [{"opt": o.get("opt", ""), "cost": o.get("cost", "")} for o in as_list(p.get("options")) if isinstance(o, dict) and o.get("opt")]
        say = str(p.get("say") or "").strip()
        if PLACEHOLDER.search(say):   # a sentence with blanks to fill in is not something you can send as is
            say = ""
        kind = p.get("kind") or todo_kind(p)
        pend.append({"id": p["id"], "ids": [p["id"]], "kind": kind, "text": q, "rec": dr(rec) if kind in ("拍板", "答复") else "",
                     "options": opts if kind == "拍板" and not rec else [], "why": dr(p.get("why", "")), "how": dr(p.get("how", "")),
                     "say": dr(say) if say and not re.search(r"<[^>]+>", say) else "", "date": None, "status": "", "note": "", "chk": "",
                     "rank": rank(p) + (50 if later.search(f"{rec} {p.get('why', '')}") else 0), "turns": [p["ev"]["turn"]], "_keys": [norm_todo(q)]})
    dated = []
    for t in sorted([t for t in led.get("dated") or [] if t.get("ok") and t.get("status") not in ("已办", "不用办")], key=lambda t: t["_d"][0]):
        what = dr(t.get("what", ""))
        if t.get("owner") == "AI":
            ai.append({"id": t["id"], "text": what, "turns": [t["ev"]["turn"]]})
            continue
        dated.append({"id": t["id"], "ids": [t["id"]], "kind": "去办", "text": what, "rec": "", "options": [], "why": "", "how": "", "say": "",
                      "date": list(t["_d"]), "status": "", "note": "", "chk": "", "rank": 50, "turns": [t["ev"]["turn"]], "_keys": [norm_todo(what)]})
    for r in unsure:   # "不确定还在不在跑": a check for you, unless an open task already names it
        t = I18N.tr(pk.get("lang"), "check_running", name=r["name"] or r["what"])
        it = {"id": r["id"], "ids": [r["id"]], "kind": "确认", "text": t, "rec": "", "options": [], "why": r["what"], "how": r["done_when"], "say": "",
              "date": None, "status": "", "note": "", "chk": "", "rank": 40, "turns": r["turns"], "_keys": [norm_todo(r["what"]), norm_todo(r.get("name"))],
              "use": [{"kind": "cmd", "v": r["ref"], "label": "ID"}] if r.get("ref") else []}
        pend.append(it)
    tables = []
    for k in led.get("checklists") or []:
        if not k.get("ok"):
            continue
        rows = []
        for x in k.get("items") or []:
            if not x.get("ok"):
                continue
            text = dr(x.get("item", ""))
            done = x["status"] in DONE_STATUS
            if not done and x.get("owner") == "AI":
                ai.append({"id": x["id"], "text": text, "turns": [x["ev"]["turn"]]})
                continue
            dl = parse_date(x.get("deadline"))
            dl = list(dl) if dl and dl[0] == "ASAP" else [dl[0].isoformat(), dl[1].isoformat()] if dl else None
            rows.append({"id": x["id"], "ids": [x["id"]], "kind": "确认" if x["status"] == "待查" and re.search(r"[？?]$", text) else "去办", "text": text,
                         "rec": "", "options": [], "why": "", "how": "", "say": "", "date": None if done else dl, "status": x["status"], "done": done,
                         "note": dr(x.get("note", "")), "chk": k["id"], "rank": 60, "turns": [x["ev"]["turn"]], "_keys": [norm_todo(text)]})
        if rows:
            tables.append({"id": k["id"], "title": k.get("title", ""), "rows": rows})
    for tb in list(tables):
        if len(tb["rows"]) < 3 and all(not r["done"] and r["status"] in ("未办", "") for r in tb["rows"]):
            tables.remove(tb)
            for r in tb["rows"]:
                r["chk"] = ""
                dated.append(r) if r["date"] else pend.append(r)
    rows_all = [r for tb in tables for r in tb["rows"]]
    # 1. same-task links from the merge call: everything folds into the group's first member (a checklist line if any)
    byid = {it["id"]: it for it in pend + dated + rows_all}
    gone = set()
    for g in led.get("todo_merge") or []:
        keep = byid.get(g[0]) if g else None
        if not keep or keep["id"] in gone:
            continue
        for x in g[1:]:
            o = byid.get(x)
            if o is None or o is keep or x in gone or o.get("done") or (o.get("chk") and keep.get("chk") and o["chk"] != keep["chk"]):
                continue
            if not keep.get("done"):
                if keep.get("kind") == "去办" and not keep.get("chk") and chars(o["text"]) > chars(keep["text"]):
                    keep["text"] = o["text"]
                absorb(keep, o)
            gone.add(x)
    pend = [it for it in pend if it["id"] not in gone]
    dated = [it for it in dated if it["id"] not in gone]
    for tb in tables:
        tb["rows"] = [r for r in tb["rows"] if r["id"] not in gone]
    byid = {it["id"]: it for it in pend + dated + [r for tb in tables for r in tb["rows"]]}
    for of, items_ in (led.get("todo_parts") or {}).items():   # the single items of an umbrella question sit under it
        um = byid.get(of)
        if not um or um.get("done"):
            continue
        for x in items_:
            o = byid.get(x)
            if o is None or o is um or x in gone or o.get("done") or o.get("chk"):
                continue
            um.setdefault("parts", []).append({"text": o["text"], "rec": o.get("rec") or o.get("how") or "", "turns": o["turns"]})
            um["ids"].append(x)
            um["turns"] = sorted(set(um["turns"]) | set(o["turns"]))
            um["rank"] = min(um["rank"], o["rank"])
            gone.add(x)
    pend = [it for it in pend if it["id"] not in gone]
    dated = [it for it in dated if it["id"] not in gone]
    for it in pend + dated:   # an open task the merge call put into a checklist becomes one more line (choices stay choices)
        tb = next((tb for tb in tables if tb["id"] == (led.get("todo_join") or {}).get(it["id"])), None) if it["kind"] in ("去办", "确认") else None
        if tb:
            it.update(chk=tb["id"], status=it.get("status") or ("待查" if it["kind"] == "确认" else "未办"), done=False)
            tb["rows"].append(it)
            gone.add(it["id"])
    pend = [it for it in pend if it["id"] not in gone]
    dated = [it for it in dated if it["id"] not in gone]
    # 2. then text similarity for whatever the call left: duplicates among open items, dated into open, lines absorbing items
    items = []
    for it in pend + dated:
        m = find(it["text"], items)
        if m:
            if m["kind"] == "去办" and it["date"] and chars(it["text"]) > chars(m["text"]):
                m["text"] = it["text"]
            absorb(m, it)
            continue
        items.append(it)
    for tb in tables:
        for row in tb["rows"]:
            m = find(row["text"], items)
            if m:   # the checklist line is the task's home; a done line closes the open item naming it
                items.remove(m)
                if not row["done"]:
                    absorb(row, m)
    tables = [tb for tb in tables if tb["rows"]]
    for it in items + [r for tb in tables for r in tb["rows"]]:   # 建议 / 怎么做 that only repeat the task itself are dropped (no model)
        base = norm_todo(it["text"])
        for k in ("rec", "how", "why"):
            v = norm_todo(it.get(k))
            if v and same_todo(v, base) and bigram_sim(v, base)[1] >= 0.6:
                it[k] = ""
        if it.get("how") and it.get("rec") and same_todo(norm_todo(it["how"]), norm_todo(it["rec"])):
            it["how"] = ""
        if it.get("how") and it.get("note") and bigram_sim(norm_todo(it["how"]), norm_todo(it["note"]))[0] >= 0.35:   # two ways of saying how
            it["how" if chars(it["how"]) <= chars(it["note"]) else "note"] = ""
        fl = [k for k in ("rec", "why", "how", "note") if it.get(k)]
        for a_ in fl:   # one field mostly contained in another ("退货期 14 天" twice) is dropped
            for b_ in fl:
                if a_ != b_ and it.get(a_) and it.get(b_) and chars(it[a_]) <= chars(it[b_]) \
                        and bigram_sim(norm_todo(it[a_]), norm_todo(it[b_]))[0] >= 0.6 and a_ != "rec":
                    it[a_] = ""
    grp = lambda it: "date" if it["date"] else {"拍板": "pick", "答复": "pick", "去办": "do", "确认": "check"}.get(it["kind"], "do")
    dkey = lambda it: "0" if it["date"] and it["date"][0] == "ASAP" else (it["date"] or ["9"])[0]
    for it in items:
        it["grp"] = grp(it)
    items.sort(key=lambda it: (dkey(it), it["rank"], it["turns"][0]))
    for tb in tables:
        for r in tb["rows"]:
            r["grp"] = "chk"
    blocks_ = [("date", [it for it in items if it["grp"] == "date"])]
    blocks_ += sorted([(g, [it for it in items if it["grp"] == g]) for g in ("pick", "do", "check")]
                      + [("chk:" + tb["id"], [r for r in tb["rows"] if not r["done"]]) for tb in tables],
                      key=lambda b: (0 if any(x["date"] for x in b[1]) else 1, min([x["rank"] for x in b[1]] or [99]), {"pick": 0, "do": 2, "check": 3}.get(b[0], 1)))
    seq, count = [], {}
    order_out = []
    for g, its in blocks_:
        if its or g.startswith("chk:"):
            order_out.append(g)
        seq += its
    for it in seq:
        key = it["chk"] or it["grp"]
        count[key] = count.get(key, 0) + 1
        it["fold"] = count[key] > (TODO_MAX["chk"] if it["chk"] else TODO_MAX[it["grp"]])
    seq = [it for it in seq if not it["fold"]] + [it for it in seq if it["fold"]]   # visible ones are 1..V; folded ones after, in one fold
    labels = {}
    for i, it in enumerate(seq, 1):
        it["no"] = i
        for x in it["ids"]:
            labels[x] = i
    for it in seq + [r for tb in tables for r in tb["rows"]]:
        it.pop("_keys", None)
    for tb in tables:
        tb["done"] = sum(1 for r in tb["rows"] if r["done"] and r["status"] != "不需要")
        tb["total"] = sum(1 for r in tb["rows"] if r["status"] != "不需要")
    tables.sort(key=lambda tb: order_out.index("chk:" + tb["id"]) if "chk:" + tb["id"] in order_out else 99)
    for i, it in enumerate(seq):
        it["block"] = ("chk:" + it["chk"]) if it["chk"] else it["grp"]
    seq_blocks = [b for b in order_out if b.startswith("chk:") or any(it["block"] == b for it in seq)]
    for tb in tables:
        tb["at"] = seq_blocks.index("chk:" + tb["id"]) if "chk:" + tb["id"] in seq_blocks else 99
    return seq, tables, ai, labels


# ---------------------------------------------------------------- figures (data only, drawn by the page in CSS)

MON = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def num_in_blob(v, blob):
    try:
        f = float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return False
    cands = set()
    if f == int(f):
        i = int(f)
        cands |= {str(i), f"{i:,}"}
        if i >= 1000 and i % 100 == 0:
            cands |= {f"{i / 1000:g}k", f"{i / 1000:g}K", f"{i / 10000:g}万"}
    s = ("%.6f" % f).rstrip("0").rstrip(".")
    cands.add(s)
    if "." in s:
        ip, dp = s.split(".")
        cands.add(f"{int(ip):,}.{dp}")
    return any(re.search(rf"(?<![\d.]){re.escape(c)}(?![\d])", blob) for c in cands if c)


def date_in_blob(d, blob):
    c = [f"{d.month}/{d.day}", f"{d.month:02d}/{d.day:02d}", f"{d.month}月{d.day}日", f"{d.month}月{d.day}号", d.isoformat(),
         f"{d.month}-{d.day}", f"{d.month:02d}-{d.day:02d}", f"{d.month}.{d.day}", f"{MON[d.month]} {d.day}"]
    return any(x in blob for x in c)


FIG_COUNT = re.compile(r"(\d+|[一二两三四五六七八九十]+)\s*(?:本|个(?!月|小时|人)|项|趟|家|款|笔|座|城)(?!数)")


def fig_title_ok(g, n_rows, lang="zh"):
    """A count in the title must match the rows; when it doesn't, the title says how many the figure shows (no model)."""
    t = str(g.get("title") or "")
    m = FIG_COUNT.search(t)
    if m and not re.search(r"其中|前\s*\d|里的|图里", t):
        n = cn_int(m.group(1))
        if n >= 3 and n != n_rows:
            unit = re.sub(r"^[\d一二两三四五六七八九十]+\s*", "", m.group(0))
            g["title"] = t + I18N.tr(lang, "figure_rows", n=n_rows, unit=unit)
    return ""


def clean_fig(g, pk, row_ids):
    """-> (figure, None) or (None, reason). Values must be numbers said in the conversation; timelines need dates."""
    if not isinstance(g, dict) or g.get("type") not in ("timeline", "bars", "steps", "table"):
        return None, "unknown type"
    blob = pk["blob"]
    rows, bad = [], 0
    if g["type"] == "table":
        cols = [str(c).strip()[:20] for c in as_list(g.get("cols")) if str(c).strip()][:4]
        if len(cols) < 2:
            return None, "a table needs 2–4 columns (cols)"
        for r in as_list(g.get("rows")):
            cells = [str(c).strip() for c in as_list(r.get("cells"))] if isinstance(r, dict) else []
            if not isinstance(r, dict) or not str(r.get("label") or "").strip() or len(cells) != len(cols) or any(chars(c) > 26 for c in cells):
                bad += 1
                continue
            cells = ["—" if INTERNAL.search(c) or re.search(r"(?<![A-Za-z0-9])[LFONDPTKB]\d+(?![\d.])", c) else c for c in cells]
            if sum(c == "—" for c in cells) * 2 > len(cells):
                bad += 1
                continue
            toks = [t for c in cells for t in re.findall(r"\d[\d,]*(?:\.\d+)?", c) if len(re.sub(r"\D", "", t)) >= 2]
            if any(not num_in_blob(t, blob) for t in toks):
                bad += 1
                continue
            rows.append({"label": str(r["label"]).strip()[:16], "cells": cells, "src": as_list(r.get("src"))})
        if len(rows) < 3:
            return None, f"{len(rows)} usable rows (need 3; {bad} rows failed: wrong cell count, too long, or a number not in the conversation)"
        att = g.get("attach") if g.get("attach") in row_ids else None
        if not att:
            return None, f"attach={g.get('attach')} is not a row"
        if (w := fig_title_ok(g, len(cols), pk.get("lang"))):
            return None, w
        return {"id": str(g.get("id") or ""), "type": "table", "title": str(g.get("title") or "").strip(), "unit": str(g.get("unit") or "").strip(),
                "attach": att, "cols": cols, "rows": rows, "dropped_rows": bad}, None
    for r in as_list(g.get("rows")):
        if not isinstance(r, dict) or not str(r.get("label") or "").strip():
            continue
        try:
            v = float(str(r.get("value")).replace(",", "").replace("$", "").strip())
        except (TypeError, ValueError):
            bad += 1
            continue
        if not num_in_blob(r.get("value"), blob):
            bad += 1
            continue
        row = {"label": str(r["label"]).strip(), "value": v, "note": str(r.get("note") or "").strip(), "src": as_list(r.get("src"))}
        if g["type"] == "timeline":
            a, b = parse_date(r.get("start")), parse_date(r.get("end") or r.get("start"))
            if not a or not date_in_blob(a[0], blob):
                bad += 1
                continue
            row["start"], row["end"] = a[0].isoformat(), (b or a)[1].isoformat()
        rows.append(row)
    if len(rows) < 3:
        return None, f"{len(rows)} verified rows (need 3; {bad} rows failed: number or date not in the conversation)"
    att = g.get("attach") if g.get("attach") in row_ids else None
    if not att:
        return None, f"attach={g.get('attach')} is not a row"
    if (w := fig_title_ok(g, len(rows), pk.get("lang"))):
        return None, w
    return {"id": str(g.get("id") or ""), "type": g["type"], "title": str(g.get("title") or "").strip(), "unit": str(g.get("unit") or "").strip(),
            "attach": att, "rows": rows, "dropped_rows": bad}, None


# ---------------------------------------------------------------- 2–4. write, audit, revise, lint

def page_text(page):
    return json.dumps(page, ensure_ascii=False, indent=0)


def head_text(page):
    n = page.get("now") or {}
    if isinstance(n, str):
        n = {"doing": n}
    out = {k: str(n.get(k) or "").strip() for k in NOW_KEYS}
    out["until_date"] = str(n.get("until_date") or "").strip()
    return page.get("title", ""), page.get("lede", ""), out


def writer_items(page):
    """[(section, id, text)] for the visible parts the model writes."""
    t, l, n = head_text(page)
    out = [("head", "title", t), ("head", "lede", l)]
    out += [("head", f"now.{k}", n[k]) for k in NOW_KEYS if n[k]]
    for a in page.get("asks") or []:
        if a.get("superseded") or SUPERSEDED_ROW.match(a.get("ask") or ""):
            continue
        out.append(("asks", a.get("id"), f"{a.get('ask', '')} {a.get('result', '')} " + " ".join(str(p) for p in as_list(a.get("points")))))
        for m in a.get("more") or []:
            if isinstance(m, dict):
                out.append(("asks", a.get("id"), str(m.get("t") or "")))
    for g in page.get("figs") or []:
        out.append(("figs", g.get("id"), f"{g.get('title', '')}"))
    for g in page.get("groups") or []:
        if isinstance(g, dict):
            out.append(("groups", "groups", str(g.get("title") or "")))
    return out


def fig_text(g):
    """What a figure says, as text (the snapshot reads it; the audit sees it)."""
    if g.get("type") == "table":
        return f"{g.get('title', '')}：" + "；".join(f"{r['label']}：" + "、".join(f"{c} {v}" for c, v in zip(g["cols"], r["cells"])) for r in g["rows"])
    return f"{g.get('title', '')}：" + "；".join(f"{r['label']} {r['value']}" for r in g["rows"])


def todo_line(t):
    return " ".join(x for x in (t["text"], t.get("rec", ""), t.get("why", ""), t.get("how", ""), t.get("note", ""), t.get("status", "")) if x)


def block_items(B):
    """[(section, id, text)] for the visible parts code lays out from the ledger."""
    out = [("keynums", k["id"], f"{k['label']} {k['value']}（{k['scope']}）{k['includes']}" + "".join(f" {h['value']} →" for h in k["hist"])) for k in B["keynums"]]
    out += [("todos", t["id"], todo_line(t) + " " + " ".join(o["opt"] + o["cost"] for o in t["options"])) for t in B["todos"] if not t["fold"]]
    out += [("runs", r["id"], f"{r['what']} {r['done_when']}") for r in B["runs"]]
    out += [("decisions", d["id"], f"{d['text']} {d['why']} {d['dropped']}") for d in B["decisions"]]
    out += [("outputs", o["id"], f"{o['label']} {o['how']}") for o in B["outputs"]]
    return out


def page_rows(page, pk, led, B=None):
    """Visible rows with ids for the completeness audit (references shown as pointers, not as restated facts)."""
    B = B or blocks(pk, led, page.get("keynums"))
    ref = lambda s: REF.sub(lambda m: f"（见决定 R-{m.group(1)}）" if m.group(1).startswith("D") else "（见要你做的）", str(s or ""))
    t, l, n = head_text(page)
    R = [("H1", t), ("H2", l), ("H4", "现在：" + "；".join(n[k] for k in NOW_KEYS if n[k]))]
    for k in B["keynums"]:
        R.append((f"K-{k['id']}", f"关键数字：{k['label']} {k['value']}（{k['scope']}）" + (f"｜算进：{k['includes']}" if k["includes"] else "")
                  + ("；曾 " + " → ".join(h["value"] for h in k["hist"]) if k["hist"] else "")))
    for r in B["runs"]:
        R.append((f"B-{r['id']}", f"后台在跑：{r['what']}｜{r['name']}｜做完的标志：{r['done_when']}"))
    for x in B["todos"]:
        d = x["date"]
        R.append((f"Q-{x['id']}", ("（折叠）" if x["fold"] else "") + f"要你做（{x['kind']}）：" + (f"{d[0]} " if d else "") + todo_line(x)))
    for a in page.get("asks") or []:
        fold = a.get("superseded") or SUPERSEDED_ROW.match(a.get("ask") or "")
        u = "、".join(ref_label(pk, x["ref"]) for x in (norm_use(y) for y in as_list(a.get("use"))))
        R.append((f"R-{a.get('id')}", ("（折叠）" if fold else "") + f"你问：{a.get('ask', '')} → {ref(a.get('result'))}"
                  + "".join(f"｜{ref(p)}" for p in as_list(a.get("points"))) + (f"｜能用：{u}" if u else "")))
        for k, m in enumerate(a.get("more") or [], 1):
            R.append((f"R-{a.get('id')}/m{k}", f"（折叠）{m.get('t', '') if isinstance(m, dict) else m}"))
    for g in page.get("figs") or []:
        R.append((f"G-{g.get('id')}", f"图：{g.get('title', '')}：" + "；".join(f"{r.get('label')} {r.get('value') if g.get('type') != 'table' else '｜'.join(map(str, as_list(r.get('cells'))))}"
                                                                          for r in as_list(g.get("rows")) if isinstance(r, dict))))
    for d in B["decisions"]:
        R.append((f"R-{d['id']}", f"决定：{d['text']}｜为什么：{d['why']}｜放弃了：{d['dropped']}"))
    for d in B["decisions_minor"] + B["decisions_old"]:
        R.append((f"R-{d['id']}", f"（折叠）决定：{d['text']}｜为什么：{d['why']}"))
    for o in B["outputs"]:
        R.append((f"O-{o['id']}", f"产出：{o['label']}：{ref_label(pk, o['ref'])}｜{o['how']}"))
    return R


def audit_items(led):
    out = []
    for a in led["asks"]:
        if a.get("ok"):
            for f in a.get("facts") or []:
                if f.get("ok"):
                    out.append((f["id"], f.get("w", 1), f"[{f.get('kind', '')} w{f.get('w', 1)}] {f.get('t', '')}"))
    return out


def audit(pk, led, page, costs, tag, model=None):
    """Independent completeness check (a separate call that sees only the ask facts and the visible rows)."""
    items = audit_items(led)
    wt = {i: (w if isinstance(w, (int, float)) else 1) for i, w, _ in items}
    tx = {i: t for i, _, t in items}
    p = fill(T.AUDIT_TASK, items="\n".join(f"{i} {t}" for i, _, t in items), rows="\n".join(f"{r} {t}" for r, t in page_rows(page, pk, led)))
    j = llm.call_json(p, model, tag, 1, costs)
    gaps, dups = [], []
    for it in j.get("items") or []:
        i, c = it.get("id"), it.get("cover")
        if i not in wt:
            continue
        note = f"（{it.get('note')}）" if it.get("note") else ""
        if c in ("none", "partial") and wt[i] >= 2 or c == "folded" and wt[i] >= 3:
            gaps.append((wt[i] + (0.5 if c == "none" else 0), f"{i} {tx[i]} · {dict(none='没写', partial='只写了一半', folded='只在折叠里，要放进可见行').get(c)}{note}"))
        elif c == "dup":
            dups.append(f"{i} {tx[i][:60]} → 出现在 {'、'.join(it.get('rows') or [])}{note}")
    gaps.sort(key=lambda x: -x[0])
    return [g for _, g in gaps], dups, j


def write(pk, led, costs):
    p = fill(T.WRITE_TASK, ledger=ledger_text(led, pk), rules=T.RULES, schema=T.SCHEMA)
    return llm.call_json(p, None, "write", 1, costs)


def draw_figs(pk, led, page, costs, log, model=None):
    """A separate, focused call that only looks for data worth a figure; code keeps only figures whose numbers and
    dates the conversation actually said (clean_fig). The figures then stay fixed through the revisions."""
    rows = "\n".join(f"{a.get('id')} 你问「{a.get('ask', '')}」→ {a.get('result', '')}" + "".join(f"｜{p}" for p in as_list(a.get("points")))
                     for a in page.get("asks") or [] if isinstance(a, dict))
    base = fill(T.FIG_TASK, ledger=ledger_text(led, pk), rows=rows)
    ids = row_ids(page)

    def check(j):
        keep, why = [], []
        for k, g in enumerate(as_list(j.get("figs"))[:FIG_MAX]):
            if isinstance(g, dict):
                g["id"] = g.get("id") or f"G{k + 1}"
            fg, w = clean_fig(g, pk, ids)
            (keep.append(g) if fg else why.append(f"{(g or {}).get('id')}「{(g or {}).get('title', '')}」：{w}"))
        return keep, why
    j = llm.call_json(base, model, "figs", 1, costs)
    keep, why = check(j)
    first = {"proposed": len(as_list(j.get("figs"))), "kept": len(keep), "dropped": why}
    if why:   # one retry: the same task plus what code rejected
        j2 = llm.call_json(base + "\n【上一次的图里程序查出的问题】（修好它们，或删掉那张图；没问题的图原样保留）\n" + "\n".join(f"- {w}" for w in why)
                           + "\n上一次的输出：" + json.dumps(j, ensure_ascii=False), model, "figs-2", 1, costs)
        k2, w2 = check(j2)
        if len(k2) >= len(keep):
            keep, why = k2, w2
    page = json.loads(json.dumps(page))
    page["figs"] = keep
    log.append({"round": "figs", **first, "after_retry": {"kept": len(keep), "dropped": why} if first["dropped"] else None})
    return page


def keep_figs(page, figs):
    """Put the checked figures back if a revision dropped or rewrote them."""
    if figs:
        page["figs"] = json.loads(json.dumps(figs))
    return page


def revise(pk, led, page, must, rnd, costs, do_audit=True):
    g, d, _ = audit(pk, led, page, costs, f"audit-{rnd}") if do_audit else ([], [], None)
    iss = lint(page, led, pk)
    p = fill(T.REVISE_TASK, round=rnd, ledger=ledger_text(led, pk), page=page_text(page),
             must="\n".join(f"{k + 1}. {m}" for k, m in enumerate(must)) or "（无）", gaps="\n".join(g[:30]) or "（无）",
             dups="\n".join(d[:25]) or "（无）", issues="\n".join(iss[:40]) or "（无）", rules=T.RULES, schema=T.SCHEMA)
    return llm.call_json(p, None, f"revise-{rnd}", 1, costs), {"round": rnd, "gaps": len(g), "dups": len(d), "issues": len(iss)}


def row_ids(page):
    return {a.get("id") for a in page.get("asks") or []}


def status_only(row, led, ix):
    """A row that only answers a status question ("现在什么情况") and carries no decision."""
    if ask_kind(led, row.get("id")) != "状态":
        return False
    if re.search(r"\[D\d+\]", str(row.get("result") or "")):
        return False
    return not any((ix.get(s) or ({},))[0].get("kind") == "决定" for s in as_list(row.get("src")))


TODOISH = re.compile(r"还没|未办|未订|没订|没买|待办|要你|需要你|记得|建议|尽快|截止|之前|前要|别忘|下单|去买|去订|要买|要订|要查|待查|要确认|等你")


def clauses(txt):
    return [c for c in re.split(r"[，。；;,.！!？?：:（）()]", re.sub(r"\[[^\]]+\]", "", str(txt or ""))) if chars(c) >= 6]


def lint(page, led, pk):
    ix = index(led)
    B = blocks(pk, led, page.get("keynums"))
    issues = []

    def over(where, s, n):
        c = chars(s)
        if c > n * 1.1:
            issues.append(f"{where} 超字数 {c}/{n}：{str(s)[:30]}…")

    title, lede, now = head_text(page)
    over("title", title, BUDGET["title"])
    over("lede", lede, BUDGET["lede"])
    for k in NOW_KEYS:
        over(f"now.{k}", now.get(k), BUDGET[("now", k)])
    if not (now["who"] and now["doing"]):
        issues.append("now 现在 一行缺字段：who（轮到谁）、doing（谁在做什么、在等什么）都要写")
    nowtxt = " ".join(now[k] for k in NOW_KEYS)
    if REL_TIME.search(nowtxt):
        issues.append(f"now 现在 一行写了相对时间「{REL_TIME.search(nowtxt).group(0)}」：页面之后很多天才会被打开，写具体日期")
    if now["until_date"] and not (parse_date(now["until_date"]) and parse_date(now["until_date"])[0] != "ASAP"):
        issues.append(f"now.until_date「{now['until_date']}」不是 YYYY-MM-DD：没有具体日期就写空")
    if re.search(r"本页|这一页|此页", now["see"]):
        issues.append("now.see 现在 一行的“去哪看”写成了本页：写结果出来的地方，没有就留空")
    if re.search(r"[\w\-\u4e00-\u9fff]\.(?:log|md|html?|json|txt|csv|pdf)\b", now["see"]) and not re.search(r"[~/]", now["see"]) and not as_list(page.get("now_use")):
        issues.append(f"now.see「{now['see']}」只写了文件名，打不开：在 now_use 里放它的产出编号或资料编号（程序会给出完整路径），see 写它是什么")
    if VAGUE.search(nowtxt):
        issues.append(f"now 现在 一行有没解释的代号「{VAGUE.search(nowtxt).group(0)}」：说人话，点名具体是哪个东西")
    if now["until"] and now["doing"] and bigram_sim(norm_q(now["until"]), norm_q(now["doing"]))[0] >= 0.5:
        issues.append("now.until 和 doing 写的是同一件事：until 只写什么时候、满足什么条件出结果；没有就写空")
    todos = B["todos"]
    picks = [t for t in todos if t["kind"] in ("拍板", "答复")]
    head_all = f"{title} {lede} {nowtxt}"
    if todos and NOLEFT.search(head_all):
        issues.append(f"now 现在 一行和要你做的对不上：写了「{NOLEFT.search(head_all).group(0)}」，但要你做的还有 {len(todos)} 件")
    if (picks or todos and not B["runs"]) and re.search(r"轮到\s*AI|不用你|不用做|无需", now["who"]):
        issues.append(f"now.who 现在 一行和要你做的对不上：写了「{now['who']}」，但要你做的还有 {len(todos)} 件：写轮到你（AI 在等的写进 doing）")
    if not todos and not B["runs"] and re.search(r"轮到你", now["who"]):
        issues.append("now.who 现在 一行和要你做的对不上：写了轮到你，但要你做的是空的：写清在等什么，或写“不用做”")
    for r in B["runs"]:
        if any(bigram_sim(norm_q(c), norm_q(r["what"]))[0] >= 0.6 for c in clauses(now["doing"]) if chars(c) >= 8):
            issues.append(f"now.doing 现在 一行重复了“后台还在跑”里的「{r['what'][:20]}」：后台的进度只放在后台那一块；doing 写还剩什么在等、等谁")
            break
    for t in todos:
        if not t["fold"] and any(same_todo(norm_todo(c), norm_todo(t["text"])) for c in clauses(now["doing"] + "，" + now["until"])):
            issues.append(f"now.doing 现在 一行重复了要你做的第 {t['no']} 件「{t['text'][:20]}」：现在只写谁在做什么、在等什么；要你做的事程序会从要你做的指过去")
            break
    for u in (norm_use(x) for x in as_list(page.get("now_use"))):
        if not ref_ok(pk, u["ref"]) and not re.fullmatch(r"O\d+", u["ref"]):
            issues.append(f"now_use {u['ref']} 不存在或不能用")
    kv = {v: k["label"] for k in B["keynums"] for v in nums(k["value"]) if len(re.sub(r"\D", "", v)) >= 3}
    for v in nums(lede):
        if v in kv:
            issues.append(f"lede 又写了首屏关键数字 {v}（{kv[v]}）：首屏卡片已经有了，导语写别的结果或决定")
            break
    shown_keys = {k["id"] for k in main_keynums(page, pk, led, B)}
    for k in id_list(page.get("keynums")):
        if k not in shown_keys:
            issues.append(f"keynums 首屏关键数字 {k} 不能用：要选台账里 status=当前、只有一个值、不是日期、不是版本号或文件大小，final=true 或支撑一条关键决定，而且属于主线那一段（或支撑 top 决定）的数字；同一个量只选一个；没有就写空列表")
    outs = {o["id"] for o in B["outputs"]}
    for e in id_list(page.get("entry")):
        if e not in outs:
            issues.append(f"entry 页首入口 {e} 不是产出清单里的编号")
    rows = row_ids(page)
    groups = [g for g in as_list(page.get("groups")) if isinstance(g, dict)]
    if len(groups) > 5:
        issues.append(f"groups 分段有 {len(groups)} 段，最多 5 段")
    vis_rows = [a for a in page.get("asks") or [] if not (a.get("superseded") or SUPERSEDED_ROW.match(a.get("ask") or ""))]
    if len(vis_rows) > 8 and len(groups) < 2:
        issues.append(f"groups 长对话要分段：{len(vis_rows)} 行只有 {len(groups)} 段，按话题分成 2–5 段")
    if len(groups) >= 2 and sum(1 for g in groups if g.get("main") in (True, "true")) != 1:
        issues.append("groups 要有且只有一段 main=true（标题说的那件事所在的一段）")
    assigned = [r for g in groups for r in id_list(g.get("rows"))]
    if groups and any(g.get("rows") for g in groups):
        miss = [r for r in rows if r not in assigned]
        if miss:
            issues.append(f"groups 有 {len(miss)} 行没放进任何一段（{'、'.join(miss[:6])}）：每一行都要在某一段的 rows 里")
        dupr = sorted({r for r in assigned if assigned.count(r) > 1})
        if dupr:
            issues.append(f"groups 有行同时在两段里（{'、'.join(dupr[:6])}）：每一行只能在一段里")
    for g in groups:
        over("groups.title", g.get("title"), 12)
        for r in id_list(g.get("rows")):
            if r not in rows:
                issues.append(f"groups 分段「{g.get('title')}」的 rows 里 {r} 不是任何一行的 id")
        if not g.get("rows") and g.get("from") not in rows:
            issues.append(f"groups 分段「{g.get('title')}」没有 rows")
    dec_ids = {d["id"] for d in B["decisions"] + B["decisions_more"]}
    todo_ids = set(B["todo_labels"])
    supersed_vals = {}
    for n in led.get("numbers") or []:
        if n.get("ok") and n.get("status") == "被取代":
            for v in nums(n.get("value")):
                supersed_vals[v] = n
    old_facts = {f["id"]: f for a in led["asks"] if a.get("ok") for f in a.get("facts") or [] if f.get("ok") and f.get("state") == "被取代"}
    open_t = [(t["no"], t["text"], norm_todo(t["text"])) for t in todos]
    key_whys = [(d["no"], norm_q(d["why"])) for d in B["decisions"] if chars(d["why"]) >= 10]
    key_vals = {v: k["label"] for k in B["keynums"] for v in nums(k["value"]) if len(re.sub(r"\D", "", v)) >= 3}
    for a in page.get("asks") or []:
        aid = a.get("id")
        fold = a.get("superseded") or SUPERSEDED_ROW.match(a.get("ask") or "")
        over(f"{aid}.ask", a.get("ask"), BUDGET[("asks", "ask")])
        over(f"{aid}.result", a.get("result"), 110 if fold else BUDGET[("asks", "result")])
        pts = [str(p) for p in as_list(a.get("points"))]
        if len(pts) > POINTS_MAX:
            issues.append(f"{aid} 的 points 有 {len(pts)} 条，最多 {POINTS_MAX} 条")
        for p in pts:
            over(f"{aid}.points", p, BUDGET[("asks", "points")])
        if len(a.get("more") or []) > 4:
            issues.append(f"{aid} 的折叠细节有 {len(a['more'])} 条，最多 4 条")
        for m in a.get("more") or []:
            over(f"{aid}.more", m.get("t") if isinstance(m, dict) else m, BUDGET[("asks", "more")])
        src = as_list(a.get("src"))
        for s_ in src:
            if s_ not in ix:
                issues.append(f"{aid} 引用了不存在或未核实的台账编号 {s_}")
        if not any(s_ in ix for s_ in src):
            issues.append(f"{aid} 没有可核实的出处（src）")
        for u in (norm_use(x) for x in as_list(a.get("use"))):
            if not ref_ok(pk, u["ref"]):
                issues.append(f"{aid} 的可用物 {u['ref']} 不存在或不能用")
            elif re.search(r"<[^>]+>", u["ref"]):
                issues.append(f"{aid} 的可用物 {u['ref']} 带占位符，不能直接用")
            else:
                b = bad_label(u["label"], pk, u["ref"])
                if b:
                    issues.append(f"{aid} 的可用物 {u['ref']} 标签「{u['label']}」{b}：写用途（≤8 字）")
        texts = [str(a.get("result") or "")] + pts
        for txt in texts:
            for r in REF.findall(txt):
                if r.startswith("D") and r not in dec_ids:
                    issues.append(f"{aid} 引用了决定台账里没有或已被取代、过程性的 [{r}]（只能引用关键决定）")
                elif not r.startswith("D") and r not in todo_ids:
                    issues.append(f"{aid} 引用了要你做的里没有的 [{r}]：删掉这个引用")
            body = TAIL_REFS.sub("", txt)
            if REF.search(body) or JUMP.search(txt):
                issues.append(f"{aid} 用跳转代替内容：「{txt[:36]}」——把结果本身写出来，引用只能放在句末")
            if REL_TIME.search(txt):
                issues.append(f"{aid} 行里写了相对时间「{REL_TIME.search(txt).group(0)}」：页面之后很多天才会被打开，写具体日期")
            if re.search(r"已订(?!阅)", txt):
                issues.append(f"{aid} 写了含糊的“已订”：订好了写“已预订”，只是定了要订写“已决定（未预订）”")
            m = INTERNAL.search(REF.sub("", txt))
            if m:
                issues.append(f"{aid} 有整理用的内部痕迹「{m.group(0)}」：只写内容（对话里没有的就不写）")
        if fold:
            continue
        if status_only(a, led, ix):
            issues.append(f"{aid} 是状态类提问（只问进展）：状态类提问不单列，把它带出的事实并进相关的行，然后删掉这一行")
        kind = ask_kind(led, aid)
        own_ans = [f for f in next((x.get("facts") or [] for x in led["asks"] if x.get("id") == aid), []) if f.get("ok") and f.get("kind") == "答案"]
        need = 0
        for m in ORDINAL_N.finditer(str(a.get("result") or "")):
            if m.group(2) or kind in ("研究", "对比"):
                need = max(need, min(POINTS_MAX, cn_int(m.group(1))))
        if kind in ("研究", "对比") and own_ans:
            need = max(need, min(POINTS_MAX, len(own_ans)))
        if need and len(pts) < need:
            issues.append(f"{aid} 核心答案没露出来：points 只有 {len(pts)} 条，要把 {need} 条核心答案逐条写出来（台账 kind=答案）")
        rs = norm_q(re.sub(r"\[[^\]]+\]", "", str(a.get("result") or "")))
        for pt_ in pts:
            pn = norm_q(re.sub(r"\[[^\]]+\]", "", pt_))
            if chars(pn) >= 8 and rs and bigram_sim(pn, rs)[0] >= 0.7:
                issues.append(f"{aid} 的要点重复了结果：「{pt_[:24]}」——要点只补结果里没有的信息，重复的删掉")
                break
        alltxt = " ".join(texts)
        olds = [s_ for s_ in src if s_ in old_facts]
        if olds and "→" not in alltxt and not re.search(r"原|曾|改为|改成|后来|换成|取代", alltxt):
            f = old_facts[olds[0]]
            issues.append(f"{aid} 写了已被取代的事实 {olds[0]}「{str(f.get('t', ''))[:24]}」（被 {f.get('by') or '后来的做法'} 取代）：删掉它，或写成「旧 → 新（原因）」；整行都过时就 superseded=true")
        for txt in texts:
            for v in nums(txt):
                n = supersed_vals.get(v)
                if n and "→" not in txt and not re.search(r"原|曾|初估|改为|降到|涨到|变成", txt):
                    issues.append(f"{aid} 写了旧值 {v}：它已被取代（{n.get('quantity', '')}，{n.get('why_changed', '')}）——删掉，或写成「旧 → 新（原因）」")
        hit = next(((no, t) for c in clauses(alltxt) if TODOISH.search(c) for no, t, nt in open_t if same_todo(norm_todo(c), nt) and chars(c) >= 8), None)
        if hit:
            issues.append(f"{aid} 重复了要你做的第 {hit[0]} 件「{hit[1][:20]}」：行里只写这个问题的结果；要你做的事只放在要你做的里（需要时句末引用它的编号）")
        hw = next(((no, c) for c in clauses(alltxt) if chars(c) >= 12 and len(CJK.findall(c)) >= 6
                   for no, w in key_whys if bigram_sim(norm_q(c), w)[0] >= 0.75), None)
        if hw:
            issues.append(f"{aid} 把决定{hw[0]}的理由又写了一遍（「{hw[1][:20]}」）：理由只放在决定台账里，行里写结果并在句末引用")
        for v in nums(alltxt):
            if v in key_vals:
                issues.append(f"{aid} 又写了首屏关键数字 {v}（{key_vals[v]}）：首屏已经有了，行里写别的结果")
                break
    covered = {s_.split(".")[0] for a in page.get("asks") or [] for s_ in as_list(a.get("src"))} | rows
    for a in led["asks"]:
        if a.get("ok") and a.get("kind") != "状态" and a["id"] not in covered and any(f.get("ok") and f.get("w", 1) >= 2 for f in a.get("facts") or []):
            issues.append(f"{a['id']} 你问「{a.get('ask', '')}」在页面上没有对应的行：加一行（id 写 {a['id']}，src 用它的事实编号）")
    for g in page.get("figs") or []:
        fg, why = clean_fig(g, pk, rows)
        if not fg:
            issues.append(f"{g.get('id') or 'G?'} 图不能用：{why}（数字和日期要是对话里的原数，每张图至少 3 行，attach 写一行的 id）——修好或删掉这张图")
        over(f"{g.get('id')}.title", g.get("title"), BUDGET[("figs", "title")])
    if len(page.get("figs") or []) > FIG_MAX:
        issues.append(f"figs 图有 {len(page['figs'])} 张，最多 {FIG_MAX} 张")
    if pk.get("lang") == "en":
        for sec, item_id, txt in writer_items(page):
            leak = I18N.leak_reason(txt, "en")
            if leak:
                where = item_id if sec in ("asks", "figs") else sec
                issues.append(f"{where} 含{leak}：English page text must not contain CJK")
    # page-wide: the same unit with several values needs a scope next to each, so nobody mixes up a total with a per-day figure
    items = writer_items(page)
    for rx, unit in ((MONEY, "金额"), (CREDITS, "credits")):
        occ = [(sec, i, m) for sec, i, txt in items if sec in ("head", "asks") for m in rx.finditer(txt)]
        vals = {re.sub(r"[^\d.]", "", m.group(0)) for _, _, m in occ}
        if len(vals) >= 3:
            for sec, i, m in occ:
                txt = next(t for s, j, t in items if s == sec and j == i)
                win = txt[max(0, m.start() - 12):m.end() + 6]
                if not SCOPE.search(win):
                    issues.append(f"{i} 的{unit} {m.group(0)} 没写口径：页面上有 {len(vals)} 个不同的{unit}，写清是总额、每人、日均、每轮还是哪一项")
    blob = O._norm(pk["blob"] + "\n" + "\n".join(f["q"] + f["a"] for t in pk["turns"] for f in t["forms"]))
    seen = {}
    for sec, i, txt in items:
        for q in re.findall(r"[“\"「]([^”\"」]{2,40})[”\"」]", txt or ""):
            if O._norm(q) and O._norm(q) not in blob:
                issues.append(f"{i} 引号里的「{q}」不是对话里的原话：去掉引号改成转述，或换成原话")
        if CODE.search(txt):
            issues.append(f"{i} 有内部代号：{CODE.search(txt).group(0)}")
        if FILLER.search(txt):
            issues.append(f"{i} 有空话：{FILLER.search(txt).group(0)}")
        if sec in ("head", "groups") and INTERNAL.search(txt):
            issues.append(f"{i} 有整理用的内部痕迹「{INTERNAL.search(txt).group(0)}」：只写内容")
        if sec != "asks":
            continue
        for n in set(nums(re.sub(r"\[[^\]]+\]|[LFO]\d+|cmd:\S+|url:\S+", "", txt))):
            if n in seen and seen[n] != i:
                issues.append(f"数字 {n} 在 {seen[n]} 和 {i} 都出现了（一条事实只放一处）")
            seen.setdefault(n, i)
    return issues


HARD = ("内部代号", "没解释的代号", "缺字段", "相对时间", "写成了本页", "不存在", "未核实", "不能用", "没有的 [", "不是任何一行", "不是产出清单", "不是对话里的原话",
        "用跳转代替内容", "状态类提问", "核心答案", "标签", "没写口径", "写了旧值", "含糊的“已订”", "超字数", "长对话要分段", "最多", "内部痕迹",
        "已被取代的事实", "重复了要你做的", "和要你做的对不上", "没放进任何一段", "同时在两段", "main=true", "until_date", "要点重复了结果", "只写了文件名",
        "没有对应的行")


def row_spans(page, led, pk):
    """{row id: (first turn, last turn)}: a row owns its ask turn up to the next row's ask turn (as resolve lays them out)."""
    ix = index(led)
    asks_l = {a["id"]: a for a in led["asks"] if a.get("ok")}
    at = []
    for x in page.get("asks") or []:
        own = asks_l.get(x.get("id"))
        la = [asks_l[s_.split(".")[0]] for s_ in as_list(x.get("src")) if s_.split(".")[0] in asks_l]
        t = own["ev"]["turn"] if own else min((a["ev"]["turn"] for a in la), default=0) or min((ix[s_][1] for s_ in as_list(x.get("src")) if s_ in ix), default=0)
        at.append((t, x.get("id")))
    at.sort()
    out = {}
    for i, (t, rid) in enumerate(at):
        nxt = at[i + 1][0] if i + 1 < len(at) else pk["through"] + 1
        out[rid] = (1 if i == 0 else t, max(t, nxt - 1))
    return out


def main_keynums(page, pk, led, B):
    """First-screen numbers must be about the page's main topic (the main group's rows) or carry a top decision."""
    gs = norm_groups(page)
    main = next((g for g in gs if g["main"]), None)
    if len(gs) < 2 or not main:
        return B["keynums"]
    spans = row_spans(page, led, pk)
    tops = {d["id"] for d in B["decisions"] if d["top"]}
    byn = {n["id"]: n for n in led.get("numbers") or [] if n.get("ok")}
    row_of = lambda t: next((r for r, (a, b) in spans.items() if a <= t <= b), None)
    return [k for k in B["keynums"] if k["id"] in byn and (str(byn[k["id"]].get("for") or "") in tops or row_of(byn[k["id"]]["ev"]["turn"]) in main["rows"])]


def norm_groups(page):
    """Topic groups with explicit rows: every row in exactly one group (unassigned rows join the group of the row
    before them), at most one main group, at most 5 groups. Old {"from": id} groups become contiguous runs."""
    ids = [a.get("id") for a in page.get("asks") or [] if isinstance(a, dict) and a.get("id")]
    pos = {a: i for i, a in enumerate(ids)}
    gs = [g for g in as_list(page.get("groups")) if isinstance(g, dict)]
    out, seen = [], set()
    if not any(as_list(g.get("rows")) for g in gs) and any(g.get("from") in pos for g in gs):
        starts = {g["from"]: g for g in gs if g.get("from") in pos}
        cur = None
        for aid in ids:
            if aid in starts or cur is None:
                g = starts.get(aid) or {}
                cur = {"title": str(g.get("title") or "").strip(), "rows": [], "main": g.get("main") in (True, "true")}
                out.append(cur)
            cur["rows"].append(aid)
            seen.add(aid)
    else:
        for g in gs:
            rows = [r for r in id_list(g.get("rows")) if r in pos and r not in seen]
            seen |= set(rows)
            if rows:
                out.append({"title": str(g.get("title") or "").strip(), "rows": rows, "main": g.get("main") in (True, "true")})
        for i, aid in enumerate(ids):
            if aid in seen:
                continue
            prev = next((r for r in reversed(ids[:i]) if r in seen), None)
            g = next((g for g in out if prev in g["rows"]), None) if prev else None
            if g is None:
                if not out:
                    out.append({"title": "", "rows": [], "main": False})
                g = out[0]
            g["rows"].append(aid)
            seen.add(aid)
    while len(out) > 5:
        out[4]["rows"] += out.pop()["rows"]
    mains = [g for g in out if g["main"]]
    for g in mains[1:]:
        g["main"] = False
    for g in out:
        g["rows"].sort(key=lambda r: pos[r])
    return out


def norm_points(a, ix):
    """A row's points as plain sentences. A model sometimes hands a point back the way `more` items look,
    {"t": ..., "src": [...]}: the sentence is kept (never its Python form) and its sources join the row's."""
    out = []
    for p in as_list(a.get("points")):
        if isinstance(p, dict):
            a["src"] += [s_ for s_ in as_list(p.get("src")) if s_ in ix and s_ not in a["src"]]
            p = p.get("t") or p.get("text") or ""
        s_ = str(p).strip() if isinstance(p, (str, int, float)) else ""
        if s_:
            out.append(s_)
    return out[:POINTS_MAX]


def sanitize(page, led, pk):
    """Mechanical fixes, no model: drop unknown / unverified src ids and unusable refs, refs to decisions that don't
    exist, unusable figures, entries that aren't outputs, key numbers that can't be shown; groups get explicit rows."""
    ix = index(led)
    B = blocks(pk, led)
    page = json.loads(json.dumps(page))
    t, l, n = head_text(page)
    strip_refs = lambda x: REF.sub("", x or "").replace("  ", " ").strip()
    page["title"], page["lede"] = strip_refs(t), strip_refs(l)
    ud = n.get("until_date", "")
    page["now"] = {k: strip_refs(n[k]) for k in NOW_KEYS}
    page["now"]["until_date"] = ud if parse_date(ud) and parse_date(ud)[0] != "ASAP" else ""
    outs = {o["id"] for o in B["outputs"]}
    page["now_use"] = [u for u in (norm_use(x) for x in as_list(page.get("now_use"))) if ref_ok(pk, u["ref"]) or u["ref"] in outs][:2]
    page["entry"] = [e for e in id_list(page.get("entry")) if e in outs][:4]
    byn = {n["id"]: n for n in led.get("numbers") or [] if n.get("ok")}
    page["keynums"] = [k for k in id_list(page.get("keynums")) if k in byn and keynum_ok(byn[k])][:KEYNUM_MAX]
    dec_ids = {d["id"] for d in B["decisions"] + B["decisions_more"]}   # only key, current decisions can be pointed at
    todo_ids = set(B["todo_labels"])
    keep_ref = lambda m: m.group(0) if (m.group(1) in dec_ids if m.group(1).startswith("D") else m.group(1) in todo_ids) else ""
    files = {f["id"]: f for f in pk["files"]}
    junk = lambda ref: (lambda f: bool(f) and not f.get("must") and (f["is_dir"] or OUT.is_junk(f["path"], f["how"])))(files.get(ref))
    rows = []
    for a in page.get("asks") or []:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        a["src"] = [s_ for s_ in as_list(a.get("src")) if s_ in ix]
        a["use"] = [u for u in (norm_use(x) for x in as_list(a.get("use"))) if ref_ok(pk, u["ref"]) and not junk(u["ref"])][:3]
        a["points"] = norm_points(a, ix)
        a["more"] = [m for m in (({"t": m, "src": []} if isinstance(m, str) else m) for m in as_list(a.get("more"))) if isinstance(m, dict) and m.get("t")][:4]
        for m in a["more"]:
            m["src"] = [s_ for s_ in as_list(m.get("src")) if s_ in ix]
        if SUPERSEDED_ROW.match(a.get("ask") or ""):
            a["superseded"] = True
            a["ask"] = SUPERSEDED_ROW.sub("", a["ask"]).strip()
        a["superseded"] = bool(a.get("superseded"))
        a["result"] = re.sub(r"\s?\[(D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]", keep_ref, str(a.get("result") or ""))
        a["points"] = [re.sub(r"\s?\[(D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]", keep_ref, p) for p in a["points"]]
        seen_r = set(REF.findall(a["result"]))   # the same reference once per row
        for k, p_ in enumerate(a["points"]):
            a["points"][k] = REF.sub(lambda m: "" if m.group(1) in seen_r or seen_r.add(m.group(1)) else m.group(0), p_).rstrip()
        rows.append(a)
    page["asks"] = rows
    ids = row_ids(page)
    page["groups"] = norm_groups(page)
    figs = []
    for g in as_list(page.get("figs")):
        fg, _ = clean_fig(g, pk, ids)
        if fg:
            figs.append(g)
    page["figs"] = figs[:FIG_MAX]
    return page


def _issue_row(issue, page):
    """Which page item an issue is about: (section, id) or ("head", "head") / ("entry", "entry")."""
    if issue.startswith(("title", "lede", "now")):
        return ("head", "head")
    if issue.startswith(("entry", "页首入口", "keynums")):
        return ("entry", "entry")
    if issue.startswith("groups"):
        return ("groups", "groups")
    m = re.match(r"([A-Za-z]+\d+)", issue)
    if m:
        for sec in ("asks", "figs"):
            if any(x.get("id") == m.group(1) for x in page.get(sec) or []):
                return (sec, m.group(1))
        if "没有对应的行" in issue:
            return ("asks", m.group(1))
    m = re.search(r"数字 \S+ 在 (\S+) 和 (\S+) 都出现了", issue)
    if m and any(x.get("id") == m.group(2) for x in page.get("asks") or []):
        return ("asks", m.group(2))
    return None


def fix_rows(pk, led, page, costs, log, tag="fix", model=None, passes=2):
    """Row-scoped repair: only the items with hard lint issues go to the model; everything else stays byte-identical.
    A second pass runs only on what the first one left behind."""
    for k in range(passes):
        page, n = _fix_once(pk, led, page, costs, log, tag if k == 0 else f"{tag}-{k + 1}", model)
        if not n:
            break
    return page


def _fix_once(pk, led, page, costs, log, tag, model):
    page = sanitize(page, led, pk)
    hard = [i for i in lint(page, led, pk) if any(h in i for h in HARD)]
    targets = {}
    for i in hard:
        r = _issue_row(i, page)
        if r:
            targets.setdefault(r, []).append(i)
    if not targets:
        return page, 0
    rows = []
    for (sec, rid) in targets:
        if sec == "head":
            t, l, n = head_text(page)
            rows.append({"section": "head", "id": "head", "title": t, "lede": l, "now": n, "now_use": page.get("now_use") or []})
        elif sec == "entry":
            rows.append({"section": "entry", "id": "entry", "entry": page.get("entry") or [], "keynums": page.get("keynums") or []})
        elif sec == "groups":
            rows.append({"section": "groups", "id": "groups", "groups": page.get("groups") or [], "rows": [a.get("id") for a in page.get("asks") or []]})
        else:
            have = next((x for x in page.get(sec) or [] if x.get("id") == rid), None)
            if have is None:   # a new row the model writes from the ledger
                a = next((a for a in led["asks"] if a.get("id") == rid), {})
                have = {"id": rid, "ask": a.get("ask", ""), "result": "", "points": [], "use": [], "src": [f["id"] for f in a.get("facts") or [] if f.get("ok")][:6], "more": []}
            rows.append({"section": sec, **have})
    p = fill(T.FIX_TASK, ledger=ledger_text(led, pk), rows=json.dumps(rows, ensure_ascii=False, indent=0),
             issues="\n".join(f"- {i}" for v in targets.values() for i in v), rules=T.RULES)
    j = llm.call_json(p, model, tag, 1, costs)
    n = 0
    for r in j.get("rows") or []:
        sec, rid = r.get("section"), r.get("id")
        if sec == "head":
            page["title"], page["lede"] = r.get("title") or page.get("title"), r.get("lede") or page.get("lede")
            if r.get("now"):
                page["now"] = r["now"] if isinstance(r["now"], dict) else {"doing": str(r["now"])}
            if r.get("now_use") is not None:
                page["now_use"] = r["now_use"]
        elif sec == "entry":
            page["entry"] = r.get("entry") if r.get("entry") is not None else page.get("entry")
            if r.get("keynums") is not None:
                page["keynums"] = r["keynums"]
        elif sec == "groups":
            page["groups"] = r.get("groups") or page.get("groups")
        elif sec in ("asks", "figs"):
            if r.get("delete"):
                page[sec] = [x for x in page.get(sec) or [] if x.get("id") != rid]
            else:
                r = {k: v for k, v in r.items() if k != "section"}
                if any(x.get("id") == rid for x in page.get(sec) or []):
                    page[sec] = [r if x.get("id") == rid else x for x in page.get(sec) or []]
                else:
                    page.setdefault(sec, []).append(r)
        n += 1
    log.append({"round": tag, "issues": len(hard), "rows": n})
    return sanitize(page, led, pk), n


def finalize(page, led, pk, log):
    """Deterministic last step, no model: whatever the row fixes left behind is folded or moved, never shown wrong."""
    ix = index(led)
    page = sanitize(page, led, pk)
    rows = page.get("asks") or []
    keep, folded = [], []
    for a in rows:   # a status-only row moves into the previous row's folded details
        if not a.get("superseded") and status_only(a, led, ix):
            host = keep[-1] if keep else None
            if host is None:
                nxt = next((b for b in rows if b is not a and not b.get("superseded")), None)
                host = nxt
            if host is not None:
                host.setdefault("more", []).append({
                    "t": I18N.tr(pk.get("lang"), "folded_row", ask=a.get("ask", ""), result=a.get("result", ""))[:90],
                    "src": a.get("src") or [],
                })
                host["more"] = host["more"][-4:]
                folded.append(a.get("id"))
                continue
        keep.append(a)
    page["asks"] = keep
    # a row whose ask the ledger marks 被取代, built only from that ask's facts or from facts marked 被取代, is history
    old_asks = {a["id"] for a in led["asks"] if a.get("ok") and a.get("status") == "被取代"}
    old_facts = {f["id"] for a in led["asks"] if a.get("ok") for f in a.get("facts") or [] if f.get("ok") and f.get("state") == "被取代"}
    forced = []
    for a in keep:
        src = as_list(a.get("src"))
        if not a.get("superseded") and a.get("id") in old_asks and src and all(s_.split(".")[0] in old_asks or s_ in old_facts for s_ in src):
            a["superseded"] = True
            forced.append(a["id"])
    moved = 0
    for a in keep:   # a reference left in the middle of a sentence moves to its end
        txt = a.get("result") or ""
        body = TAIL_REFS.sub("", txt)
        if REF.search(body):
            refs = re.findall(r"\[(?:D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]", txt)
            a["result"] = re.sub(r"\s?\[(?:D\d+|P\d+|T\d+|K\d+(?:\.\d+)?)\]", "", txt).rstrip("。；;. ") + " " + "".join(dict.fromkeys(refs))
            moved += 1
    if not page.get("entry"):
        B = blocks(pk, led, page.get("keynums"))
        page["entry"] = [o["id"] for o in B["outputs"] if o["top"]][:4] or [o["id"] for o in B["outputs"]][:2]
    page = sanitize(page, led, pk)
    log.append({"round": "finalize", "status_rows_folded": folded, "superseded_forced": forced, "refs_moved": moved})
    return page


# ---------------------------------------------------------------- incremental update (product mode)

_M = core.settings()["models"]   # model names come from the "models" setting (see core.DEFAULTS)
TIERS = {"quality": {"ledger": _M["quality"], "page": _M["quality"], "fix": _M["quality"], "lite": False},
         "economy": {"ledger": _M["economy"], "page": _M["economy"], "fix": _M["economy"], "lite": True}}


def _num(i):
    m = re.match(r"[A-Z](\d+)$", str(i or ""))
    return int(m.group(1)) if m else 0


def next_ids(raw):
    return {k: f"{k}{max([_num(x.get('id')) for x in raw.get(sec) or []] + [0]) + 1}"
            for k, sec in (("A", "asks"), ("D", "decisions"), ("P", "pending"), ("O", "outputs"), ("N", "numbers"), ("T", "dated"), ("K", "checklists"), ("R", "runs"))}


def ledger_compact(led, pk, keep, lite=False):
    """Ledger for the update prompt: full facts only for asks in `keep`; headers otherwise."""
    L = ["【问题台账】"]
    for a in led["asks"]:
        if a.get("ok"):
            L.append(f"{a['id']} #{a['ev']['turn']} [{a.get('kind', '')}] 你问「{a.get('ask', '')}」{a.get('status', '')}")
            if a["id"] in keep:
                L += [f"  {f['id']} [{f.get('kind', '')} w{f.get('w', 1)}] {f.get('t', '')}" for f in a.get("facts") or [] if f.get("ok")]
    L.append("【决定】")
    L += [f"{d['id']} [{d.get('state', '')} · {d.get('weight', '')}] {d.get('text', '')}" + ("" if lite else f" | 为什么：{d.get('why', '')}")
          for d in led.get("decisions") or [] if d.get("ok")]
    L.append("【待定事项】（只列仍有效的）")
    L += [f"{p['id']} [{p.get('kind', '')} · {p.get('owner', '')}] {p.get('q') or p.get('text', '')}" for p in led.get("pending") or [] if p.get("ok") and p.get("state") == "仍有效"]
    L.append("【后台】")
    L += [f"{r['id']} [{r.get('status', '')}] {r.get('what', '')} | {r.get('done_when', '')}" + (f" | {r['ref']}" if r.get("ref") else "") for r in led.get("runs") or [] if r.get("ok")]
    L.append("【产出】")
    L += [f"{o['id']} [{o.get('state', '')}] {o.get('label', '')} {o.get('ref', '')}" for o in led.get("outputs") or [] if o.get("ok")]
    L.append("【数字】")
    L += [f"{n['id']} [{n.get('status', '')}] {n.get('quantity', '')}（{n.get('scope', '')}）= {n.get('value', '')}" for n in led.get("numbers") or [] if n.get("ok")]
    L.append("【日期】")
    L += [f"{t['id']} {t['_d'][0]} [{t.get('status', '')}] {t.get('what', '')}" for t in led.get("dated") or [] if t.get("ok")]
    L.append("【清单】")
    L += [f"{k['id']} {k.get('title', '')}：" + "；".join(f"{it.get('item', '')}={it.get('status', '')}" for it in k.get("items") or [] if it.get("ok"))
          for k in led.get("checklists") or [] if k.get("ok")]
    return "\n".join(L)


def apply_update(pk, raw, ops):
    """Merge one update's ops into the raw ledger. Returns the ids it touched."""
    touched = set()
    asks = {a["id"]: a for a in raw["asks"]}
    for a in ops.get("asks_add") or []:
        if isinstance(a, dict) and a.get("id") and a["id"] not in asks:
            raw["asks"].append(a)
            asks[a["id"]] = a
            touched.add(a["id"])
    for f in ops.get("facts_add") or []:
        a = asks.get((f or {}).get("ask"))
        if a and f.get("id") and f["id"] not in {x.get("id") for x in a.get("facts") or []}:
            a.setdefault("facts", []).append({k: v for k, v in f.items() if k != "ask"})
            touched |= {a["id"], f["id"]}
    facts = {f.get("id"): f for a in raw["asks"] for f in a.get("facts") or [] if isinstance(f, dict)}
    for s in ops.get("facts_state") or []:
        f = facts.get((s or {}).get("id")) if isinstance(s, dict) else None
        if f and _ev(pk, s.get("turn"), s.get("quote")).get("status") == "verified":   # a superseded mark needs its own evidence
            f["state"], f["by"] = "被取代", str(s.get("by") or "")
            touched |= {f["id"], f["id"].split(".")[0]}
    for s in ops.get("asks_status") or []:
        a = asks.get((s or {}).get("id"))
        if a:
            a["status"] = s.get("status") or a.get("status")
            if s.get("now"):
                a["now"] = s["now"]
            tn = [int(x) for x in re.findall(r"\d+", json.dumps(s.get("turns") or []))]
            if tn:
                cur = [int(x) for x in re.findall(r"\d+", json.dumps(a.get("turns") or []))] or tn
                a["turns"] = [min(cur[0], tn[0]), max(cur + tn)]
            touched.add(a["id"])
    for k_add, k in (("decisions_add", "decisions"), ("pending_add", "pending"), ("outputs_add", "outputs"), ("numbers_add", "numbers"), ("dated_add", "dated"),
                     ("runs_add", "runs")):
        have = {x.get("id") for x in raw.get(k) or []}
        for x in ops.get(k_add) or []:
            if isinstance(x, dict) and x.get("id") and x["id"] not in have:
                raw.setdefault(k, []).append(x)
                touched.add(x["id"])
    find = lambda k, i: next((x for x in raw.get(k) or [] if x.get("id") == i), None)
    for s in ops.get("decisions_supersede") or []:
        d = find("decisions", (s or {}).get("id"))
        if d:
            d["state"], d["superseded_by"] = "被取代", s.get("by", "")
            touched.add(d["id"])
    for s in ops.get("numbers_supersede") or []:
        n = find("numbers", (s or {}).get("id"))
        if n:
            n["status"], n["replaced_by"], n["key"] = "被取代", s.get("by", ""), False
            n["why_changed"] = s.get("why_changed") or n.get("why_changed", "")
            touched.add(n["id"])
    for k_st, k, fld in (("pending_state", "pending", "state"), ("outputs_state", "outputs", "state"), ("dated_state", "dated", "status"),
                         ("runs_state", "runs", "status")):
        for s in ops.get(k_st) or []:
            x = find(k, (s or {}).get("id"))
            v = (s or {}).get(fld) or (s or {}).get("state") or (s or {}).get("status")
            if not x or not v:
                continue
            e = _ev(pk, s.get("turn"), s.get("quote"))
            if e.get("status") == "verified":   # a state change needs its own verified evidence
                x[fld] = v
                x["state_ev"] = e
                touched.add(x["id"])
    for k in ops.get("checklists_upsert") or []:
        if isinstance(k, dict) and k.get("id") and isinstance(k.get("items"), list):
            raw["checklists"] = [x for x in raw.get("checklists") or [] if x.get("id") != k["id"]] + [k]
            touched.add(k["id"])
    for k in ("bluf_hint", "decided_hint", "arc"):
        if ops.get(k):
            raw[k] = ops[k]
    return touched


def update(pk, raw, page, meta, costs, tier="quality"):
    """Incremental product mode. -> (raw, page, stats) or None when there is nothing new."""
    TI = TIERS[tier]
    through = meta.get("through") or 0
    new = [t for t in pk["turns"] if t["n"] > through]
    if not new:
        return None
    led = verify(pk, raw)
    open_asks = [a["id"] for a in led["asks"] if a.get("ok") and a.get("status") in ("进行中", "没做")]
    keep = set(open_asks) | {a["id"] for a in led["asks"][-(1 if TI["lite"] else 3):]}
    lo = new[0]["n"]
    mats = "\n".join(l for l in PK.materials_index(pk).splitlines()
                     if (m := re.search(r"\| #([\d,]+)", l)) and min(int(x) for x in m.group(1).split(",")) >= lo) or "（无）"
    ids = next_ids(raw)
    p = fill(T.UPDATE_TASK, through=through, ledger=ledger_compact(led, pk, keep, TI["lite"]), turns=PK.transcript(pk, new), materials=mats,
             next_A=ids["A"], next_D=ids["D"], next_P=ids["P"], next_O=ids["O"], next_N=ids["N"], next_T=ids["T"], next_R=ids["R"],
             core=T.CORE_RULES, things=T.THINGS_RULES)
    ops = llm.call_json(p, TI["ledger"], "update-ledger", 1, costs)
    (Path(meta.get("_cache") or core.cache_dir(pk["sid"])) / "update.ops.json").write_text(json.dumps(ops, ensure_ascii=False, indent=1), encoding="utf-8")
    touched = apply_update(pk, raw, ops)
    stats = {"new_turns": [t["n"] for t in new], "touched": sorted(touched), "ops": {k: len(v) for k, v in ops.items() if isinstance(v, list) and v}}
    if any(re.match(r"[PTK]\d", i) for i in touched):   # open tasks changed: link the same task written in two places again
        raw, stats["todo_merge"] = merge_todos(pk, raw, costs, TI["ledger"])
    led = verify(pk, raw)
    if not touched and not any(ops.get(k) for k in ("bluf_hint", "decided_hint", "arc")):
        stats["patched"] = False
        return raw, page, stats
    ix = index(led)
    delta = []
    for i in sorted(touched):
        it = ix.get(i)
        if not it:
            continue
        x = it[0]
        delta.append(f"{i} #{it[1]} " + " | ".join(str(x.get(k)) for k in ("ask", "kind", "status", "now", "t", "text", "q", "rec", "why", "owner", "state",
                                                                          "by", "label", "ref", "how", "quantity", "value", "scope", "includes", "what",
                                                                          "done_when", "title") if x.get(k)))
    asks_rows = page.get("asks") or []
    hit_rows = [r for r in asks_rows if {s.split(".")[0] for s in as_list(r.get("src"))} & touched] or asks_rows[-1:]
    keys = ("title", "lede", "now", "now_use", "entry", "keynums", "groups", "figs")
    if TI["lite"]:   # only what the delta can change
        keys = ("title", "lede", "now", "now_use") + (("entry",) if any(i.startswith("O") for i in touched) else ()) \
            + (("keynums",) if any(i.startswith("N") for i in touched) else ()) \
            + (("groups",) if any(re.fullmatch(r"A\d+", i) and i not in row_ids(page) for i in touched) else ())
    part = {k: page.get(k) for k in keys if page.get(k) is not None}
    part["asks（只列受影响的行和最后一行）"] = hit_rows + ([asks_rows[-1]] if asks_rows and asks_rows[-1] not in hit_rows else [])
    p2 = fill(T.PATCH_TASK, delta="\n".join(delta) or "（只有一句话草稿变了）", part=json.dumps(part, ensure_ascii=False, indent=0), rules=T.RULES, schema=T.SCHEMA)
    pt = llm.call_json(p2, TI["page"], "update-page", 1, costs)
    page = json.loads(json.dumps(page))
    for k in ("title", "lede", "now", "now_use", "entry", "keynums", "groups", "figs"):
        if pt.get(k) is not None:
            page[k] = pt[k]
    rm = set(pt.get("asks_remove") or [])
    rows = [r for r in page.get("asks") or [] if r.get("id") not in rm]
    by = {r.get("id"): i for i, r in enumerate(rows)}
    up = [r for r in pt.get("asks_upsert") or [] if isinstance(r, dict) and r.get("id")]
    for r in up:
        if r["id"] in by:
            rows[by[r["id"]]] = r
        else:
            rows.append(r)
    page["asks"] = rows
    stats.update(patched=True, rows_rewritten=len(up), rows_removed=len(rm), rows_reused=len(rows) - len(up))
    return raw, page, stats


# ---------------------------------------------------------------- resolve: ids -> turns, refs -> exact values

def flow_bad(s, lang="zh"):
    """Why a label of the conversation map breaks the page's wording rules ("" when it doesn't)."""
    leak = I18N.leak_reason(s, lang)
    if leak:
        return f"含{leak}：用{('英文' if I18N.lang_code(lang) == 'en' else '中文')}改写"
    for rx, what in ((CODE, "内部代号"), (VAGUE, "没解释的代号"), (INTERNAL, "整理用词")):
        m = rx.search(str(s or ""))
        if m:
            return f"有{what}「{m.group(0)}」：说人话"
    return ""


def flow_same(a, b):
    return same_todo(norm_todo(a), norm_todo(b))


def resolve(pk, led, page, flow=None):
    ix = index(led)
    B = blocks(pk, led, page.get("keynums"))
    asks_l = {a["id"]: a for a in led["asks"] if a.get("ok")}
    outs = {o["id"]: o for o in B["outputs"]}

    def turns_of(src):
        return sorted({ix[s][1] for s in as_list(src) if s in ix})

    def out_use(o):
        return use_of(pk, o["ref"], o["label"])

    t, l, n = head_text(page)
    res = {"title": t, "lede": l, "now": dict(n)}
    nu = []
    for u in (norm_use(x) for x in as_list(page.get("now_use"))):
        if u["ref"] in outs:
            nu.append(out_use(outs[u["ref"]]))
        elif ref_ok(pk, u["ref"]):
            nu.append(use_of(pk, u["ref"], u["label"]))
    entry_ids = [e for e in id_list(page.get("entry")) if e in outs][:4]
    in_entry = {use_of(pk, outs[e]["ref"])["v"] for e in entry_ids if use_of(pk, outs[e]["ref"])}
    res["now_use"] = [u for u in nu if u and u["v"] not in in_entry][:2]   # 马上能用 already has it
    res["entry"] = [{"id": e, "label": outs[e]["label"], "how": outs[e]["how"], "use": out_use(outs[e])} for e in entry_ids]
    vkey = lambda u: (u or {}).get("kind", "") + ":" + re.sub(r"\s+", " ", str((u or {}).get("v") or "")).strip().rstrip("/")
    seen_v = {vkey(e["use"]) for e in res["entry"]}
    res["outputs"] = []
    for o in B["outputs"]:
        u = out_use(o)
        if o["id"] in entry_ids or vkey(u) in seen_v:
            continue
        seen_v.add(vkey(u))
        res["outputs"].append(dict(o, use=u))
    label_of = {vkey(e["use"]): e["label"] for e in res["entry"] + res["outputs"] if e.get("label")}
    sq = lambda x: re.sub(r"\s+", " ", str(x or "")).strip()
    for t in B["todos"]:
        blob_t = sq(" ".join(str(t.get(k) or "") for k in ("text", "how", "note", "rec")))
        for coll in ("entry", "outputs"):
            keep = []
            for e in res[coll]:
                u = e.get("use") or {}
                if u.get("kind") == "cmd" and len(sq(u.get("v"))) >= 6 and sq(u.get("v")) in blob_t and len(t.setdefault("use", [])) < 2:
                    t["use"].append(dict(u, label=e.get("label") or u.get("label", "")))
                else:
                    keep.append(e)
            res[coll] = keep
    for k in ("todos", "todo_tables", "todos_ai", "todo_labels", "runs", "decisions", "decisions_more", "decisions_minor", "decisions_old"):
        res[k] = B[k]
    res["keynums"] = main_keynums(page, pk, led, B)
    cited = {r for x in page.get("asks") or [] if not x.get("superseded") for r in REF.findall(" ".join([str(x.get("result") or "")] + [str(p) for p in as_list(x.get("points"))])) if r.startswith("D")}
    vis, more = list(res["decisions"]), list(res["decisions_more"])
    for d in [d for d in more if d["id"] in cited]:
        if len(vis) >= DEC_MAX + 2:
            drop = next((v for v in reversed(vis) if not v["top"] and v["id"] not in cited), None)
            if not drop:
                break
            vis.remove(drop)
            more.append(drop)
        more.remove(d)
        vis.append(d)
    order = {d["id"]: i for i, d in enumerate(B["decisions"] + B["decisions_more"])}
    res["decisions"] = sorted(vis, key=lambda d: (not d["top"], d["turns"][0] if not d["top"] else order[d["id"]]))
    res["decisions_more"] = sorted(more, key=lambda d: d["turns"][0])
    lab = dict(B["dec_labels"])   # numbers follow what you see: ①… down the visible list, then the folded ones
    for i, d in enumerate(res["decisions"] + res["decisions_more"]):
        d["no"] = lab[d["id"]] = CIRC[i] if i < len(CIRC) else f"({i + 1})"
    for d in res["decisions_old"]:
        if d.get("by_id"):
            d["by"] = lab.get(d["by_id"], d["by"])
    res["dec_labels"] = lab
    ids = row_ids(page)
    figs = {}
    for g in as_list(page.get("figs")):
        fg, _ = clean_fig(g, pk, ids)
        if fg:
            figs.setdefault(fg["attach"], []).append(fg)
    asks = []
    for x in page.get("asks") or []:
        y = {k: x.get(k) for k in ("id", "ask", "result", "points", "superseded")}
        la = [asks_l[s.split(".")[0]] for s in as_list(x.get("src")) if s.split(".")[0] in asks_l]
        own = asks_l.get(x.get("id"))
        y["kind"] = (own or {}).get("kind", "")
        y["now"] = (own or {}).get("now", "") if x.get("superseded") and (own or {}).get("status") == "被取代" else ""
        y["ask_turn"] = (own["ev"]["turn"] if own else min((a["ev"]["turn"] for a in la), default=0)) or (turns_of(x.get("src"))[:1] or [0])[0]
        y["turns"] = turns_of(x.get("src"))
        y["use"] = [dict(u, label=label_of.get(vkey(u), u.get("label"))) for u in (use_of(pk, v["ref"], v["label"]) for v in (norm_use(z) for z in as_list(x.get("use"))) if ref_ok(pk, v["ref"])) if u]
        y["more"] = [{"t": m.get("t", ""), "turns": turns_of(m.get("src"))} for m in as_list(x.get("more")) if isinstance(m, dict) and m.get("t")]
        y["figs"] = [dict(g, rows=[{k: v for k, v in r.items() if k != "src"} | {"turns": turns_of(r.get("src"))} for r in g["rows"]]) for g in figs.get(x.get("id"), [])]
        asks.append(y)
    asks.sort(key=lambda a: a["ask_turn"])
    for i, a in enumerate(asks):   # every turn belongs to exactly one row: its ask turn up to the next row's ask turn
        nxt = asks[i + 1]["ask_turn"] if i + 1 < len(asks) else pk["through"] + 1
        a["span"] = [a["ask_turn"], max(a["ask_turn"], nxt - 1)]
    if asks:
        asks[0]["span"][0] = 1
    res["asks"] = asks
    at = {a["id"]: a["ask_turn"] for a in asks}
    gs = [dict(g, rows=sorted(g["rows"], key=lambda r: at.get(r, 0))) for g in norm_groups(page)]
    gs.sort(key=lambda g: (not g["main"], min((at.get(r, 0) for r in g["rows"]), default=0)))
    res["groups"] = gs
    sp = pk.get("spend")
    if sp:
        lt = PK.local(sp["ts"]) if sp.get("ts") else None
        res["spend"] = {"credits": sp["credits"], "at": lt.strftime("%m-%d %H:%M") if lt else "", "status": sp.get("status", ""),
                        "scope": I18N.tr(pk.get("lang"), "spend_scope")}
    end = PK.local(pk.get("end_ts") or "") if pk.get("end_ts") else None
    res["end"] = end.strftime("%Y-%m-%d") if end else ""
    # numbers that changed a decision must be visible: if neither a key number nor any visible text carries one, it
    # goes into its decision's "为什么" (deterministic, so it can't stay folded)
    vis = re.sub(r"[,，\s]", "", json.dumps({k: res[k] for k in ("title", "lede", "keynums", "decisions")}, ensure_ascii=False)
                 + json.dumps([x for x in res["todos"] if not x["fold"]], ensure_ascii=False)
                 + " ".join(f"{a['result']} {' '.join(a.get('points') or [])}" for a in asks if not a.get("superseded"))
                 + json.dumps([g for a in asks for g in a.get("figs") or []], ensure_ascii=False))
    added = []
    for nn in led.get("numbers") or []:
        if not nn.get("ok") or nn.get("status") != "当前":
            continue
        toks = [x.replace(",", "") for x in re.findall(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?", nn.get("value") or "") if len(x.replace(",", "")) >= 2]
        if toks and toks[0] not in vis:
            d = next((d for d in res["decisions"] if d["id"] == nn.get("for")), None)
            if d:
                d.setdefault("basis", []).append(f"{nn.get('quantity', '')} {nn.get('value', '')}".strip())
                added.append(nn["id"])
                vis += toks[0]
    res["numbers_added_to_why"] = added
    res["flow"] = FL.link(flow, res, led, same=flow_same) if flow else None
    return res


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sid")
    ap.add_argument("--stage", default="full", choices=["full", "audit-state", "revise", "update", "render", "figs", "fix", "flow", "flow-check", "flow-fix"])
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--feedback", help="text file, one must-fix item per line (reader suggestions, reviewer notes)")
    ap.add_argument("--label", default="", help="name of the page version this run produces (kept as cache/page.<label>.json)")
    ap.add_argument("--tier", default="quality", choices=list(TIERS), help="model tier: the models of a full build, and of the update stage")
    ap.add_argument("--cache", help="use this cache dir and write the page data there (nothing is published)")
    ap.add_argument("--upto", type=int, help="experiment: pretend the conversation ended after turn N (needs --cache)")
    a = ap.parse_args()
    if a.upto and not a.cache:
        ap.error("--upto needs --cache (an experiment must not overwrite the published page)")
    if a.upto and a.stage not in ("full", "update", "render"):
        ap.error("--upto works with --stage full / update / render")
    cache = Path(a.cache) if a.cache else core.cache_dir(a.sid)
    cache.mkdir(parents=True, exist_ok=True)
    costs_p, meta_p = cache / "costs.json", cache / "meta.json"
    costs_all = json.loads(costs_p.read_text(encoding="utf-8")) if costs_p.exists() else []
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
    # a page keeps the language it was first built in, unless the switch file or the settings name one
    pk = PK.build(a.sid, idmap_path=cache / "ids.json", upto=a.upto, lang=None if a.stage == "full" else meta.get("lang"))
    meta["_cache"] = str(cache)
    meta["lang"] = llm.LANG = pk["lang"]
    if a.stage == "full":
        llm.MODEL = TIERS[a.tier]["page"]
    costs, log = [], []
    t0 = time.time()
    ld = lambda n: json.loads((cache / n).read_text(encoding="utf-8"))
    sv = lambda n, o: (cache / n).write_text(json.dumps(o, ensure_ascii=False, indent=1), encoding="utf-8")
    stats = {}
    flow_p = cache / "flow.json"
    flow = json.loads(flow_p.read_text(encoding="utf-8")) if flow_p.exists() else None
    flow_bad_for_lang = lambda s: flow_bad(s, pk.get("lang"))
    if a.stage == "full":
        raw = extract(pk, costs)
        sv("ledger.raw0.json", raw)
        raw, st = audit_state(pk, raw, costs)
        stats["state_audit"] = st
        raw, stats["todo_merge"] = merge_todos(pk, raw, costs)
        sv("ledger.raw.json", raw)
        led = verify(pk, raw)
        fx = ThreadPoolExecutor(1)   # the conversation map needs only the ledger: it runs alongside the page work
        f_flow = fx.submit(FL.build, pk, led, llm.call_json, costs, T, None, flow_bad_for_lang)
        page = write(pk, led, costs)
        sv("page.0.json", page)
        page = draw_figs(pk, led, sanitize(page, led, pk), costs, log)
        figs = page.get("figs") or []
        for r in range(1, a.rounds + 1):
            page, st = revise(pk, led, sanitize(page, led, pk), [], r, costs)
            page = keep_figs(page, figs)
            log.append(st)
            print("revise", st, flush=True)
        page = fix_rows(pk, led, page, costs, log)
        page = finalize(page, led, pk, log)
        flow, stats["flow"] = f_flow.result()
        fx.shutdown()
        meta["through"] = pk["through"]
        base = 0.0
    else:
        raw = ld("ledger.raw.json")
        page = ld("page.json")
        base = meta.get("version_cost", 0.0)
        if a.stage == "flow":   # redo only the conversation map, on the cached ledger
            flow, stats["flow"] = FL.build(pk, verify(pk, raw), llm.call_json, costs, T, None, flow_bad_for_lang)
        elif a.stage == "flow-check":   # the stored model output checked again with the current rules, no model call
            if flow:
                flow, stats["flow"] = FL.recheck(pk, flow, verify(pk, raw), flow_bad_for_lang)
        elif a.stage == "flow-fix":   # the same, plus one repair call for whatever the check flags
            if flow:
                flow, stats["flow"] = FL.refix(pk, flow, verify(pk, raw), llm.call_json, costs, T, None, flow_bad_for_lang)
        elif a.stage == "audit-state":
            raw, st = audit_state(pk, raw, costs)
            stats["state_audit"] = st
            raw, stats["todo_merge"] = merge_todos(pk, raw, costs)
            sv("ledger.raw.json", raw)
        elif a.stage == "fix":
            if "todo_merge" not in raw:
                raw, stats["todo_merge"] = merge_todos(pk, raw, costs)
                sv("ledger.raw.json", raw)
            led = verify(pk, raw)
            page = fix_rows(pk, led, page, costs, log)
            page = finalize(page, led, pk, log)
        elif a.stage == "figs":
            led = verify(pk, raw)
            page = draw_figs(pk, led, sanitize(page, led, pk), costs, log)
            page = finalize(page, led, pk, log)
        elif a.stage == "revise":
            led = verify(pk, raw)
            must = [l.strip() for l in Path(a.feedback).read_text(encoding="utf-8").splitlines() if l.strip()] if a.feedback else []
            figs = page.get("figs") or []
            for r in range(1, a.rounds + 1):
                page, st = revise(pk, led, sanitize(page, led, pk), must if r == 1 else [], r, costs)
                page = keep_figs(page, figs)
                log.append(st)
                print("revise", st, flush=True)
            page = fix_rows(pk, led, page, costs, log)
            page = finalize(page, led, pk, log)
        elif a.stage == "update":
            res = update(pk, raw, page, meta, costs, a.tier)
            if res is None:
                print("up to date through", meta.get("through"))
                return
            raw, page, stats = res
            sv("ledger.raw.json", raw)
            led = verify(pk, raw)
            new_t = [n for n in FL.steps(pk) if n > (meta.get("through") or 0)]
            if flow and new_t:
                flow, stats["flow"] = FL.update(pk, flow, led, new_t, llm.call_json, costs, T, model=TIERS[a.tier]["ledger"], bad=flow_bad_for_lang)
            elif not flow:
                flow, stats["flow"] = FL.build(pk, led, llm.call_json, costs, T, TIERS[a.tier]["ledger"], flow_bad_for_lang)
            page = fix_rows(pk, led, page, costs, log, model=TIERS[a.tier]["fix"], passes=1 if TIERS[a.tier]["lite"] else 2)
            page = finalize(page, led, pk, log)
            meta["through"] = pk["through"]
            stats["tier"] = a.tier
    led = verify(pk, raw)
    sv("ledger.json", led)
    sv("page.json", page)
    if flow:
        sv("flow.json", flow)
    if a.label:
        sv(f"page.{a.label}.json", page)
    res = resolve(pk, led, page, flow)
    run_cost = round(sum(c["credits"] or 0 for c in costs), 2)
    for c in costs:
        c["label"] = a.label or a.stage
    costs_all += costs
    costs_p.write_text(json.dumps(costs_all, ensure_ascii=False, indent=1), encoding="utf-8")
    meta["version_cost"] = round(base + run_cost, 2)
    meta.setdefault("versions", {})[a.label or a.stage] = {"stage": a.stage, "cost": run_cost, "version_cost": meta["version_cost"],
                                                         "secs": round(time.time() - t0, 1), "through": meta.get("through")}
    meta.pop("_cache", None)
    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    iss = lint(page, led, pk)
    l_core, l_things = ledger_lint(pk, led)
    out = {"schema": SCHEMA_NAME, "sid": a.sid, "lang": pk["lang"], "through": meta.get("through") or pk["through"], "span": pk["span"],
           "generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": llm.MODEL, "label": a.label, "page": res, "lint": iss,
           "ledger_lint": l_core + l_things, "verify": led["verify"], "log": log, "stats": stats,
           "cost": {"this_run": run_cost, "this_run_calls": costs, "this_version": meta["version_cost"],
                    "all_runs": round(sum(c["credits"] or 0 for c in costs_all), 2), "secs": round(time.time() - t0, 1)}}
    (cache / "digest.json" if a.cache else PK.out_path(pk)).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("verify:", led["verify"], "| stats:", json.dumps(stats, ensure_ascii=False)[:600])
    print("lint:", len(iss), iss[:12])
    print("ledger lint:", len(l_core + l_things), (l_core + l_things)[:8])
    print("cost this run:", run_cost, "| this version:", meta["version_cost"], "| all runs:", out["cost"]["all_runs"], "| secs", out["cost"]["secs"])


def _main_logged():
    """Run main(); if it crashes, still append the calls it already paid for to the cost ledger."""
    paid = []
    orig = llm.call_json

    def tracked(prompt, model=None, tag="", retries=1, costs=None, timeout=1500):
        if costs is not None:
            paid.append(costs)
        return orig(prompt, model, tag, retries, costs, timeout)
    llm.call_json = tracked
    try:
        main()
    except BaseException:
        sid = next((x for x in sys.argv[1:] if not x.startswith("-")), "")
        cdir = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == "--cache"), None)
        lost = [c for lst in {id(x): x for x in paid}.values() for c in lst]
        if sid and lost:
            cp = (Path(cdir) if cdir else core.cache_dir(sid)) / "costs.json"
            allc = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else []
            known = {(c["stage"], c["secs"]) for c in allc}
            allc += [dict(c, label="crashed") for c in lost if (c["stage"], c["secs"]) not in known]
            cp.write_text(json.dumps(allc, ensure_ascii=False, indent=1), encoding="utf-8")
        raise


if __name__ == "__main__":
    _main_logged()
