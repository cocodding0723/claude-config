"""보고 도구의 상태 문서 첨부: --state-doc 첨부·본문 채우기, 중간보고 html 중복 거부, 최종 결정 필수, 끄기 스위치."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import feature_state_doc as fsd  # noqa: E402
import hub_report  # noqa: E402

REVIEW = ["add", "--hub", "feat-mail", "--task", "없음", "--kind", "decide", "--card", "lrm-abc", "--text",
          "우편함 검수\n배경: 구현과 검증이 끝나 사용자 검수만 남았다\n용어: 없음",
          "--options", "1=통과 => 반영 단계로 간다,2=고칠 점 => 고친 뒤 다시 요청한다", "--recommend", "1", "--decision-id", "D-REVWLRMABC", "--no-doc"]


class StateDocAttach(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.box = os.path.join(d.name, "box.jsonl")
        self.attach = os.path.join(d.name, "report_attach.tsv")
        conf = os.path.join(d.name, "state_doc.tsv")
        with open(conf, "w", encoding="utf-8") as f:
            f.write(f"out_dir\t{d.name}/out\nfinal_heads\tD-REVW,D-RDY\n")
        self.env = {"LRM_REPORT_OUTBOX": self.box, "LRM_TASKS": self.box + ".tasks", "LRM_STATE_DOC_CONF": conf,
                    "LRM_REPORT_ATTACH": self.attach, "LRM_STATE_DOC": ""}
        self.doc = os.path.join(d.name, "out", "lrm-abc", "lrm-abc-state.html")

    def make_doc(self):
        os.makedirs(os.path.dirname(self.doc), exist_ok=True)
        with open(self.doc, "w", encoding="utf-8") as f:
            f.write("<html></html>")
        with open(os.path.join(os.path.dirname(self.doc), "changes.txt"), "w", encoding="utf-8") as f:
            f.write("단계 이동: 구현 → 검증\n결정 1건 결과 기록: D-PLANLRMABC\n")

    def run_add(self, argv):
        regen = mock.Mock()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(hub_report, "HUB_DIR", self.dir), \
                mock.patch.object(hub_report, "wake_poller"), mock.patch.object(hub_report, "state_doc_kick"), \
                mock.patch.object(hub_report.subprocess, "run", regen), mock.patch("sys.stderr"):
            code = hub_report.main(argv)
        rows = hub_report.read_outbox(self.box) if os.path.exists(self.box) else []
        return code, rows, regen

    def test_info_attaches_latest_and_fills_changes(self):
        self.make_doc()
        code, rows, regen = self.run_add(["add", "--hub", "feat-mail", "--task", "없음", "--kind", "info", "--card", "lrm-abc.2", "--state-doc", "--text", "-"])
        self.assertEqual(code, 0)
        self.assertEqual(rows[-1]["files"], [self.doc])
        self.assertEqual(rows[-1]["text"].splitlines()[0], "단계 이동: 구현 → 검증")
        self.assertTrue(any(c.args and "lrm-abc.2" in c.args[0] for c in regen.call_args_list), "첨부 전에 최신으로 다시 만듦")

    def test_info_rejects_extra_html(self):
        self.make_doc()
        extra = os.path.join(self.dir, "new.html")
        open(extra, "w").close()
        code, rows, _ = self.run_add(["add", "--hub", "feat-mail", "--task", "없음", "--kind", "info", "--card", "lrm-abc", "--state-doc",
                                      "--text", "진행", "--file", extra])
        self.assertEqual((code, rows), (2, []))

    def test_final_decision_requires_state_doc(self):
        code, rows, _ = self.run_add(REVIEW)
        self.assertEqual((code, rows), (2, []), "상태 문서가 없으면 검수 카드 거부")
        self.make_doc()
        code, rows, _ = self.run_add(REVIEW)
        self.assertEqual(code, 0)
        self.assertEqual(rows[-1]["files"], [self.doc], "주지 않아도 상태 문서가 붙음")

    def test_switch_off_and_plain_reports(self):
        with open(self.attach, "w", encoding="utf-8") as f:
            f.write("state\toff\n")
        code, rows, _ = self.run_add(REVIEW)
        self.assertEqual(code, 0)
        self.assertEqual(rows[-1]["files"], [])
        code, _, regen = self.run_add(["add", "--hub", "feat-mail", "--task", "없음", "--kind", "info", "--card", "lrm-abc", "--text", "-"])
        self.assertEqual(code, 2, "--text - 는 --state-doc 와 함께만")


class Kick(unittest.TestCase):
    def test_decide_kicks_regeneration(self):
        with mock.patch.object(hub_report.subprocess, "Popen") as popen, mock.patch.dict(os.environ, {"LRM_STATE_DOC": ""}):
            hub_report.state_doc_kick("lrm-abc")
        self.assertTrue(popen.call_args[0][0][1].endswith("feature_state_doc.py"))
        self.assertEqual(popen.call_args[0][0][2], "lrm-abc")


if __name__ == "__main__":
    unittest.main()
