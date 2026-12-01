"""카드 없는 ready 판정 시험. gh 는 부르지 않고 PR 정보를 직접 넘김."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import auto_ready  # noqa: E402

HEAD = "a" * 40


def info(files, checks=(), draft=True, state="OPEN"):
    return {"files": [{"path": f} for f in files], "statusCheckRollup": list(checks), "headRefOid": HEAD, "isDraft": draft, "state": state}


class AutoReadyTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.gate = d.name

    def gate_record(self, status="pass", dirty=False, head=HEAD):
        with open(os.path.join(self.gate, f"{head}.origin__dev.json"), "w") as f:
            json.dump({"head": head, "tree_dirty": dirty, "steps": [{"name": "시험", "status": status}]}, f)

    def why(self, i):
        return auto_ready.why_not("o/r", 1, info=i, gate_dir=self.gate)

    def test_code_only_with_ci_passes(self):
        self.assertEqual(self.why(info(["Assets/Scripts/Foo.cs"], [{"conclusion": "SUCCESS"}])), "")

    def test_code_only_with_local_gate_passes(self):
        self.gate_record()
        self.assertEqual(self.why(info(["Assets/Scripts/Foo.cs"])), "")

    def test_screen_asset_needs_card(self):
        self.assertIn("화면", self.why(info(["Assets/UI/Main.prefab"], [{"conclusion": "SUCCESS"}])))

    def test_risk_file_needs_card(self):
        self.assertIn("위험", self.why(info(["Assets/Scripts/SaveService.cs"], [{"conclusion": "SUCCESS"}])))

    def test_no_test_evidence_needs_card(self):
        self.assertIn("통과 기록 없음", self.why(info(["Assets/Scripts/Foo.cs"])))

    def test_failed_ci_or_gate_needs_card(self):
        self.gate_record(status="fail")
        self.assertIn("통과 기록 없음", self.why(info(["a.cs"], [{"conclusion": "FAILURE"}])))

    def test_dirty_gate_record_is_not_evidence(self):
        self.gate_record(dirty=True)
        self.assertIn("통과 기록 없음", self.why(info(["a.cs"])))

    def test_not_draft_is_not_auto(self):
        self.assertIn("draft", self.why(info(["a.cs"], [{"conclusion": "SUCCESS"}], draft=False)))


if __name__ == "__main__":
    unittest.main()
