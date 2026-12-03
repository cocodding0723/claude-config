"""--task 없음 자동 채우기·작업 번호 필수 검사 시험. 임시 장부만 씀."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "hubs", "scripts", "hub_report.py")
DECIDE = ["--options", "1=오전 9시 => 출근 전 알림,2=오전 10시 => 출근 뒤 알림", "--recommend", "1", "--decision-id", "D-FILL1", "--reversible", "보통", "--no-doc",
          "--text", "알림 시각 정하기\n배경: 화면마다 달라 하나로 맞춤\n용어: 푸시 — 앱 밖 알림"]


class TaskFillTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = self.p = lambda n: os.path.join(self.dir.name, n)  # noqa: E731
        self.env = {**os.environ, "LRM_HUB_DIR": self.dir.name, "LRM_REPORT_OUTBOX": p("box.jsonl"), "LRM_TASKS": p("tasks.jsonl")}
        self.env.pop("LRM_TASK", None)
        rows = [{"id": "T0001", "text": "옛 일", "hub": "ui-layer", "state": "완료", "updated_at": "2026-11-20T10:00:00+09:00"},
                {"id": "T0002", "text": "버튼 정렬", "hub": "ui-layer", "state": "진행", "updated_at": "2026-11-21T10:00:00+09:00"},
                {"id": "T0003", "text": "문구 수정", "hub": "ui-layer", "state": "배정", "updated_at": "2026-11-22T10:00:00+09:00"},
                {"id": "T0004", "text": "다른 허브", "hub": "data", "state": "진행", "updated_at": "2026-11-23T10:00:00+09:00"}]
        with open(p("tasks.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)

    def run_add(self, *args, hub="ui-layer", task="없음", kind="info"):
        extra = list(args) or ["--text", "진행 보고"]
        return subprocess.run([sys.executable, "-I", SCRIPT, "add", "--hub", hub, "--task", task, "--kind", kind, *extra],
                              env=self.env, capture_output=True, text=True)

    def add(self, **kw):
        r = self.run_add(**kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.p("box.jsonl"), encoding="utf-8") as f:
            return json.loads(f.readlines()[-1])["task"], r.stderr

    def test_latest_live_task_of_hub(self):
        task, err = self.add()
        self.assertEqual(task, "T0003")
        self.assertIn("작업 번호 자동: T0003", err)

    def test_session_task_env_wins(self):
        self.env["LRM_TASK"] = "T0002"
        self.assertEqual(self.add()[0], "T0002")

    def test_env_task_not_in_ledger_ignored(self):
        self.env["LRM_TASK"] = "T9999"
        self.assertEqual(self.add()[0], "T0003")

    def test_explicit_task_kept(self):
        self.assertEqual(self.add(task="T0001")[0], "T0001")

    def test_hub_without_live_task_stays_none(self):
        self.assertEqual(self.add(hub="vfx")[0], "없음")

    def test_decide_and_done_without_task_rejected(self):
        for kind, args in (("decide", DECIDE), ("done", ["--text", "끝"])):
            r = self.run_add(*args, hub="vfx", kind=kind)
            self.assertEqual(r.returncode, 2, kind)
            self.assertIn("task_ledger.py list --hub vfx", r.stderr)

    def test_info_without_task_warns_only(self):
        task, err = self.add(hub="vfx")
        self.assertEqual(task, "없음")
        self.assertIn("경고: --task 없음", err)

    def test_exempt_card_feature_auto_and_no_ledger_pass(self):
        cases = [dict(hub="merge-batch"), dict(hub="feat-mail"), dict(hub="vfx", extra=["--card", "lrm-x1"]), dict(hub="vfx", extra=["--auto"])]
        for c in cases:
            r = self.run_add("--text", "끝", *c.get("extra", []), hub=c["hub"], kind="done")
            self.assertEqual(r.returncode, 0, (c, r.stderr))
        os.remove(self.p("tasks.jsonl"))
        self.assertEqual(self.run_add("--text", "끝", hub="vfx", kind="done").returncode, 0)


if __name__ == "__main__":
    unittest.main()
