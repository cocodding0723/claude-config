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


class AllowTest(unittest.TestCase):
    SNAP = {"avail_mb": 33000, "swapouts": 0, "load": 2.0, "cores": 18}

    def test_by_memory(self):
        self.assertEqual(ur.allowed(0, self.SNAP, 12288, 0), 2)
        self.assertEqual(ur.allowed(1, self.SNAP, 6000, 0), 4)

    def test_bounds(self):
        self.assertEqual(ur.allowed(0, {**self.SNAP, "avail_mb": 100}, 12288, 0), 1)
        self.assertEqual(ur.allowed(0, {**self.SNAP, "avail_mb": 10**6}, 1000, 0), 4)

    def test_pressure_keeps_running(self):
        # 압박 중엔 늘리지 않지만 실행 중 자리는 유지
        self.assertEqual(ur.allowed(3, self.SNAP, 1000, ur.SWAP_PAGES_MAX + 1), 3)
        self.assertEqual(ur.allowed(2, {**self.SNAP, "load": 19}, 1000, 0), 2)

    def test_estimate_median(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.jsonl")
            self.assertEqual(ur.estimate_mb(p), ur.EST_DEFAULT_MB)
            for v in (3000, 5000, 4000, 0):
                ur.log({"peak_rss_mb": v}, p)
            self.assertEqual(ur.estimate_mb(p), 4000)

    def test_swap_window(self):
        with tempfile.TemporaryDirectory() as d:
            h = os.path.join(d, "swap.hist")
            self.assertEqual(ur.swap_delta(100, 1000, h), 0)
            self.assertEqual(ur.swap_delta(500, 1100, h), 400)
            self.assertEqual(ur.swap_delta(600, 1000 + ur.SWAP_WINDOW_S + 50, h), 100)

    def test_fixed_env_wins(self):
        class Boom:
            def snapshot(self):
                raise AssertionError("고정값이면 조회 안 함")
        with mock.patch.dict(os.environ, {"LRM_UNITY_SLOTS": "2"}):
            self.assertEqual(ur.allow_cmd(0, Boom()), 2)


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
