"""작은 기능 빠른 길 시험: 크기별로 빼는 증거."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402


def epic(i, size, slug="mail"):
    return {"id": i, "title": f"[LRM-{i}] 기능{i}", "issue_type": "epic", "labels": [f"size:{size}", f"feature:{slug}"],
            "description": f"- 기능 코디네이터 허브: /w/coord-feat-{slug}-hub"}


class SmallPath(unittest.TestCase):
    def setUp(self):
        self.hub = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.hub, ignore_errors=True))
        open(os.path.join(self.hub, bf.REPORT_NAME), "w").close()
        self._env = os.environ.pop(bf.REPORT_ENV, None)
        self.addCleanup(lambda: self._env is not None and os.environ.__setitem__(bf.REPORT_ENV, self._env))

    def test_skip_by_size(self):
        for size, want in ((bf.SMALL, ("review", "recording")), (bf.NORMAL, ("review",)), (bf.LARGE, ()), ("", ())):
            self.assertEqual(bf.skip_evidence(epic("a", size)), want, size)

    def test_size_reason_is_empty_hook(self):
        self.assertEqual(bf.size_reason(epic("a", bf.SMALL)), "")


if __name__ == "__main__":
    unittest.main()
