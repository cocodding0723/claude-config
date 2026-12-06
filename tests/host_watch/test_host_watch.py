"""host_watch 시험: 가짜 ssh·가짜 알림으로 경고는 연속 실패 기준을 넘을 때 1회, 복구는 1회만 보냄."""
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts", "host_watch.py")
NOTIFY = "import sys\nopen(sys.argv[0] + '.log', 'a').write(sys.argv[-1] + '\\n')\n"


class HostWatchTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(self.p("notify.py"), "w") as f:
            f.write(NOTIFY)
        self.ssh(1)
        self.env = {**os.environ, "LRM_HUB_DIR": self.d.name, "LRM_NOTIFY": self.p("notify.py"), "LRM_SSH": self.p("ssh")}

    def ssh(self, rc):
        with open(self.p("ssh"), "w") as f:
            f.write(f"#!/bin/sh\necho 'connect timed out' >&2\nexit {rc}\n")
        os.chmod(self.p("ssh"), 0o755)

    def run_(self, *args, **env):
        return subprocess.run([sys.executable, SCRIPT, *args], env={**self.env, **env}, capture_output=True, text=True)

    def sent(self):
        try:
            with open(self.p("notify.py.log")) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_pc_warns_after_two_fails_then_recovers_once(self):
        self.assertEqual(self.run_("pc").returncode, 3)
        self.assertEqual(self.sent(), [], "한 번 실패는 알리지 않음")
        self.run_("pc")
        self.run_("pc")
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("connect timed out", self.sent()[0])
        self.ssh(0)
        self.assertEqual(self.run_("pc").returncode, 0)
        self.run_("pc")
        self.assertEqual(len(self.sent()), 2)
        self.assertTrue(self.sent()[1].startswith("✅ 복구"))

    def test_disk_below_limit_warns_and_dry_run_keeps_state(self):
        r = self.run_("disk", "--dry-run", LRM_DISK_ALERT_GB="1000000")
        self.assertEqual(r.returncode, 3)
        self.assertIn("[dry-run] host-disk", r.stdout)
        self.assertFalse(os.path.exists(self.p("host-watch.json")))
        self.assertEqual(self.run_("disk", LRM_DISK_ALERT_GB="0").returncode, 0)
        self.assertEqual(self.sent(), [])


if __name__ == "__main__":
    unittest.main()
