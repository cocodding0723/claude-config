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
        self.assertEqual(ur.allowed(1, self.SNAP, 6000, 0), 5)

    def test_bounds(self):
        self.assertEqual(ur.allowed(0, {**self.SNAP, "avail_mb": 100}, 12288, 0), 1)
        self.assertEqual(ur.allowed(0, {**self.SNAP, "avail_mb": 10**6}, 1000, 0), ur.SLOT_MAX)

    def test_pressure_keeps_running(self):
        # 압박 중엔 늘리지 않지만 실행 중 자리는 유지
        self.assertEqual(ur.allowed(3, self.SNAP, 1000, ur.SWAP_PAGES_MAX + 1), 3)
        self.assertEqual(ur.allowed(2, {**self.SNAP, "load": 37}, 1000, 0), 2)

    def test_load_below_core_ratio_not_pressure(self):
        # 12-02 실측: 18코어·부하 15.5·남은 26.8GB·누적 스왑 4,546만(최근 증가 0) → 자리 3
        snap = {"avail_mb": 27443, "swapouts": 45461356, "load": 15.5, "cores": 18}
        self.assertEqual(ur.allowed(0, snap, ur.EST_DEFAULT_MB, 0), 3)

    def test_high_load_idle_cpu_not_pressure(self):
        # 12-03 15:40: 부하 30 이 코어×2 를 넘어도 CPU 유휴 52% 면 압박 아님
        snap = {**self.SNAP, "load": 40.0, "idle": 52.0, "free_pct": 68, "total_mb": 65536}
        self.assertEqual(ur.allowed(2, snap, 4813, 0), ur.SLOT_MAX)

    def test_low_idle_is_pressure(self):
        snap = {**self.SNAP, "load": 3.0, "idle": 5.0, "free_pct": 68, "total_mb": 65536}
        self.assertEqual(ur.allowed(2, snap, 4813, 0), 2)

    def test_memory_pressure(self):
        snap = {**self.SNAP, "avail_mb": 60000, "idle": 60.0, "free_pct": 10, "total_mb": 65536}
        n, why = ur.decide(3, snap, 4813, 0)
        self.assertEqual(n, 3)
        self.assertIn("free 10%", why)

    def test_free_pct_counts_reclaimable(self):
        # vm_stat 즉시 몫은 작아도 free % 로 압축·회수 가능 몫을 셈
        snap = {**self.SNAP, "avail_mb": 9000, "idle": 50.0, "free_pct": 68, "total_mb": 65536}
        self.assertGreater(ur.allowed(0, snap, 4813, 0), 1)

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
    def setUp(self):
        # 실제 Jira·캐시를 읽지 않게 순위 모름으로 고정
        p = mock.patch.object(ur, "work_rank", return_value=0)
        p.start()
        self.addCleanup(p.stop)

    def test_jira_rank_tier(self):
        self.assertEqual(ur.resolve_tier("x", {}, ctx="fix/LRM-1", ranker=lambda t: 1), "user")
        self.assertEqual(ur.resolve_tier("x", {}, ctx="feat/LRM-2", ranker=lambda t: 2), "sprint")
        self.assertEqual(ur.resolve_tier("x", {}, ctx="refactor/LRM-3", ranker=lambda t: 4), "maint")
        self.assertEqual(ur.resolve_tier("x", {"LRM_SLOT_TIER": "nightly"}, ctx="fix/LRM-1", ranker=lambda t: 1), "nightly")

    def _q(self, d, f, tier, since):
        with open(os.path.join(d, f), "w") as fh:
            fh.write(f"1 job-{f}\n{tier} {since}\n")

    def test_sprint_tier(self):
        env = {"LRM_SPRINT_DATE": "20261201"}
        self.assertEqual(ur.resolve_tier("x", env, ctx="/ws/a sprint-20261201/feat-LRM-1-a"), "sprint")
        self.assertEqual(ur.resolve_tier("x", env, ctx="/ws/a sprint-20261117/feat-old"), "maint")
        self.assertEqual(ur.resolve_tier("x", {**env, "LRM_SLOT_TIER": "nightly"}, ctx="sprint-20261201/x"), "nightly")
        self.assertEqual(ur.resolve_tier("x", {**env, "LRM_SLOT_PRIORITY": "1"}, ctx="sprint-20261201/x"), "user")

    def test_sprint_date_from_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s")
            with open(f, "w") as fh:
                fh.write("20261201\n")
            self.assertEqual(ur.current_sprint({}, f), "20261201")
            self.assertEqual(ur.current_sprint({}, os.path.join(d, "none")), "")

    def test_sprint_after_user_before_maint(self):
        with tempfile.TemporaryDirectory() as d:
            self._q(d, "m", "maint", 1000)
            self._q(d, "s", "sprint", 1010)
            self._q(d, "u", "user", 1020)
            self.assertEqual(ur.pick(d, now=1030), "u")
            os.remove(os.path.join(d, "u"))
            self.assertEqual(ur.pick(d, now=1030), "s")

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


