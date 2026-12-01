"""unity_res.py 시험: vm_stat 해석·프로세스 트리 RSS·기록. 가짜 조회만 씀."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "hubs", "scripts"))
import unity_res as ur  # noqa: E402

VM = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     1024.
Pages inactive:                                 2048.
Pages speculative:                                 0.
"Translation faults":                       123.
Swapouts:                                      777.
"""


class ProbeTest(unittest.TestCase):
    def test_vm_stat_parse(self):
        with mock.patch.object(ur, "_sh", return_value=VM):
            self.assertEqual(ur.Probe().vm(), {"avail_mb": 48, "swapouts": 777})

    def test_fixed_snapshot(self):
        with mock.patch.dict(os.environ, {"LRM_SYSINFO_JSON": '{"avail_mb":1}'}):
            self.assertEqual(ur.Probe().snapshot(), {"avail_mb": 1})


class RssTest(unittest.TestCase):
    def test_tree_sum(self):
        table = [(10, 1, 1024), (11, 10, 2048), (12, 11, 1024), (20, 1, 9999)]
        self.assertEqual(ur.tree_rss_mb(10, table), 4)


class LogTest(unittest.TestCase):
    def test_append(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a", "m.jsonl")
            ur.log({"run_s": 1}, p)
            ur.log({"run_s": 2}, p)
            rows = [json.loads(x) for x in open(p)]
            self.assertEqual([r["run_s"] for r in rows], [1, 2])
            self.assertIn("ts", rows[0])


if __name__ == "__main__":
    unittest.main()
