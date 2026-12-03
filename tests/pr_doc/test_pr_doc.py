"""변경 문서 전송 기록과 dev 자동 ready 검사 시험. gh·hub_report 는 부르지 않음."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks", "lib"))
import pr_doc  # noqa: E402
import pr_guard  # noqa: E402

R = "Basakansoft/LoveRevolutionMaker"
SEND = os.path.join(ROOT, "hubs", "scripts", "pr_doc_send.py")


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def write(self, *rows):
        with open(pr_doc.ledger_path(self.d), "w", encoding="utf-8") as f:
            f.write("깨진 줄\n" + "".join(json.dumps(r) + "\n" for r in rows))

    def test_missing_ledger_is_not_sent(self):
        self.assertFalse(pr_doc.sent(R, 7, self.d))

    def test_match_ignores_repo_case(self):
        self.write({"repo": R.lower(), "pr": 7})
        self.assertTrue(pr_doc.sent(R, 7, self.d))
        self.assertFalse(pr_doc.sent(R, 8, self.d))


class ReadyGateTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.d})
        self.env.start()
        for name, val in (("self_merge", False), ("approved", False)):
            p = mock.patch.object(pr_guard, name, return_value=val)
            p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(pr_guard.dev_merge, "covers", return_value=True); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(pr_guard.dev_merge, "why_not_ready", return_value=""); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(pr_guard, "resolve_pr", return_value=(R, 7)); p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.env.stop()

    def test_ready_denied_without_doc(self):
        res = pr_guard.check_ready("7", R, self.d)
        self.assertEqual(res[0], "deny")
        self.assertIn("변경 문서", res[1])

    def test_ready_allowed_with_doc(self):
        with open(pr_doc.ledger_path(self.d), "w") as f:
            f.write(json.dumps({"repo": R, "pr": 7}) + "\n")
        self.assertIsNone(pr_guard.check_ready("7", R, self.d))


class SendTest(unittest.TestCase):
    def run_send(self, path, report="true"):
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "fake_report.py")
        with open(fake, "w") as f:
            f.write(f"import sys; sys.exit(0 if {report!r} == 'true' else 1)\n")
        env = dict(os.environ, LRM_HUB_DIR=d, LRM_HUB_REPORT=fake)
        r = subprocess.run([sys.executable, SEND, "--repo", R, "--pr", "7", "--file", path, "--hub", "feat-x"],
                           capture_output=True, text=True, env=env)
        return r, d

    def test_rejects_markdown(self):
        md = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False); md.write("x"); md.close()
        r, _ = self.run_send(md.name)
        self.assertEqual(r.returncode, 2)

    def test_html_sent_and_recorded(self):
        h = tempfile.NamedTemporaryFile("w", suffix=".html", delete=False); h.write("<p>x</p>"); h.close()
        r, d = self.run_send(h.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(pr_doc.sent(R, 7, d))

    def test_report_failure_not_recorded(self):
        h = tempfile.NamedTemporaryFile("w", suffix=".pdf", delete=False); h.write("%PDF"); h.close()
        r, d = self.run_send(h.name, report="false")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(pr_doc.sent(R, 7, d))


if __name__ == "__main__":
    unittest.main()
