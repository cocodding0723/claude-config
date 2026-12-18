"""오너 통제 검사(12-16 항목 776): 병합 순서·오너 질문 자료·로컬 경로."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "claude", "hooks", "lib"))
import owner_gate as og  # noqa: E402
import item_gate as ig  # noqa: E402

DOC = "보고 문서: https://claude.ai/artifact/abc-1"


def ev(kind, text, at):
    return {"kind": "commented", "actor": {"kind": kind}, "at": at, "data": {"text": text}}


class MergeOrderTest(unittest.TestCase):
    def test_report_before_approval(self):
        self.assertEqual(og.merge_why([ev("bot", DOC, 1), ev("owner", "병합", 2)], lambda t: t == "병합"), "")

    def test_report_after_or_missing(self):
        for events in ([ev("owner", "병합", 2), ev("bot", DOC, 3)], [ev("owner", "병합", 2)]):
            self.assertIn("먼저", og.merge_why(events, lambda t: t == "병합"))

    def test_owner_link_not_report(self):
        self.assertIn("먼저", og.merge_why([ev("owner", DOC, 1), ev("owner", "병합", 2)], lambda t: t == "병합"))


class AskTest(unittest.TestCase):
    def run_why(self, cmd, events):
        return ig.why(cmd, lambda n: events)

    def test_ask_without_report_denied(self):
        self.assertIn("검토 자료", self.run_why("orca bot item set 5 --status needs-you --ask '병합할까?'", []))

    def test_pr_link_or_file_passes(self):
        pr = ev("bot", "검토 자료: https://github.com/o/r/pull/7", 1)
        self.assertEqual(self.run_why("orca bot item set 5 --ask '병합할까?'", [pr]), "")
        self.assertEqual(self.run_why("orca bot item set 5 --status needs-you --file a.png --ask '병합할까?'", []), "")

    def test_ask_with_report_passes(self):
        self.assertEqual(self.run_why("orca bot item set 5 --ask '병합할까?'", [ev("bot", DOC, 1)]), "")

    def test_report_in_same_comment_passes(self):
        self.assertEqual(self.run_why(f"orca bot item set 5 --status needs-you --comment '{DOC}' --ask '병합할까?'", []), "")

    def test_ui_ask_needs_before_after(self):
        self.assertIn("전·후", self.run_why("orca bot item set 5 --ask '화면 바꾼 PR 병합할까?'", [ev("bot", DOC, 1)]))
        self.assertEqual(self.run_why("orca bot item set 5 --ask '화면 바꾼 PR 병합할까?'", [ev("bot", DOC + " 전·후 그림 포함", 1)]), "")

    def test_local_path_denied(self):
        for cmd in ("orca bot item comment 5 --text '녹화 /Users/a/b.mp4'", "orca bot item set 5 --comment '그림 ~/x.png'"):
            why = self.run_why(cmd, [ev("bot", DOC, 1)])
            self.assertIn("로컬 경로", why)
            self.assertIn("claude.ai 문서 링크", why)
            self.assertNotIn("Slack", why)

    def test_file_attach_and_other_commands_pass(self):
        """야간 병목 금지: 질문 아닌 상태 변경·--file 첨부·다른 명령은 통과"""
        for cmd in ("orca bot item set 5 --status in-progress --comment '진행'", "orca bot item comment 5 --text 그림 --file /Users/a/b.png",
                    "git push origin feat/x", "orca bot item set 5 --status waiting --note 'CI #3'"):
            self.assertEqual(self.run_why(cmd, []), "", cmd)

    def test_lookup_failure_passes(self):
        def boom(n):
            raise OSError("x")
        self.assertEqual(ig.why("orca bot item set 5 --ask '병합할까?'", boom), "")


if __name__ == "__main__":
    unittest.main()
