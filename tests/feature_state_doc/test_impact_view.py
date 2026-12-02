"""PlantUML 도식 조각(impact_view): component 묶음·색·연결 라벨·시험 표시·폴더 접기, activity 이전/이후, 렌더 실패 대체."""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
import impact_view as iv  # noqa: E402


def node(nid, level, asm="Game", file=None, tested=False):
    return {"id": nid, "label": nid, "level": level, "asm": asm, "file": file or f"A/{nid}/{nid}.cs", "tested": tested, "refs": [f"X.cs:1  {nid}"], "uses": []}


RES = {"files": {"A/Mail/Mail.cs": 3}, "added": ["A/MailView/MailView.cs"],
       "nodes": [node("Mail", 0, tested=True), node("MailView", 0), node("Box", 1, asm="UI")],
       "edges": [{"from": "Box", "to": "Mail", "kind": "event"}, {"from": "MailView", "to": "Mail", "kind": "call"}]}


class Puml(unittest.TestCase):
    def test_file_diagram_merges_and_bundles(self):
        res = {"files": {}, "added": [], "nodes": [node("Mail", 0, tested=True), node("Box", 1), node("Port", 0, file="A/Port/Port.cs")],
               "edges": [{"from": "Box", "to": "Mail", "kind": "call"}, {"from": "Box", "to": "Mail", "kind": "ref"},
                         {"from": "Mail", "to": "Port", "kind": "event"}]}
        src, drawn = iv.file_puml(res, "A/Mail/Mail.cs")
        self.assertEqual(src.count(iv.ARROW["call"]), 1, "같은 두 노드 사이 선은 하나(호출이 참조를 이김)")
        self.assertNotIn(iv.ARROW["ref"], src)
        self.assertIn(iv.ARROW["event"], src, "선 모양으로 종류 구분")
        self.assertNotIn(" : ", src, "선 라벨 없음")
        self.assertNotIn("<<시험>>", src, "꼬리표 대신 테두리")
        self.assertIn("[✓ Mail] as n0 " + iv.COLOR_CHANGED + ";line:green;line.bold", src)
        self.assertIn(iv.COLOR_IMPACT + ";line:red;line.bold", src, "시험 없는 영향 노드는 빨간 테두리")
        self.assertIn("left to right direction", src)
        hub = {"files": {}, "added": [], "nodes": [node("Mail", 0)] + [node(f"U{i}", 1) for i in range(9)],
               "edges": [{"from": f"U{i}", "to": "Mail", "kind": "call"} for i in range(9)]}
        src, drawn = iv.file_puml(hub, "A/Mail/Mail.cs")
        self.assertIn("쓰는 곳 9개", src, "많이 쓰이는 노드는 묶음 하나로")
        self.assertNotIn("[U0]", src)
        self.assertEqual(len(drawn), 10, "묶은 노드도 아래 표에는 나옴")

    def test_transitive_reduction_and_summary(self):
        pairs = {("A", "B"): "call", ("B", "C"): "call", ("A", "C"): "call"}
        self.assertEqual(set(iv.reduce_transitive(pairs)), {("A", "B"), ("B", "C")})
        summ = iv.summary_puml(RES)
        self.assertIn("바뀜 2 · 영향 0", summ)
        self.assertIn(": 1", summ, "어셈블리 사이 연결 수")

    def test_flow_before_after(self):
        nodes = iv.flow_nodes(RES)
        before, after = iv.flow_puml(RES, nodes, False), iv.flow_puml(RES, nodes, True)
        self.assertNotIn("MailView", before, "이번에 추가된 파일은 이전 판에 없음")
        self.assertIn(f":MailView; <<{iv.COLOR_NEW}>>", after)
        self.assertIn('partition "화면"', after)

    def test_render_fallback_and_keep(self):
        bad = lambda *a, **k: SimpleNamespace(returncode=1, stdout="")
        out = iv.diagram("@startuml\nA->B\n@enduml", run=bad)
        self.assertIn("<pre><code>@startuml", out, "렌더 실패면 원문 코드")
        good = lambda *a, **k: SimpleNamespace(returncode=0, stdout='<?xml version="1.0"?><svg><rect/></svg>')
        self.assertEqual(iv.diagram("x", run=good), '<div class="diagram" data-check="diagram"><svg><rect/></svg></div>')
        kept = {}
        html = iv.impact_section(RES, run=good, keep=lambda n, t: kept.update({n: t}))
        self.assertIn("impact-summary.puml", kept, "doc-kit: PUML 원본 보존")
        self.assertIn("impact-1.puml", kept)
        self.assertIn("X.cs:1", html, "도식 아래 파일:줄 표")
        self.assertIn("<pre>flow</pre>", iv.flow_section(RES, {"text": "flow"}).replace('<pre class="flowtext">', "<pre>"))


if __name__ == "__main__":
    unittest.main()
