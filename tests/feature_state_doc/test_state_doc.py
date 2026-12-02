"""기능 상태 문서 생성기: 작업판·결정 기록·증거 → 섹션 순서, 결과 칸, 건너뛴 이유, 검토자 칸, 바뀐 부분."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
import feature_state_doc as fsd  # noqa: E402

CHECK = os.path.join(ROOT, "skills", "doc-kit", "scripts", "check.py")
EPIC = {"id": "lrm-abc", "title": "[LRM-1] 우편함", "status": "open",
        "labels": ["flow:v1", "feature:mail", "size:normal", "stage:build", "skip:understand"],
        "description": "- 목표: 우편을 받으면 보상이 들어온다\n- 확인 방법: 우편 받기 녹화\n- 범위 밖: 시트"}
KIDS = [{"id": "lrm-abc.1", "title": "[impl] 규칙", "status": "closed"}, {"id": "lrm-abc.2", "title": "[impl] 화면", "status": "in_progress"}]
COMMENTS = {
    "lrm-abc": [{"created_at": "2026-12-01T01:00:00Z", "text": "단계: 3 구현 — 착수"},
                {"created_at": "2026-12-01T02:00:00Z", "text": "녹화 실패: 에디터 팝업. 확인 못 함: 효과음 재생"}],
    "lrm-abc.1": [{"created_at": "2026-12-01T01:30:00Z", "text": "병합 abc1234\nevidence:compile=/tmp/c.log commit=abc1234"}],
    "lrm-abc.2": [],
}


def fake_bd(*args):
    if args[0] == "show":
        return [EPIC]
    if args[0] == "list" and "--type" in args:
        return []
    if args[0] == "list":
        return KIDS
    if args[0] == "comments":
        return COMMENTS.get(args[1], [])
    raise AssertionError(args)


RES = {"base": "b", "head": "h", "files": {"A/Mail.cs": 10, "A/MailView.prefab": 3}, "added": ["A/MailView.prefab"],
       "nodes": [{"id": "Mail", "label": "Mail", "kind": "class", "file": "A/Mail.cs", "asm": "Game", "level": 0, "tested": False,
                  "refs": ["B/Box.cs:3  new Mail()"], "uses": [], "added": False},
                 {"id": "Box", "label": "Box", "kind": "class", "file": "B/Box.cs", "asm": "Game", "level": 1, "tested": False,
                  "refs": [], "uses": ["B/Box.cs:3  new Mail()"], "added": False}],
       "edges": [{"from": "Box", "to": "Mail", "kind": "call"}]}


def fake_impact(epic, conf, others):
    return {"res": RES, "risks": ["Mail 을 쓰는 곳에 시험이 없다"], "overlaps": {},
            "ba": [{"file": "A/Mail.cs", "label": "Mail", "changed": 10, "total": 1, "why": "우편 규칙 추가",
                    "hunks": [{"header": "class Mail", "before": [(" ", "a"), ("-", "old")], "after": [(" ", "a"), ("+", "new")]}]}]}


def jl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


class StateDoc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hub = os.path.join(self.tmp.name, "hub")
        os.makedirs(self.hub)
        self.conf = dict(fsd.DEFAULTS, out_dir=os.path.join(self.tmp.name, "out"))
        jl(os.path.join(self.hub, "hub-reports.jsonl"), [
            {"kind": "decide", "decision_id": "D-PLANLRMABC", "card": "lrm-abc", "at": 1796100000, "text": "우편함 계획\n배경: 계획 승인이 필요하다", "files": ["/x/plan.html"], "recommend": "1"},
            {"kind": "decide", "decision_id": "D-RECLRMABC", "card": "lrm-abc", "at": 1796100100, "text": "녹화 방법\n배경: 녹화가 실패했다", "files": [], "recommend": "1"},
            {"kind": "info", "card": "lrm-abc", "at": 1796100050, "text": "진행"},
            {"kind": "decide", "decision_id": "D-PLANLRMZZZ", "card": "lrm-zzz", "at": 1796100000, "text": "다른 기능\n배경: x", "files": []}])
        jl(os.path.join(self.hub, "decide-tier.jsonl"), [{"at": 1796100000, "kind": "proceed", "decision_id": "D-PLANLRMABC"},
                                                         {"at": 1796100200, "kind": "auto", "decision_id": "D-SHEETLRMABC", "title": "시트 열 이름", "recommended": 2}])
        jl(os.path.join(self.hub, "slack-inbox.jsonl"), [{"type": "button", "decision_id": "D-PLANLRMABC", "action": "pick", "pick": 1, "option_text": "1. 승인", "source": "slack"}])

    def tearDown(self):
        self.tmp.cleanup()

    def gen(self, **kw):
        return fsd.generate("lrm-abc.2", self.hub, self.conf, bd=fake_bd, prs=lambda e: [], impact=fake_impact, now=datetime.datetime(2026, 12, 2, 9, 0), **kw)

    def test_sections_in_order_and_doc_kit_check(self):
        res = self.gen()
        self.assertTrue(res["html"].endswith("lrm-abc/lrm-abc-state.html"), "하위 카드 id 를 줘도 기능 카드 폴더에 만듦")
        body = Path(res["html"]).read_text(encoding="utf-8")
        heads = ["3줄 요약", "완료 조건", "사용자가 볼 것", "흐름 도식", "코드 영향 도식", "핵심 변경 before / after", "결정 기록", "단계 체크리스트", "증거"]
        pos = [body.index(h) for h in heads]
        self.assertEqual(pos, sorted(pos), "섹션 순서")
        r = subprocess.run([sys.executable, CHECK, "--report", res["html"]], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_decisions_include_auto_and_user_results(self):
        m = fsd.build(fsd.gather("lrm-abc", self.hub, self.conf, fake_bd, lambda e: [], fake_impact))
        by = {d["id"]: d for d in m["decisions"]}
        self.assertNotIn("D-PLANLRMZZZ", by, "다른 기능의 결정은 빠짐")
        self.assertEqual(by["D-PLANLRMABC"]["route"], "user", "사용자 답이 같이 일하기 기록보다 우선")
        self.assertIn("승인", by["D-PLANLRMABC"]["result"])
        self.assertEqual(by["D-SHEETLRMABC"]["route"], "auto", "카드 없이 자동 진행한 결정도 기록")
        self.assertEqual([d["id"] for d in m["pending"]], ["D-RECLRMABC"], "답 없는 결정이 결정할 것으로")
        self.assertEqual(by["D-PLANLRMABC"]["phase"], "설계")

    def test_checklist_skip_reason_and_unchecked(self):
        m = fsd.build(fsd.gather("lrm-abc", self.hub, self.conf, fake_bd, lambda e: [], fake_impact))
        st = {s["key"]: s for s in m["stages"]}
        self.assertEqual(st["understand"]["status"], "skip")
        self.assertIn("건너뛰기", st["understand"]["note"])
        self.assertEqual(st["build"]["status"], "now")
        self.assertEqual(st["build"]["note"], "착수")
        self.assertEqual(st["verify"]["status"], "todo")
        self.assertIn("효과음 재생", m["unchecked"])
        self.assertTrue(any("녹화 실패" in r for r in m["risks"]))
        self.assertEqual(m["evidence"]["commits"], ["abc1234"])
        self.assertEqual(m["evidence"]["files"], [("compile", "/tmp/c.log", "abc1234")])

    def test_impact_sections(self):
        body = Path(self.gen()["html"]).read_text(encoding="utf-8")
        self.assertIn("코드 영향: Mail 을 쓰는 곳에 시험이 없다", body, "영향 위험이 사용자가 볼 것에")
        self.assertIn('data-check="ba"', body)
        self.assertIn('<span class="del">old</span>', body)
        self.assertIn("우편 규칙 추가", body, "왜 칸은 커밋 메시지")
        self.assertIn("B/Box.cs:3", body, "도식 아래 파일:줄 상세 표")
        self.assertIn('class="chips"', body, "7단계는 칩 한 줄")
        flow = os.path.join(fsd.paths(self.conf, "lrm-abc")["dir"], "flow.md")
        with open(flow, "w", encoding="utf-8") as f:
            f.write("치트 → 결과 창 → 연출")
        self.assertIn("치트 → 결과 창 → 연출", Path(self.gen()["html"]).read_text(encoding="utf-8"), "코디네이터 흐름 입력이 우선")

    def test_reviewer_line(self):
        body = Path(self.gen()["html"]).read_text(encoding="utf-8")
        self.assertIn("검토자: 없음", body)
        att = fsd.paths(self.conf, "lrm-abc")["attention"]
        with open(att, "w", encoding="utf-8") as f:
            f.write("reviewed by codex gpt-5\n- 녹화 결정 근거 문서 없음\n")
        body = Path(self.gen()["html"]).read_text(encoding="utf-8")
        self.assertIn("reviewed by codex gpt-5", body)
        self.assertIn("녹화 결정 근거 문서 없음", body)
        self.assertEqual(fsd.attention("녹화만 봄\n- x")["by"], "", "첫 줄이 reviewed by 가 아니면 검토 안 됨")
        self.assertEqual(fsd.attention("reviewed by opus\nNo flags")["flags"], [])

    def test_changes_between_versions(self):
        first = self.gen()
        self.assertIn("첫 생성", first["changes"][0])
        jl(os.path.join(self.hub, "slack-inbox.jsonl"), [
            {"type": "button", "decision_id": "D-PLANLRMABC", "action": "pick", "pick": 1, "source": "slack"},
            {"type": "button", "decision_id": "D-RECLRMABC", "action": "pick", "pick": 2, "source": "slack"}])
        EPIC["labels"] = [x.replace("stage:build", "stage:verify") for x in EPIC["labels"]]
        try:
            res = self.gen()
        finally:
            EPIC["labels"] = [x.replace("stage:verify", "stage:build") for x in EPIC["labels"]]
        self.assertEqual(res["changes"][0], "단계 이동: 구현 → 검증")
        self.assertTrue(any("D-RECLRMABC" in c for c in res["changes"]))
        self.assertLessEqual(len(res["changes"]), 3)
        self.assertEqual(fsd.changes("lrm-abc", self.conf), res["changes"])

    def test_latest_and_out_dir_conf(self):
        self.assertEqual(fsd.latest("lrm-abc.1", self.conf), "")
        res = self.gen()
        self.assertEqual(fsd.latest("lrm-abc.1", self.conf), res["html"])
        conf = fsd.load_conf(os.path.join(ROOT, "hubs", "state_doc.tsv"))
        os.environ["BOARD_DIR"] = "/b"
        try:
            self.assertEqual(fsd.out_root(conf), "/b/out/state")
        finally:
            del os.environ["BOARD_DIR"]
        self.assertIn("D-REVW", conf["final_heads"])


if __name__ == "__main__":
    unittest.main()
