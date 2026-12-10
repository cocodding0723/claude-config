"""승인 등급 표·자동 승인 기록 시험. 임시 작업 폴더만 씀."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts")
sys.path.insert(0, SCRIPTS)
import approval_tier as at  # noqa: E402

class GradeTest(unittest.TestCase):
    def test_routine_kinds_auto(self):
        for did, text in [("D-X", "빨리감기로 올림"), ("D-X", "dev 받기 병합"), ("D-X", "초안 미리보기 보냄"),
                          ("D-X", "CI 재실행")]:
            self.assertEqual(at.grade(did, text), at.AUTO, (did, text))

    def test_owner_kinds(self):
        for did, text in [("D-MRG3", ""), ("D-X", "main 병합"), ("D-PUB1", ""), ("D-X", "외부 메일 보내기"),
                          ("D-PLAN2", ""), ("D-X", "기획 우선순위"), ("D-UNKNOWN", "아무 말")]:
            self.assertEqual(at.grade(did, text), at.OWNER, (did, text))


class AutoLogTest(unittest.TestCase):
    def test_log_auto_appends_line(self):
        tmp = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"LRM_HUB_DIR": tmp}):
            at.log_auto("D-X3", "o/r#3 ready 전환")
            with open(os.path.join(tmp, at.AUTO_LOG), encoding="utf-8") as f:
                self.assertEqual(json.loads(f.readline())["did"], "D-X3")

if __name__ == "__main__":
    unittest.main()
