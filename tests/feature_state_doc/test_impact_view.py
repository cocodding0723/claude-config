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
    def test_component(self):
        src = iv.impact_puml(RES)
        self.assertIn('package "Game" {', src)
        self.assertIn('package "UI" {', src)
        self.assertIn("[Mail] as n0 <<시험>> " + iv.COLOR_CHANGED, src)
        self.assertIn("[Box] as", src)
        self.assertIn(iv.COLOR_IMPACT, src)
        self.assertIn(": 이벤트·구독", src)
        self.assertIn(": 호출", src)

    def test_fold_when_many(self):
        res = {"files": {}, "added": [], "nodes": [node("Mail", 0)] + [node(f"U{i}", 1, file=f"B/Far/U{i}.cs") for i in range(30)],
               "edges": [{"from": f"U{i}", "to": "Mail", "kind": "call"} for i in range(30)]}
        shown, folded = iv.impact_pick(res, 25)
        self.assertEqual(len(shown), 25)
        self.assertEqual(sum(len(v) for v in folded.values()), 6)
        self.assertIn("그 밖 6개 접음", iv.impact_puml(res, 25))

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
        self.assertIn("impact.puml", kept, "doc-kit: PUML 원본 보존")
        self.assertIn("X.cs:1", html, "도식 아래 파일:줄 표")
        self.assertIn("<pre>flow</pre>", iv.flow_section(RES, {"text": "flow"}).replace('<pre class="flowtext">', "<pre>"))


if __name__ == "__main__":
    unittest.main()
