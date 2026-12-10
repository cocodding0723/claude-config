"""기능 완료 보고 시험: 변경 문서 링크로 결과 확인(검수 카드 대체)."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402

EPIC = {"id": "e1", "title": "[LRM-1] 우편함", "issue_type": "epic", "labels": ["feature:mail"],
        "description": "- 기능 코디네이터 허브: /w/coord-feat-mail-hub"}


class Ok:
    returncode, stdout, stderr = 0, "", ""


class ResultLink(unittest.TestCase):
    def test_latest_done_note(self):
        notes = [f"{bf.DONE_NOTE} https://a/old", "잡담 https://x", f"{bf.DONE_NOTE} https://a/new"]
        self.assertEqual(bf.result_link(notes), "https://a/new")

    def test_none(self):
        self.assertEqual(bf.result_link(["링크 https://x"]), "")


class SendDone(unittest.TestCase):
    def setUp(self):
        self.hub = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.hub, ignore_errors=True))
        open(os.path.join(self.hub, bf.REPORT_NAME), "w").close()
        self._env = os.environ.pop(bf.REPORT_ENV, None)
        self.addCleanup(lambda: self._env is not None and os.environ.__setitem__(bf.REPORT_ENV, self._env))
        self.calls = []

    def run_fake(self, cmd, **kw):
        self.calls.append(cmd)
        return Ok()

    def test_link_in_text(self):
        self.assertEqual(bf.send_done(EPIC, self.hub, "", run=self.run_fake, link="https://a/doc"), "")
        text = self.calls[0][self.calls[0].index("--text") + 1]
        self.assertIn("https://a/doc", text)
        self.assertNotIn("--file", self.calls[0])

    def test_no_doc_no_link(self):
        self.assertTrue(bf.send_done(EPIC, self.hub, "", run=self.run_fake))
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
