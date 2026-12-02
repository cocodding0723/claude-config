"""orca_item 시험: 가짜 orca 로 drain 이 옮긴 줄만 위치를 늘리고, 실패한 줄에서 멈추며, decide 는 needs-you 로 감."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts")
FAKE = """#!/bin/sh
echo "$@" >> "$LOG"
case "$*" in *"$FAIL_ON"*) [ -n "$FAIL_ON" ] && { echo '{"ok":false,"error":{"message":"x"}}'; exit 1; } ;; esac
echo '{"ok":true,"result":{"item":{"uid":"it-1","number":1}}}'
"""


class DrainTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(p("orca"), "w") as f:
            f.write(FAKE)
        os.chmod(p("orca"), 0o755)
        self.env = {**os.environ, "LOG": p("log"), "LRM_HUB_DIR": self.d.name, "LRM_REPORT_OUTBOX": p("box.jsonl"),
                    "LRM_REPORT_SINK": "orca", "ORCA_BIN": p("orca"), "FAIL_ON": ""}
        self.p = p

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, *args], env=env or self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def report(self, text, kind="info"):
        self.assertEqual(self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "ui-layer", "--task", "T0012", "--kind", kind, "--text", text).returncode, 0)

    def item(self, *args, env=None):
        return self.cli(os.path.join(SCRIPTS, "orca_item.py"), *args, env=env)

    def log(self):
        with open(self.p("log")) as f:
            return f.read().splitlines()

    def test_drain_moves_once_and_creates_item_once(self):
        self.assertEqual(self.item("pending").returncode, 1)
        self.report("첫 줄")
        self.report("둘째 줄")
        self.assertEqual(self.item("pending").returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 0건")
        self.assertEqual(self.item("pending").returncode, 1)
        log = self.log()
        self.assertEqual(sum(ln.startswith("bot item add") for ln in log), 1)
        self.assertEqual(sum(ln.startswith("bot item comment it-1") for ln in log), 2)

    def test_failure_stops_without_advancing(self):
        self.report("첫 줄")
        self.report("둘째 줄")
        r = self.item("drain", env={**self.env, "FAIL_ON": "둘째"})
        self.assertEqual(r.returncode, 1)
        with open(self.p("orca-drain.json")) as f:
            self.assertEqual(json.load(f)["done"], 1)
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 1건")

    def test_needs_you_options(self):
        r = self.item("needs-you", "it-1", "--ask", "어느 쪽?", "--option", "가 | 결과a", "--option", "나", "--recommended", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("set it-1 --status needs-you --ask 어느 쪽? --option 가 | 결과a --option 나 --recommended 1", self.log()[0])


if __name__ == "__main__":
    unittest.main()
