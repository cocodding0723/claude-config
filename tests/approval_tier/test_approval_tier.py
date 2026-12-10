"""승인 등급 표·결재 묶음 시험. 임시 작업 폴더만 쓰고 orca 는 부르지 않음(--dry-run)."""
import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts")
sys.path.insert(0, SCRIPTS)
import approval_tier as at  # noqa: E402

D = lambda h, m=0: datetime.datetime(2026, 12, 6, h, m)  # noqa: E731


class GradeTest(unittest.TestCase):
    def test_routine_kinds_auto(self):
        for did, text in [("D-X", "빨리감기로 올림"), ("D-X", "dev 받기 병합"), ("D-X", "초안 미리보기 보냄"),
                          ("D-RDY12", ""), ("D-X", "CI 재실행")]:
            self.assertEqual(at.grade(did, text), at.AUTO, (did, text))

    def test_owner_kinds(self):
        for did, text in [("D-MRG3", ""), ("D-X", "main 병합"), ("D-PUB1", ""), ("D-X", "외부 메일 보내기"),
                          ("D-PLAN2", ""), ("D-X", "기획 우선순위"), ("D-UNKNOWN", "아무 말")]:
            self.assertEqual(at.grade(did, text), at.OWNER, (did, text))


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        p = mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.tmp})
        p.start()
        self.addCleanup(p.stop)

    def test_slot_only_at_noon_and_six(self):
        self.assertTrue(at.slot(D(12, 5)))
        self.assertTrue(at.slot(D(18, 29)))
        self.assertFalse(at.slot(D(18, 30)))
        self.assertFalse(at.slot(D(15)))

    def test_body_lists_queue_and_autos(self):
        self.assertEqual(at.body(D(12))[0], "")
        at.defer("it-1", "D-MRG9", "dev 로 병합할까", ["1=승인", "2=거절"])
        at.log_auto("D-RDY3", "o/r#3 ready 전환")
        title, text, upto = at.body(D(12))
        self.assertEqual(title, "결재 묶음 2026-12-06 12시")
        self.assertIn("D-MRG9", text)
        self.assertIn("D-RDY3", text)
        self.assertEqual(upto, 1)

    def test_due_needs_window_and_work(self):
        at.defer("it-1", "D-MRG9", "q", [])
        with mock.patch.dict(os.environ, {"LRM_APPROVAL_NOW": "15:00"}):
            self.assertEqual(at.main(["due"]), 1)
        with mock.patch.dict(os.environ, {"LRM_APPROVAL_NOW": "12:10"}):
            self.assertEqual(at.main(["due"]), 0)
            self.assertEqual(at.main(["batch", "--dry-run"]), 0)

    def test_batch_keeps_list_out_of_item(self):
        at.defer("it-1", "D-MRG9", "dev 로 병합할까", ["1=승인", "2=거절"])
        calls = {}
        fake = mock.Mock(add=lambda t: "it-9", ItemError=Exception,
                         ask=lambda *a, **k: calls.update(args=a, kw=k))
        out = io.StringIO()
        with mock.patch.dict(sys.modules, {"orca_item": fake}), contextlib.redirect_stdout(out):
            self.assertEqual(at.batch(now=D(12), as_json=True), 0)
        self.assertNotIn("D-MRG9", repr(calls))
        self.assertIn("대기 1건", calls["args"][1])
        data = json.loads(out.getvalue())
        self.assertEqual(data["item"], "it-9")
        self.assertIn("D-MRG9", data["body"])


if __name__ == "__main__":
    unittest.main()
