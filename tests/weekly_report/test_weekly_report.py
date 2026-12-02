"""weekly_report.py 검증. 허브 폴더·원장·hub_report 는 임시 폴더의 가짜."""
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "hubs", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "lib"))
import weekly_report as wr  # noqa: E402

MON_10 = int(datetime.datetime(2026, 11, 30, 10, 0).timestamp())  # 월요일 10시(지역 시각)
H = 3600
FAKE = """#!/usr/bin/env python3
import os, sys
open(os.environ["CALLS"], "a").write("\\x1f".join(sys.argv[1:]) + "\\x1e")
sys.exit(int(os.environ.get("REPORT_RC", "0")))
"""


def e(at, kind, task="", actor="bot", **data):
    return {"id": f"{kind}:{at}:{task}:{len(data)}", "src": "t", "at": at, "kind": kind, "task": task, "hub": "", "actor": actor, "ref": "", "data": data}


def week(t0):
    rows = [e(t0, "report.done", "LRM-1", "ai"), e(t0 + 10, "gh.ci_done", "LRM-1", result="failure", workflow="PR Test"),
            e(t0 + H, "gh.pr_merged", "LRM-1"), e(t0, "hook.deny", "LRM-1", reason="git reset")]
    for i in range(4):
        did = f"D-RDY{t0}{i}"
        rows += [e(t0 + i, "report.decide", decision_id=did), e(t0 + i + 1800, "decision.answer", "", "user", decision_id=did, pick=1)]
    return rows


class Weekly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cc-weekly.")
        self.env = dict(os.environ)
        fake = os.path.join(self.tmp, "fake_report.py")
        with open(fake, "w") as f:
            f.write(FAKE)
        os.environ.update({"LRM_HUB_DIR": os.path.join(self.tmp, "hub"), "LRM_EVENTS": os.path.join(self.tmp, "ev.jsonl"),
                           "BOARD_INCIDENTS": os.path.join(self.tmp, "inc.jsonl"), "LRM_TRANSCRIPT_DIRS": os.path.join(self.tmp, "x"),
                           "LRM_CODEX_SESSIONS": os.path.join(self.tmp, "x"), "LRM_METRICS_NOW": str(MON_10),
                           "LRM_HUB_REPORT": fake, "CALLS": os.path.join(self.tmp, "calls")})
        os.environ.pop("LRM_WEEKLY_AT", None)
        os.environ.pop("LRM_WEEKLY_DIR", None)
        with open(os.environ["LRM_EVENTS"], "w") as f:
            for r in week(MON_10 - 3 * 86400) + week(MON_10 - 10 * 86400):
                f.write(json.dumps(r) + "\n")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def calls(self):
        try:
            return [c.split("\x1f") for c in open(os.environ["CALLS"]).read().split("\x1e") if c]
        except OSError:
            return []

    def test_due_once_per_week(self):
        self.assertEqual(wr.due_slot(datetime.datetime(2026, 11, 30, 8, 0)), "")  # 월요일 9시 전
        self.assertEqual(wr.due_slot(datetime.datetime(2026, 11, 30, 9, 0)), "2026-W49")
        self.assertEqual(wr.due_slot(datetime.datetime(2026, 12, 2, 1, 0)), "2026-W49")  # 놓쳐도 그 주 안에 보고
        self.assertEqual(wr.main(["--if-due"]), 0)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(wr.main(["--if-due"]), 0)
        self.assertEqual(len(self.calls()), 1)  # 같은 주 두 번째는 건너뜀

    def test_report_shape(self):
        wr.main([])
        args = self.calls()[0]
        self.assertEqual(args[:9], ["add", "--hub", "main", "--task", "없음", "--kind", "info", "--auto", "--text"])
        text = args[9]
        lines = text.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("주간 병목 1) 결정 대기 D-RDY 4건"), lines[0])
        self.assertIn("지난주", lines[0])
        self.assertNotIn(" / ", text)
        self.assertLessEqual(len(text), 400)
        detail = open(args[args.index("--file") + 1]).read()
        self.assertIn("지난주 대비", detail)
        self.assertIn("① 첫 리뷰 통과율: 0.0%(지난주 0.0%)", detail)

    def test_dry_run_keeps_week_open(self):
        wr.main(["--dry-run"])
        self.assertIn("--dry-run", self.calls()[0])
        self.assertTrue(wr.due_slot())

    def test_report_failure(self):
        os.environ["REPORT_RC"] = "1"
        self.assertEqual(wr.main([]), 1)
        self.assertTrue(wr.due_slot())  # 실패한 주는 다음 회차에 다시

    def test_no_data_still_reports(self):
        os.remove(os.environ["LRM_EVENTS"])
        self.assertEqual(wr.main([]), 0)
        self.assertIn("병목 후보 없음", self.calls()[0][9])

    def test_real_hub_report_accepts_text(self):
        """실제 hub_report.py 양식 검사(--dry-run)를 통과하는지"""
        os.environ["LRM_HUB_REPORT"] = os.path.join(SCRIPTS, "hub_report.py")
        os.environ["LRM_HUB_DIR"] = os.path.join(self.tmp, "hub")
        self.assertEqual(wr.main(["--dry-run"]), 0)


if __name__ == "__main__":
    unittest.main()
