"""딸린 파일 표 시험: 표로 pdf 를 끄면 HTML 1개에 원본+미리보기만 만들 일이 남음."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import report_derived  # noqa: E402
import report_sender  # noqa: E402


class AttachTableTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.table = os.path.join(self.dir.name, "t.tsv")

    def test_no_table_all_on(self):
        self.assertEqual(set(report_derived.enabled(self.table)), set(report_sender.DERIVED))

    def test_repo_table_turns_pdf_off(self):
        repo = os.path.join(HERE, "..", "..", "hubs", "report_attach.tsv")
        self.assertEqual(report_derived.enabled(repo), (report_sender.PREVIEW_SUFFIX,))

    def test_jobs_skip_off_kind(self):
        html = os.path.join(self.dir.name, "a.html")
        with open(html, "w") as f:
            f.write("<p>x</p>")
        with open(self.table, "w") as f:
            f.write("pdf\toff\n")
        os.environ["LRM_REPORT_ATTACH"] = self.table
        self.addCleanup(os.environ.pop, "LRM_REPORT_ATTACH", None)
        jobs = report_derived.jobs_of({"files": [html]}, {}, {"done": {}, "bundle": True})
        self.assertEqual([j[1] for j in jobs], ["", report_sender.PREVIEW_SUFFIX])  # 원본 + 미리보기 = 2개


if __name__ == "__main__":
    unittest.main()
