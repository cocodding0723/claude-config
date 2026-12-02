"""design_feedback.py 시험. 임시 기록 파일만 씀."""
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI = os.path.join(ROOT, "knowledge", "bin", "design-feedback")


class DesignFeedbackTest(unittest.TestCase):
    def setUp(self):
        self.f = os.path.join(tempfile.mkdtemp(), "fb.tsv")

    def run_cli(self, *args):
        return subprocess.run([CLI, *args], capture_output=True, text=True, env=dict(os.environ, DESIGN_FEEDBACK_FILE=self.f))

    def test_기록과_원문_보존(self):
        r = self.run_cli("add", "연출이 너무\t과하다\n줄여", "--key", "과함", "--target", "보상 팝업", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["row"]["text"], "연출이 너무 과하다 줄여")
        self.assertFalse(res["candidate"])
        lines = open(self.f, encoding="utf-8").read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(lines[1].split("\t")), 5)

    def test_같은_지적_2회면_원칙_후보(self):
        self.run_cli("add", "과하다", "--key", "과함")
        r = self.run_cli("add", "이것도 과해", "--key", "과함", "--json")
        self.assertTrue(json.loads(r.stdout)["candidate"])
        self.run_cli("add", "세련되게", "--key", "세련됨")
        c = json.loads(self.run_cli("candidates", "--json").stdout)
        self.assertEqual([x["key"] for x in c], ["과함"])
        self.assertEqual(c[0]["count"], 2)

    def test_key_생략하면_원문_정규화(self):
        self.run_cli("add", "세련되게!")
        r = self.run_cli("add", "세련 되게", "--json")
        self.assertTrue(json.loads(r.stdout)["candidate"])

    def test_목록_필터(self):
        self.run_cli("add", "a", "--key", "x")
        self.run_cli("add", "b", "--key", "y")
        rows = json.loads(self.run_cli("list", "--key", "y", "--json").stdout)
        self.assertEqual([r["text"] for r in rows], ["b"])

    def test_빈_원문_종료2(self):
        self.assertEqual(self.run_cli("add", "  ").returncode, 2)
        self.assertEqual(self.run_cli().returncode, 2)


if __name__ == "__main__":
    unittest.main()
