"""Checks of the conversation map's program side (flow.check / flow.link) on a small made-up conversation."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import flow as FL  # noqa: E402


def turn(n, frm, user, answer, forms=()):
    return {"n": n, "from": frm, "local": f"12-01 10:{n:02d}", "user": user, "answer": answer, "forms": list(forms)}


PK = {"turns": [
    turn(1, "user", "帮我挑个画图工具", "有三个：Mermaid、PlantUML、Graphviz。要不要两个都装上对比一下？"),
    turn(2, "user", "继续", "好的，继续查。"),
    turn(3, "user", "就用 Mermaid 吧", "装好了 Mermaid。"),
    turn(4, "agent", "子会话回报：跑完了", "子会话跑完了。旧的 Docker 镜像占 4GB，留着还是删？"),
    turn(5, "user", "换个话题，西班牙语怎么学", "推荐三个网站。"),
    turn(6, "subagent", "调研提示", ""),
    turn(7, "user", "回头看看 PlantUML", "PlantUML 能出时序图。"),
    turn(8, "agent", "子会话回报", "做完了。", forms=[{"q": "下一步选哪个？", "fields": ["下一步"], "opts": {"下一步": ["做成网页", "先停"]}, "a": "下一步: 做成网页"}]),
]}
LED = {"asks": [{"id": "A1", "ok": True, "ev": {"turn": 1}, "ask": "挑画图工具", "facts": []}], "decisions": []}


def raw():
    return {"topics": [{"id": "t1", "name": "画图工具", "main": True}, {"id": "t2", "name": "西班牙语"}],
            "lines": [{"id": "L1", "topic": "t1", "name": "挑工具", "from": None},
                      {"id": "L2", "topic": "t1", "name": "PlantUML", "from": 1},
                      {"id": "L3", "topic": "t2", "name": "网站", "from": 3},   # another topic's step: grows from the topic
                      {"id": "L4", "topic": "t1", "name": "做网页", "from": 7}],
            "nodes": [
                {"turn": 1, "line": "L1", "label": "挑个画图工具", "out": "列了三个", "edge": "开头", "merged": [2],
                 "options": [{"text": "Mermaid", "turn": 1, "quote": "Mermaid、PlantUML、Graphviz", "status": "走了", "by": 3},
                             {"text": "PlantUML", "turn": 1, "quote": "有三个：Mermaid、PlantUML", "status": "走了", "by": 7},
                             {"text": "编出来的选项", "turn": 1, "quote": "对话里没有这句话哦哦哦", "status": "没聊"},
                             {"text": "删旧镜像", "turn": 4, "quote": "旧的 Docker 镜像占 4GB，留着还是删", "status": "没聊"}]},
                {"turn": 3, "line": "L1", "label": "就用 Mermaid", "out": "装好了", "edge": "选了选项"},
                {"turn": 4, "line": "L1", "label": "子会话的回报", "out": "x", "edge": "接着聊"},
                {"turn": 5, "line": "L3", "label": "西班牙语怎么学", "out": "三个网站", "edge": "接着聊"},
                {"turn": 7, "line": "L2", "label": "回头看 PlantUML", "out": "能出交互图", "edge": "回到旧话题"},
                {"turn": 8, "line": "L4", "label": "选做成网页", "out": "在做", "edge": "选了选项",
                 "options": [{"text": "先停", "turn": 8, "quote": "先停", "status": "放弃"}]},
            ]}


class FlowCheck(unittest.TestCase):
    def setUp(self):
        self.flow, self.issues, self.stats = FL.check(PK, raw(), LED)
        self.by = {x["turn"]: x for x in self.flow["nodes"]}

    def test_only_user_steps_are_nodes(self):
        self.assertNotIn(4, self.by)              # a sub-session's report is never a step
        self.assertIn(8, self.by)                 # a form answer on a report turn is
        self.assertEqual(self.by[1]["merged"], [2])  # "继续" folds into the step before it

    def test_options_must_be_quoted_from_the_answer(self):
        texts = [o["text"] for o in self.by[1]["options"]]
        self.assertNotIn("编出来的选项", texts)
        self.assertEqual(self.stats["option_unverified"], 1)

    def test_option_hangs_on_the_step_before_its_turn(self):
        self.assertIn("删旧镜像", [o["text"] for o in self.by[3]["options"]])   # offered on #4, after step #3

    def test_taken_options_and_ids(self):
        o = {o["text"]: o for o in self.by[1]["options"]}
        self.assertEqual((o["Mermaid"]["status"], o["Mermaid"]["by"]), ("走了", 3))
        self.assertEqual((o["PlantUML"]["status"], o["PlantUML"]["by"]), ("走了", 7))   # picked up later by a return
        self.assertEqual(o["Mermaid"]["id"], "F1.o1")

    def test_lines_and_topics(self):
        self.assertEqual(self.by[7]["line"], "L2")
        self.assertEqual(self.flow["lines"]["L2"]["from"], 1)       # a line grows out of an earlier step of its topic
        self.assertIsNone(self.flow["lines"]["L3"]["from"])         # ... never out of another topic's step
        self.assertEqual(self.by[7]["parent"], 1)                   # the first step of a line hangs on its fork point
        self.assertEqual(self.by[5]["edge"], "换话题")              # the first step of a new topic is a topic switch
        self.assertEqual(self.flow["main"], "t1")

    def test_link(self):
        res = {"asks": [{"id": "A1", "ask_turn": 1}], "todos": [{"no": 1, "text": "旧的 Docker 镜像占 4GB，删不删", "turns": [4]}], "todo_tables": []}
        L = FL.link(self.flow, res, LED)
        self.assertEqual([n["id"] for n in L["nodes"]], ["F1", "F3", "F5", "F7", "F8"])
        self.assertEqual(L["nodes"][0]["asks"], ["A1"])
        self.assertEqual(L["now"], "F8")
        old_image = next(o for o in L["open"] if o["text"] == "删旧镜像")
        self.assertEqual(old_image["todo"], 1)     # an open branch that is also a to-do points there
        self.assertEqual(L["order"], ["t1", "t2"])
        self.assertEqual(L["lines"]["L2"]["from"], "F1")
        by = {n["id"]: n for n in L["nodes"]}
        self.assertTrue(by["F7"]["gap"])        # steps came in between: the connector is dashed
        self.assertFalse(by["F3"]["gap"])


STAIR_PK = {"turns": [turn(n, "user", f"第 {n} 步", f"回答 {n}") for n in range(1, 6)]}


def stair_raw(edge3="接着聊"):
    # four lines, each hung on the step right before its first step: drawn, one slanted line again
    return {"topics": [{"id": "t1", "name": "做页面", "main": True}],
            "lines": [{"id": "L1", "topic": "t1", "name": "起步", "from": None}, {"id": "L2", "topic": "t1", "name": "版式", "from": 1},
                      {"id": "L3", "topic": "t1", "name": "配图", "from": 2}, {"id": "L4", "topic": "t1", "name": "链接", "from": 3}],
            "nodes": [{"turn": 1, "line": "L1", "label": "做个页面", "out": "做好了", "edge": "开头"},
                      {"turn": 2, "line": "L2", "label": "改版式", "out": "改了", "edge": "接着聊"},
                      {"turn": 3, "line": "L3", "label": "加配图", "out": "加了", "edge": edge3},
                      {"turn": 4, "line": "L4", "label": "补链接", "out": "补了", "edge": "否定纠正"},
                      {"turn": 5, "line": "L4", "label": "再补链接", "out": "补了", "edge": "接着聊"}]}


class Staircase(unittest.TestCase):
    def test_flagged_and_fixed(self):
        flow, issues, _ = FL.check(STAIR_PK, stair_raw(), {"asks": [], "decisions": []})
        st = [i for i in issues if i["what"] == "stair"]
        self.assertEqual(st[0]["lines"], ["L2", "L3", "L4"])
        calls = []
        def call(p, model, tag, n, costs):   # the repair call moves two lines to the step the page was made at
            calls.append(p)
            return {"lines": [{"id": "L3", "from": 1}, {"id": "L4", "from": None}]}
        raw2 = FL.fix(STAIR_PK, flow, issues, call, [], type("P", (), {"FLOW_FIX_TASK": "{transcript}{flow}{items}"}))
        self.assertIn("L3「配图」", calls[0])
        f2, issues2, _ = FL.check(STAIR_PK, raw2, {"asks": [], "decisions": []})
        self.assertEqual((f2["lines"]["L3"]["from"], f2["lines"]["L4"]["from"]), (1, None))
        self.assertFalse([i for i in issues2 if i["what"] == "stair"])

    def test_an_option_taken_there_is_not_a_stair(self):
        _, issues, _ = FL.check(STAIR_PK, stair_raw("选了选项"), {"asks": [], "decisions": []})
        self.assertFalse([i for i in issues if i["what"] == "stair"])   # only two lines left on the step before


class UpdateRepairsOnlyWhatIsNew(unittest.TestCase):
    """An incremental update sends only the issues its new turns brought to the repair call: a staircase the tree
    already had (and the full build's repair kept) is not paid for again on every update."""
    PK6 = {"turns": STAIR_PK["turns"] + [turn(6, "user", "第 6 步", "回答 6")]}
    P = type("P", (), {"FLOW_UPDATE_TASK": "{flow}{transcript}", "FLOW_FIX_TASK": "{transcript}{flow}{items}"})

    def run_update(self, new_node, lines=()):
        flow, issues, _ = FL.check(STAIR_PK, stair_raw(), {"asks": [], "decisions": []})
        self.assertTrue([i for i in issues if i["what"] == "stair"])      # the old tree has a staircase
        tags = []
        def call(p, model, tag, n, costs):
            tags.append(tag)
            return {"nodes": [new_node], "lines": list(lines)} if tag == "flow-update" else {}
        f2, out = FL.update(self.PK6, flow, {"asks": [], "decisions": []}, [6], call, [], self.P)
        return tags, f2, out

    def test_an_old_staircase_is_not_repaired_again(self):
        tags, f2, out = self.run_update({"turn": 6, "line": "L4", "label": "又补一处", "out": "补了", "edge": "接着聊"})
        self.assertEqual(tags, ["flow-update"])
        self.assertEqual(out["issues_old"], 1)
        self.assertEqual([x["turn"] for x in f2["nodes"]][-1], 6)
        self.assertTrue([i for i in out["issues_left"] if i["what"] == "stair"])   # still reported, just not paid for

    def test_a_new_line_on_the_step_before_is_repaired(self):
        tags, _, _ = self.run_update({"turn": 6, "line": "L5", "label": "加目录", "out": "加了", "edge": "接着聊"},
                                     [{"id": "L5", "topic": "t1", "name": "目录", "from": 5}])
        self.assertEqual(tags, ["flow-update", "flow-update-fix"])


if __name__ == "__main__":
    unittest.main()
