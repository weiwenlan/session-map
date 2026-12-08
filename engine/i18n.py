"""Small, deterministic language helpers shared by the page writer and flow checks.

The ledger keeps its stable Chinese enum values for compatibility.  This module
only translates text that the program itself adds to the reader-facing page and
provides the display-width / English-leak rules used by the lint passes.
"""
import re


CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
CJK_PUNCT = re.compile(r"[，。；：、（）「」『』【】]")
URL = re.compile(r"https?://[^\s<>'\"`]+", re.I)
CODE = re.compile(r"`[^`\n]*`|(?:^|[\s(])(?:python3?|node|bash|sh|zsh|curl|npm|git|cd|ls|cp|mv|open)\b[^\n]*", re.I)
PATH = re.compile(r"(?<!\w)(?:~|/Users/|/home/|[A-Za-z]:[\\/])[^ \t\n<>'\"`]+")


TEXT = {
    "zh": {
        "file": "文件",
        "directory": "目录",
        "check_running": "确认「{name}」还在不在跑",
        "semi": "；",
        "figure_rows": "（图里 {n} {unit}）",
        "folded_row": "你问「{ask}」→ {result}",
        "spend_scope": "这段对话本身的累计（不含它另开的 session，也不含整理本页的花费）",
    },
    "en": {
        "file": "File",
        "directory": "directory",
        "check_running": "Check whether {name} is still running",
        "semi": "; ",
        "figure_rows": "({n} {unit} shown)",
        "folded_row": "You asked “{ask}” → {result}",
        "spend_scope": "Conversation total (excluding other sessions and this page's build)",
    },
}


def lang_code(lang):
    return "en" if str(lang or "").lower() == "en" else "zh"


def tr(lang, key, **values):
    s = TEXT[lang_code(lang)].get(key, key)
    for k, v in values.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def width(value):
    """Approximate reader-facing display width in Chinese-character units."""
    s = re.sub(r"\s+", "", str(value or ""))
    return round(sum(1 if ord(ch) >= 0x2E80 else 0.55 for ch in s), 1)


def join(values, lang, sep=None):
    if sep is not None:
        return str(sep).join(str(v) for v in values)
    return tr(lang, "semi").join(str(v) for v in values if str(v).strip())


def _without_ignored(value):
    s = str(value or "")
    s = URL.sub(" ", s)
    s = CODE.sub(" ", s)
    s = PATH.sub(" ", s)
    return s


def leak_reason(value, lang):
    """Return a short deterministic lint reason for English reader text, or ''.

    Verbatim quote fields are not passed here.  URLs, paths, and code/command
    snippets are deliberately removed because they are allowed to retain their
    original spelling.
    """
    if lang_code(lang) != "en":
        return ""
    s = _without_ignored(value)
    if CJK.search(s):
        return "中文文字"
    if CJK_PUNCT.search(s):
        return "中文标点"
    return ""
