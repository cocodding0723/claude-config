"""unity_watch 시험: 가짜 ps·가짜 응답 확인·가짜 알림으로 메모리 초과·무응답 경고 1회, 회복 1회, 종료는 하지 않음."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts", "unity_watch.py")
NOTIFY = "import sys\nopen(sys.argv[0] + '.log', 'a').write(sys.argv[-1] + '\\n')\n"
U = "/Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity"


class UnityWatchTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(self.p("notify.py"), "w") as f:
            f.write(NOTIFY)
        self.probe(0)
        self.env = {**os.environ, "LRM_HUB_DIR": self.d.name, "LRM_NOTIFY": self.p("notify.py"),
                    "LRM_PS_RSS": self.p("ps"), "LRM_UNITY_PROBE": self.p("probe")}
        for k in ("LRM_UNITY_RSS_MAX_GB", "LRM_UNITY_HANG_S"):
            self.env.pop(k, None)

    def ps(self, rss_gb):
        with open(self.p("ps"), "w") as f:
            f.write(f"7180 {int(rss_gb * 1024 * 1024)} {U} -projectPath /ws/cunner\n"
                    f"7181 9999999 {U} -batchMode -name AssetImportWorker2 -projectPath /ws/cunner\n"
                    f"50 99999999 bash -c ls {U} -projectPath $WS\n")

    def probe(self, rc):
        with open(self.p("probe"), "w") as f:
            f.write(f"#!/bin/sh\nexit {rc}\n")
        os.chmod(self.p("probe"), 0o755)

    def run_(self, *args, **env):
        return subprocess.run([sys.executable, SCRIPT, *args], env={**self.env, **env}, capture_output=True, text=True)

    def sent(self):
        try:
            return open(self.p("notify.py.log")).read().splitlines()
        except OSError:
            return []

    def test_rss_over_once_then_recover(self):
        self.ps(42)
        self.assertEqual(self.run_().returncode, 3)
        self.run_()
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("pid 7180 · /ws/cunner", self.sent()[0])
        self.assertIn("kill 7180", self.sent()[0])
        self.ps(4)
        self.assertEqual(self.run_().returncode, 0)
        self.assertIn("회복", self.sent()[-1])

    def test_worker_and_shell_lines_ignored(self):
        self.ps(4)
        out = self.run_().stdout
        self.assertEqual(out.count("pid "), 1)
        self.assertEqual(self.sent(), [])

    def test_hang_after_window(self):
        self.ps(4)
        self.probe(124)
        self.assertEqual(self.run_().returncode, 0)  # 무응답 시작만 기록
        self.assertEqual(self.sent(), [])
        st = json.load(open(self.p("unity-watch.json")))
        self.assertIn("slow_since", st["7180"])
        self.assertEqual(self.run_(LRM_UNITY_HANG_S="0").returncode, 3)
        self.assertIn("응답 없음", self.sent()[0])
        self.probe(0)
        self.run_(LRM_UNITY_HANG_S="0")
        self.assertIn("회복", self.sent()[-1])

    def test_unknown_probe_not_hang(self):
        # CLI 없음·파이프라인 미설치 같은 실패는 무응답으로 세지 않음
        self.ps(4)
        self.probe(1)
        self.assertEqual(self.run_(LRM_UNITY_HANG_S="0").returncode, 0)
        self.assertEqual(self.sent(), [])

    def test_dry_run_keeps_state(self):
        self.ps(42)
        r = self.run_("--dry-run")
        self.assertIn("[dry-run] unity-rss", r.stdout)
        self.assertFalse(os.path.exists(self.p("unity-watch.json")))

    def test_dead_pid_dropped(self):
        self.ps(42)
        self.run_()
        open(self.p("ps"), "w").close()
        self.run_()
        self.assertEqual(json.load(open(self.p("unity-watch.json"))), {})


class ReclaimTest(unittest.TestCase):
    """슬롯을 쥔 에디터: 유휴면 두 회차째 끔, 활동 중·user 등급은 그대로"""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(self.p("notify.py"), "w") as f:
            f.write(NOTIFY)
        self.ed = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.ed.kill)
        self.proj = self.p("ws")
        os.makedirs(os.path.join(self.proj, "Logs"))
        with open(os.path.join(self.proj, "Logs", "Editor.log"), "w") as f:
            f.write("x")
        os.makedirs(self.p("slots/slot-5"))
        cmd = f"{U} -projectPath {self.proj}"
        for n, v in (("pid", "1"), ("child", str(self.ed.pid)), ("name", "pr1756:playmode")):
            with open(self.p(f"slots/slot-5/{n}"), "w") as f:
                f.write(v)
        with open(self.p("table"), "w") as f:
            f.write(f"{self.ed.pid} 1 {cmd}\n")
        with open(self.p("ps"), "w") as f:
            f.write(f"{self.ed.pid} 1000 {cmd}\n")
        self.env = {**os.environ, "LRM_HUB_DIR": self.d.name, "LRM_NOTIFY": self.p("notify.py"),
                    "LRM_PS_RSS": self.p("ps"), "LRM_PS_TABLE": self.p("table"), "LRM_PS_CPU": self.p("cpu"),
                    "LRM_UNITY_PROBE": "/usr/bin/true", "LRM_UNITY_SLOT_DIR": self.p("slots"),
                    "LRM_UNITY_IDLE_S": "0", "LRM_UNITY_RECLAIM_GRACE_S": "3"}

    def cpu(self, v):
        with open(self.p("cpu"), "w") as f:
            f.write(f"{self.ed.pid} {v}\n")

    def twice(self):
        for _ in range(2):
            subprocess.run([sys.executable, SCRIPT], env=self.env, capture_output=True, text=True)
            time.sleep(1.1)

    def sent(self):
        try:
            return open(self.p("notify.py.log")).read().splitlines()
        except OSError:
            return []

    def test_idle_reclaimed(self):
        self.cpu(0.3)
        self.twice()
        self.assertIsNotNone(self.ed.wait(timeout=5))
        self.assertIn("유휴 Unity 회수", self.sent()[0])
        self.assertIn("slot-5", self.sent()[0])

    def test_busy_kept(self):
        self.cpu(80)
        self.twice()
        self.assertIsNone(self.ed.poll())
        self.assertEqual(self.sent(), [])

    def test_user_tier_kept(self):
        with open(self.p("slots/slot-5/tier"), "w") as f:
            f.write("user")
        self.cpu(0.3)
        self.twice()
        self.assertIsNone(self.ed.poll())
        self.assertEqual(self.sent(), [])


if __name__ == "__main__":
    unittest.main()