class BranchFallbackTest(unittest.TestCase):
    def test_branch_type_does_not_hide_sprint(self):
        import work_rank as wr
        with mock.patch.object(wr, "cached", return_value={"ranks": {}}):
            env = {"LRM_SPRINT_DATE": "20261215"}
            self.assertEqual(ur.resolve_tier("x", env, ctx="/ws sprint-20261215/feat-LRM-7-a"), "sprint")
            self.assertEqual(ur.resolve_tier("x", {"LRM_SPRINT_DATE": "1"}, ctx="/ws/docs refactor/a"), "maint")


class BusyTest(unittest.TestCase):
    """12-07: Unity 0개인데 래퍼만 살아 있는 자리 4개가 '사용 중'으로 세어져 녹화가 막힘"""

    UNITY = "/Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity -batchmode"

    def slot(self, root, n, pid, child=None, age=0):
        d = os.path.join(root, f"slot-{n}")
        os.makedirs(d)
        open(os.path.join(d, "pid"), "w").write(f"{pid}\n")
        if child:
            open(os.path.join(d, "child"), "w").write(f"{child}\n")
        t = 1_000_000 - age
        os.utime(d, (t, t))

    def test_counts_only_live_unity_or_grace(self):
        table = [(10, 1, "bash unity-run"), (11, 10, "bash verify.sh"), (12, 11, self.UNITY),
                 (20, 1, "bash unity-run"), (21, 20, "bash verify.sh"),
                 (30, 1, "bash unity-run")]
        with tempfile.TemporaryDirectory() as d:
            self.slot(d, 1, 10, 11, age=999)   # 손자가 Unity → 셈
            self.slot(d, 2, 20, 21, age=999)   # 래퍼만 → 안 셈
            self.slot(d, 3, 30, age=10)        # 막 받음 → 유예로 셈
            self.slot(d, 4, 40, age=999)       # 죽은 기록 → 안 셈
            self.assertEqual(ur.busy(d, table, now=1_000_000), 2)

    def test_missing_dir(self):
        self.assertEqual(ur.busy("/nonexistent-slot-dir", [], now=1), 0)

    GUI = "/Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity -projectPath /ws/cunner"
    WORKER = "/Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity -batchMode -name AssetImportWorker2 -projectPath /ws/cunner"

    def test_outside_unity_counts(self):
        # 12-09: open -g 로 띄운 에디터는 launchd(1) 자식이라 슬롯 트리 밖. 임포트 작업자는 세지 않음
        table = [(10, 1, "bash unity-run"), (12, 10, self.UNITY),
                 (7180, 1, self.GUI), (7181, 7180, self.WORKER),
                 (50, 1, "bash -c ls /Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity -projectPath $WS")]
        with tempfile.TemporaryDirectory() as d:
            self.slot(d, 1, 10, 12, age=999)
            self.assertEqual(ur.outside(d, table), [(7180, "/ws/cunner")])
            self.assertEqual(ur.busy(d, table, now=1_000_000), 2)

    def test_record_outside_once(self):
        got = []
        rec = lambda *a, **k: got.append(k["pid"])  # noqa: E731
        with tempfile.TemporaryDirectory() as d:
            ur.record_outside(d, [(7180, "/ws/a")], rec)
            ur.record_outside(d, [(7180, "/ws/a"), (5910, "/ws/b")], rec)
            self.assertEqual(got, [7180, 5910])

    def test_project_of_quoted(self):
        self.assertEqual(ur.project_of('Unity -projectPath "/a b/c" -logFile x'), "/a b/c")


class UnityRssPressureTest(unittest.TestCase):
    def test_unity_total_over_limit(self):
        snap = {"avail_mb": 900000, "swapouts": 0, "load": 2, "cores": 18, "total_mb": 65536, "unity_mb": 42000}
        self.assertIn("Unity 합계", ur.pressure(snap, 0))
        self.assertEqual(ur.allowed(1, snap, 4000, 0), 1)
        self.assertEqual(ur.pressure({**snap, "unity_mb": 10000}, 0), "")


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
