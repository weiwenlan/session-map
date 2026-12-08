#!/usr/bin/env python3
"""Render a conversation's page data (<data>/sessions/<id>/digest.json) into its static page (page.html next to it).

    python render.py <sid> [--data f.json] [--out page.html]

Data is embedded (<script id="alt-data" type="application/json">). At run time the page only calls the local page
server: /api/session (the original turns behind #n), /api/open (links in the Copilot app panel) and /api/alive (is a
local page still up). Materials for each question row come from links.py, deterministically, by turn span.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import pack as PK  # noqa: E402


def mats_by_ask(pk, asks):
    def owner(turns):
        t = min(turns or [0]) or 0
        for a in asks:
            if a["span"][0] <= t <= a["span"][1]:
                return a["id"]
        return asks[-1]["id"] if asks else None
    out = {a["id"]: {"links": [], "research": [], "tables": [], "files": []} for a in asks}
    for l in pk["links"]:
        if (o := owner(l["turns"])):
            out[o]["links"].append({k: l[k] for k in ("url", "title", "host", "turns", "context", "local")})
    for l in pk["research"]:
        if (o := owner(l["turns"])):
            out[o]["research"].append({"url": l["url"], "title": l["title"], "host": l["host"], "turns": l["turns"][:3], "context": "", "local": False})
    for t in pk["tables"]:
        if (o := owner([t["turn"]])):
            out[o]["tables"].append(t)
    for f in pk["files"]:
        if (o := owner(f["turns"])):
            out[o]["files"].append({"display": f["display"], "how": f["how"], "turns": f["turns"][:6], "is_dir": f["is_dir"]})
    return out


def regen_cmd(sid):
    """The command that rebuilds this page from scratch, for the page footer."""
    py = "py -3" if core.WINDOWS else "python3"
    return f'{py} "{HERE / "sd.py"}" rebuild {sid}'


def build(sid, data=None, out=None):
    d = json.loads((Path(data) if data else core.data_path(sid)).read_text(encoding="utf-8"))
    pk = PK.build(sid, idmap_path=core.cache_dir(sid) / "ids.json", lang=d.get("lang"))
    page = d["page"]
    data = {"sid": sid, "lang": d.get("lang") or pk["lang"], "through": d["through"], "n_turns": len(pk["turns"]),
            "span": d.get("span") or pk["span"], "page": page, "mats": mats_by_ask(pk, page.get("asks") or []),
            "forms": {str(t["n"]): [{"q": x["q"], "a": x["a"]} for x in t["forms"]] for t in pk["turns"] if t["forms"]},
            "turns_meta": {str(t["n"]): {"from": t["from"], "local": t["local"]} for t in pk["turns"]},
            "totals": {"links": len(pk["links"]), "tables": len(pk["tables"]), "files": len(pk["files"]), "research": len(pk["research"])},
            "cost": {k: v for k, v in (d.get("cost") or {}).items() if k != "this_run_calls"}, "generated": d.get("generated", ""),
            "model": d.get("model", ""), "label": d.get("label", ""), "schema": d.get("schema", ""),
            "regen": regen_cmd(sid), "app": {"name": core.APP, "version": core.VERSION}}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (HERE / "template.html").read_text(encoding="utf-8").replace("__DATA__", blob)
    p = Path(out) if out else core.page_path(sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    for i in range(20):   # the server never serves a half-written page
        try:
            tmp.replace(p)
            break
        except PermissionError:   # Windows: the server is reading the old page right now
            if i == 19:
                raise
            import time
            time.sleep(0.1)
    return p


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("sid")
    ap.add_argument("--data", help="page data file (default: <data>/sessions/<id>/digest.json)")
    ap.add_argument("--out", help="write the page here instead of <data>/sessions/<id>/page.html")
    a = ap.parse_args()
    p = build(a.sid, a.data, a.out)
    print(p, p.stat().st_size, "bytes", "->", core.page_url(a.sid))
