"""병합 이벤트 스크립트 시험. gh·bd·정리·대기열은 가짜."""
import os
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "hubs", "scripts", "on_pr_merged.py")


def exe(path, body):
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, stat.S_IRWXU)


class OnPrMerged(unittest.TestCase):
    def setUp(self):
        d = self.d = tempfile.mkdtemp()
        self.state = "MERGED"
        exe(f"{d}/gh", "#!/bin/sh\necho '{\"number\":7,\"title\":\"t\",\"headRefName\":\"feat/x\",\"url\":\"u\",\"mergedBy\":{\"login\":\"me\"},\"state\":\"'\"$FAKE_STATE\"'\"}'\n")
        exe(f"{d}/bd", "#!/bin/sh\necho \"$*\" >> \"$FAKE_DIR/bd.log\"\ncase \"$1\" in\n"
                       " list) echo '[{\"id\":\"c1\",\"labels\":[\"branch:feat/x\"]},{\"id\":\"c2\",\"parent\":\"c1\",\"labels\":[\"branch:feat/x\"]},{\"id\":\"c3\"}]';;\n"
                       " comments) cat \"$FAKE_DIR/comments.json\" 2>/dev/null || echo '[]';;\n esac\n")
        exe(f"{d}/cleanup.sh", "#!/bin/sh\necho \"$*\" >> \"$FAKE_DIR/cleanup.log\"\n")
        exe(f"{d}/queue.py", "import os\nprint(os.environ.get('FAKE_QUEUE', ''))\n")
        os.makedirs(f"{d}/board")

    def run_it(self, *args, queue="12:00 회차=1 id=a 결과=waiting x", state="MERGED"):
        env = dict(os.environ, LRM_GH=f"{self.d}/gh", LRM_BD=f"{self.d}/bd", BOARD_DIR=f"{self.d}/board",
                   LRM_PR_CLEANUP=f"{self.d}/cleanup.sh", LRM_FEATURE_QUEUE_PY=f"{self.d}/queue.py", LRM_HUB_DIR=self.d,
                   FAKE_DIR=self.d, FAKE_QUEUE=queue, FAKE_STATE=state)
        p = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=env, timeout=30)
        return p.returncode, p.stdout.strip()

    def log(self, name):
        try:
            with open(f"{self.d}/{name}") as f:
                return f.read()
        except OSError:
            return ""

    def test_notes_parent_card_starts_cleanup_reports_only_notable(self):
        rc, out = self.run_it("o/r#7", queue="t 회차=1 id=a 결과=waiting w\nt 회차=1 id=b 결과=opened ok")
        self.assertEqual(rc, 0)
        self.assertIn("카드 기록 1건", out)
        self.assertIn("결과=opened", out)
        self.assertNotIn("waiting", out)
        self.assertIn("comment c1", self.log("bd.log"))
        self.assertNotIn("comment c2", self.log("bd.log"))
        for _ in range(20):
            if self.log("cleanup.log"):
                break
            __import__("time").sleep(0.1)
        self.assertIn("o/r#7 --apply --quiet", self.log("cleanup.log"))

    def test_nothing_to_report_is_silent(self):
        with open(f"{self.d}/comments.json", "w") as f:
            f.write('[{"text":"[gh-watch] PR #7 병합됨(병합 me)"}]')
        rc, out = self.run_it("o/r#7")
        self.assertEqual((rc, out), (0, ""))
        self.assertNotIn("comment c1", self.log("bd.log"))

    def test_not_merged_skips(self):
        rc, out = self.run_it("o/r#7", state="OPEN")
        self.assertEqual(rc, 0)
        self.assertIn("병합 아님", out)
        self.assertEqual(self.log("cleanup.log"), "")

    def test_bad_arg_is_2(self):
        self.assertEqual(self.run_it("7")[0], 2)

    def test_dry_run_writes_nothing(self):
        rc, out = self.run_it("o/r#7", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("맞는 카드 1", out)
        self.assertNotIn("comment", self.log("bd.log"))
        self.assertEqual(self.log("cleanup.log"), "")


if __name__ == "__main__":
    unittest.main()
