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
        self.assertEqual(ur.allowed(2, {**self.SNAP, "load": 37}, 1000, 0), 2)

    def test_load_below_core_ratio_not_pressure(self):
        # 12-02 실측: 18코어·부하 15.5·남은 26.8GB·누적 스왑 4,546만(최근 증가 0) → 자리 3
        snap = {"avail_mb": 27443, "swapouts": 45461356, "load": 15.5, "cores": 18}
        self.assertEqual(ur.allowed(0, snap, ur.EST_DEFAULT_MB, 0), 3)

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


class QueueTest(unittest.TestCase):
    def _q(self, d, f, tier, since):
        with open(os.path.join(d, f), "w") as fh:
            fh.write(f"1 job-{f}\n{tier} {since}\n")

    def test_tier_beats_fifo(self):
        with tempfile.TemporaryDirectory() as d:
            self._q(d, "a", "nightly", 1000)
            self._q(d, "b", "maint", 1010)
            self._q(d, "c", "user", 1020)
            self.assertEqual(ur.pick(d, now=1030), "c")

    def test_same_tier_fifo(self):
        with tempfile.TemporaryDirectory() as d:
            self._q(d, "b", "focus", 1010)
            self._q(d, "a", "focus", 1000)
            self.assertEqual(ur.pick(d, now=1030), "a")

    def test_aging_prevents_starvation(self):
        a = ur.AGE_S_PER_POINT
        # 야간 작업이 한 등급 차이(100점)보다 오래 먼저 기다렸으면 앞섬
        with tempfile.TemporaryDirectory() as d:
            self._q(d, "old", "nightly", 0)
            self._q(d, "new", "maint", 101 * a)
            self.assertEqual(ur.pick(d, now=101 * a + 10), "old")
        with tempfile.TemporaryDirectory() as d:
            self._q(d, "old", "nightly", 0)
            self._q(d, "new", "maint", 99 * a)
            self.assertEqual(ur.pick(d, now=99 * a + 10), "new")

    def test_resolve_tier(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.tsv")
            with open(p, "w") as fh:
                fh.write("# 접두어\t등급\nui:\tfocus\nui:night\tnightly\n")
            with mock.patch.object(ur, "PROJECT_TIERS", p):
                self.assertEqual(ur.resolve_tier("ui:render", {}), "focus")
                self.assertEqual(ur.resolve_tier("ui:nightly", {}), "nightly")
                self.assertEqual(ur.resolve_tier("qa:x", {}), "maint")
                self.assertEqual(ur.resolve_tier("qa:x", {"LRM_SLOT_PRIORITY": "1"}), "user")
                self.assertEqual(ur.resolve_tier("ui:render", {"LRM_SLOT_TIER": "nightly", "LRM_SLOT_PRIORITY": "1"}), "nightly")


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
