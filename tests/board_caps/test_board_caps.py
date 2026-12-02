"""board_caps.py 시험: 자원·카드 상태로 구현 상한 계산. 가짜 조회와 임시 표만 씀."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "board", "lib"))
import board_caps as caps  # noqa: E402

TABLE = "build_min\t2\nbuild_max\t8\nbuild_mb_per\t4096\nbuild_reserve_mb\t8192\nbuild_load_per_core\t2\nbuild_per_unity\t3\n"
SNAP = {"avail_mb": 27443, "swapouts": 45461356, "load": 15.5, "cores": 18}


class Fake:
    def __init__(self, snap):
        self.snap = snap

    def snapshot(self):
        return self.snap


class CapsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.table = os.path.join(d, "s.tsv")
        with open(self.table, "w") as fh:
            fh.write(TABLE)
        self.env = mock.patch.dict(os.environ, {"BOARD_SCHEDULE": self.table, "LRM_UNITY_SLOTS": "3"})
        self.env.start()
        os.environ.pop(caps.ENV_FIXED, None)

    def tearDown(self):
        self.env.stop()

    def test_memory_bound(self):
        # 12-02 실측: (26.8GB - 8GB) ÷ 4GB = 4, Unity 3자리×3 = 9 → 4. 진행 중 2개면 남은 메모리가 그 뒤 값이라 2+4
        n, why = caps.limit("lrm", Fake(SNAP))
        self.assertEqual(n, 4)
        self.assertIn("메모리 26GB→4", why)
        self.assertEqual(caps.limit("lrm", Fake(SNAP), busy=2)[0], 6)

    def test_unity_bound_and_max(self):
        os.environ["LRM_UNITY_SLOTS"] = "1"
        self.assertEqual(caps.limit("lrm", Fake({**SNAP, "avail_mb": 10**6}))[0], 3)
        os.environ["LRM_UNITY_SLOTS"] = "4"
        self.assertEqual(caps.limit("lrm", Fake({**SNAP, "avail_mb": 10**6}))[0], 8)

    def test_pressure_gives_min(self):
        self.assertEqual(caps.limit("lrm", Fake({**SNAP, "avail_mb": 10**6, "load": 40}))[0], 2)
        self.assertEqual(caps.limit("lrm", Fake({**SNAP, "avail_mb": 10**6, "load": 40}), busy=5)[0], 5)
        self.assertEqual(caps.limit("lrm", Fake({**SNAP, "avail_mb": 100}))[0], 2)

    def test_fixed_wins(self):
        with open(self.table, "a") as fh:
            fh.write("build_limit:big\t9\n")
        self.assertEqual(caps.limit("big", Fake(SNAP))[0], 9)
        os.environ[caps.ENV_FIXED] = "1"
        self.assertEqual(caps.limit("big", Fake(SNAP))[0], 1)

    def test_probe_failure_falls_back(self):
        class Boom:
            def snapshot(self):
                raise OSError("vm_stat 없음")
        self.assertEqual(caps.limit("lrm", Boom())[0], caps.FALLBACK)

    def test_weights(self):
        epics = [{"id": "a", "status": "open"}, {"id": "b", "status": "blocked"}, {"id": "c", "status": "open"}]
        kids = [{"id": "a.1", "parent": "a", "status": "in_progress"}, {"id": "c.1", "parent": "c", "status": "open"}]
        self.assertEqual(caps.used(epics, kids), 1.0 + 0.0 + 0.5)
        old = {"id": "a", "status": "open", "updated_at": "2026-11-20T00:00:00Z"}
        self.assertEqual(caps.weight(old, kids, now=datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp()), 0.0)

    def test_status_counts_project_build_only(self):
        epics = [{"id": "a", "status": "open", "labels": ["stage:build", "project:lrm"]},
                 {"id": "b", "status": "open", "labels": ["stage:design", "project:lrm"]},
                 {"id": "c", "status": "open", "labels": ["stage:build", "project:cc"]},
                 {"id": "d", "status": "closed", "labels": ["stage:build", "project:lrm"]}]
        s = caps.status("lrm", epics, [], Fake(SNAP))
        self.assertEqual((s["building"], s["used"], s["limit"]), (["a"], 0.5, 4))


if __name__ == "__main__":
    unittest.main()
