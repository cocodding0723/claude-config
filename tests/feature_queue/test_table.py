"""대기표(hubs/feature_queue.tsv) 형식 시험: 칸 수·id 형식·after 문법·open_args 필수 인자·첫 4건 조건"""
import os
import re
import shlex
import unittest

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "feature_queue.tsv")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COND_RE = re.compile(r"^(ticket:LRM-\d+|pr:\d+)$")
REQUIRED = ("--ticket", "--name", "--slug", "--type", "--goal", "--verify", "--out")
EXPECT_AFTER = {
    "iface-external": "ticket:LRM-1040",
    "iface-module": "ticket:LRM-1040",
    "event-dialog-split": "ticket:LRM-1040,pr:1291",
    "static-state-di": "ticket:LRM-1036",
}


def rows():
    with open(TABLE, encoding="utf-8") as f:
        return [ln.rstrip("\n").split("\t") for ln in f if ln.strip() and not ln.startswith("#")]


def opts(args):
    words = shlex.split(args)
    return {w: words[i + 1] for i, w in enumerate(words) if w.startswith("--") and i + 1 < len(words)}


class TableTest(unittest.TestCase):
    def test_four_columns(self):
        for r in rows():
            self.assertEqual(len(r), 4, r[0])

    def test_ids_and_after(self):
        got = {r[0]: r[1] for r in rows()}
        self.assertEqual(got, EXPECT_AFTER)
        for i, after in got.items():
            self.assertRegex(i, ID_RE)
            for c in after.split(","):
                self.assertRegex(c, COND_RE, i)

    def test_open_args(self):
        for i, _, args, _ in rows():
            o = opts(args)
            for k in REQUIRED:
                self.assertTrue(o.get(k), f"{i} {k} 없음")
            self.assertEqual(o["--slug"], i)
            self.assertEqual(o["--type"], "refactor")
            self.assertEqual(o["--project"], "lrm")


if __name__ == "__main__":
    unittest.main()
