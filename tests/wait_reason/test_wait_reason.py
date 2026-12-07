"""대기 사유 형식 검사(훅 lib/wait_reason)와 orca_item wait 헬퍼 시험. orca 는 가짜."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import wait_reason as wr  # noqa: E402

SCRIPTS = os.path.join(HERE, "..", "..", "hubs", "scripts")
GOOD = "조건: PR o/r#12 병합 · 깨울: 23721b12 · 마감: 12-08 18:00"


class GuardTest(unittest.TestCase):
    def test_good_note_passes(self):
        self.assertIsNone(wr.check(f"orca bot item set 80 --status waiting --note '{GOOD}'"))
        self.assertIsNone(wr.check("orca bot item set 80 --status waiting --note '조건: 작업자 ctx_1 종료\n깨울: ctx_1\n마감: 18:00'"))

    def test_missing_fields_denied(self):
        self.assertIn("깨울", wr.check("orca bot item set 80 --status waiting --note '조건: PR #12 병합 · 마감: 18:00'"))
        self.assertIn("마감", wr.check("X=1 orca bot item set 80 --status=waiting --reason '조건: 14:00 · 깨울: a1'"))
        self.assertIsNotNone(wr.check("orca bot item set 80 --status waiting"))
        self.assertIn("조건 종류", wr.check("orca bot item set 80 --status waiting --note '조건: 나중에 · 깨울: a · 마감: 내일'"))

    def test_note_file_denied(self):
        self.assertIsNotNone(wr.check("orca bot item set 80 --status waiting --note-file /tmp/x"))

    def test_other_commands_pass(self):
        self.assertIsNone(wr.check("orca bot item set 80 --status in-progress --note x"))
        self.assertIsNone(wr.check("echo 'orca bot item set 80 --status waiting'"))
        self.assertIsNone(wr.check("orca bot item comment 80 --text waiting"))

    def test_helper_note_satisfies_guard(self):
        sys.path.insert(0, SCRIPTS)
        import orca_item
        self.assertEqual(wr.missing(orca_item.wait_note("PR o/r#1 병합", "auto-1", "12-08 18:00")), [])


class HelperTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.orca = os.path.join(self.d.name, "orca")
        with open(self.orca, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "$LOG"\necho \'{"ok":true,"result":{}}\'\n')
        os.chmod(self.orca, 0o755)
        self.log = os.path.join(self.d.name, "log")
        self.env = {**os.environ, "ORCA_BIN": self.orca, "LOG": self.log, "LRM_HUB_DIR": self.d.name}

    def item(self, *args):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, "orca_item.py"), *args], env=self.env, capture_output=True, text=True)

    def test_wait_with_handoff_links_both(self):
        r = self.item("wait", "80", "--until", "작업자 ctx_9 종료", "--waker", "ctx_9", "--due", "12-08 18:00", "--handoff", "145", "--bot", "PR리뷰짱짱짱")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.log) as f:
            log = f.read().splitlines()
        self.assertTrue(log[0].startswith("bot item set 80 --status waiting --note 조건: 작업자 ctx_9 종료 · 깨울: ctx_9 · 마감: 12-08 18:00 · 넘김"))
        self.assertTrue(any(l.startswith("bot item comment 80 ") and "145" in l for l in log))
        self.assertTrue(any(l.startswith("bot item comment 145 ") and "80" in l for l in log))

    def test_wait_requires_fields(self):
        self.assertEqual(self.item("wait", "80", "--until", " ", "--waker", "a", "--due", "b").returncode, 1)
        self.assertEqual(self.item("wait", "80", "--until", "x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
