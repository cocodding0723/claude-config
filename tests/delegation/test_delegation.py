"""기간 위임 시험. 임시 HOME·허브에서 board-delegate 를 돌리고, 세션 기록의 '!' 줄·Slack 인용 대조를 확인함."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks", "lib"))
CLI = os.path.join(ROOT, "board", "bin", "board-delegate")
GUARD = os.path.join(ROOT, "claude", "hooks", "lib", "plan_write_guard.py")


class DelegationTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home, self.hub = os.path.join(d.name, "home"), os.path.join(d.name, "hub")
        os.makedirs(os.path.join(self.home, ".claude", "projects", "-k"))
        os.makedirs(self.hub)
        self.env = {**os.environ, "HOME": self.home, "LRM_HUB_DIR": self.hub, "CLAUDE_CODE_SESSION_ID": "sidD"}
        self.env.pop("CLAUDE_CONFIG_DIR", None)
        self.old = dict(os.environ)
        os.environ.update(HOME=self.home, LRM_HUB_DIR=self.hub)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old)))
        import delegation
        self.d = delegation

    def until(self, hours=2):
        return (datetime.datetime.now().astimezone() + datetime.timedelta(hours=hours)).isoformat(timespec="seconds")

    def cli(self, *args):
        return subprocess.run([sys.executable, CLI, *args], env=self.env, capture_output=True, text=True)

    def typed(self, *args, sid="sidD", content=None):
        """사용자가 프롬프트에서 친 '!' 줄을 세션 기록에 남김"""
        import shlex
        line = content if content is not None else "<bash-input>~/orca/board/bin/board-delegate " + " ".join(shlex.quote(a) for a in args) + "</bash-input>"
        rec = {"type": "user", "isSidechain": False, "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "message": {"role": "user", "content": line}}
        with open(os.path.join(self.home, ".claude", "projects", "-k", sid + ".jsonl"), "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def grant(self, *args):
        self.assertEqual(self.cli(*args).returncode, 0)
        self.typed(*args)

    def test_terminal_grant_with_typed_line_active(self):
        self.grant("LRM", "review", self.until(), "검수 위임")
        self.assertIsNotNone(self.d.active("review", ["lrm"]))
        self.assertIsNone(self.d.active("plan", ["LRM"]))
        self.assertIsNone(self.d.active("review", ["OTHER"]))

    def test_record_without_typed_line_ignored(self):
        """AI 가 원장 줄을 지어내도(세션 기록에 사용자 '!' 줄 없음) 인정 안 함"""
        self.assertEqual(self.cli("LRM", "review", self.until(), "x").returncode, 0)
        self.assertIsNone(self.d.active("review", ["LRM"]))

    def test_tool_result_line_not_user_input(self):
        args = ("LRM", "review", self.until(), "x")
        self.cli(*args)
        rec = {"type": "user", "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "message": {"role": "user", "content": [{"type": "tool_result", "content": "<bash-input>board-delegate LRM review</bash-input>"}]}}
        with open(os.path.join(self.home, ".claude", "projects", "-k", "sidD.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.assertIsNone(self.d.active("review", ["LRM"]))

    def test_merge_kind_refused(self):
        self.assertEqual(self.cli("LRM", "merge", self.until(), "병합 위임").returncode, 2)

    def test_span_over_24h_refused(self):
        self.assertEqual(self.cli("LRM", "review", self.until(30), "x").returncode, 2)

    def test_expired_inactive(self):
        self.grant("LRM", "jira", self.until(1), "x")
        self.assertIsNone(self.d.active("jira", ["LRM"], now=time.time() + 7200))

    def test_revoke_wins(self):
        self.grant("LRM", "review", self.until(), "x")
        time.sleep(0.01)
        self.grant("--revoke", "LRM", "review", "취소")
        self.assertIsNone(self.d.active("review", ["LRM"]))

    def test_checks_needs_evidence(self):
        self.grant("LRM", "review", self.until(), "x")
        self.assertIsNone(self.d.allows("review", ["LRM"]))
        self.assertIsNone(self.d.allows("review", ["LRM"], {"files": ["a.cs"], "passed": False}))
        self.assertIsNotNone(self.d.allows("review", ["LRM"], {"files": ["Assets/Scripts/Foo.cs"], "passed": True}))
        self.assertIsNone(self.d.allows("review", ["LRM"], {"files": ["Assets/UI/Main.prefab"], "passed": True}))

    def test_any_cond_without_evidence(self):
        self.grant("--cond", "any", "LRM", "jira", self.until(), "x")
        self.assertIsNotNone(self.d.allows("jira", ["LRM"]))

    def test_autopilot_days_and_any_only(self):
        self.grant("feat-x", "autopilot", "7d", "자율주행")
        rec = self.d.active("autopilot", ["feat-x"])
        self.assertIsNotNone(rec)
        self.assertEqual(rec["cond"], "any")
        self.assertIsNotNone(self.d.active("autopilot", ["feat-x"], now=time.time() + 6 * 86400))
        self.assertEqual(self.cli("feat-x", "autopilot", "8d", "x").returncode, 2)
        self.assertEqual(self.cli("--cond", "checks", "feat-x", "autopilot", "7d", "x").returncode, 2)
        self.assertEqual(self.cli("LRM", "review", "2d", "x").returncode, 2)  # 다른 종류는 24시간 상한 유지

    def test_autopilot_revoke(self):
        self.grant("feat-x", "autopilot", "3d", "x")
        time.sleep(0.01)
        self.grant("--revoke", "feat-x", "autopilot", "끄기")
        self.assertIsNone(self.d.active("autopilot", ["feat-x"]))

    def slack(self, quote, said, hours=2):
        """Orca 항목 77 에 owner 가 said 로 답한 상태(12-09 승인 원천은 항목 답)"""
        item = {"events": [{"id": "e1", "kind": "commented", "actor": {"kind": "owner"}, "data": {"text": said}, "at": int(time.time() * 1000)}]}
        pa, old = self.d.plan_approval, self.d.plan_approval.show_item
        pa.show_item = lambda n: item if str(n) == "77" else None
        self.addCleanup(setattr, pa, "show_item", old)
        os.makedirs(os.path.join(self.hub, "delegations"), exist_ok=True)
        rec = {"id": "d1", "kind": "sheet", "project": "feat-x", "cond": "any", "until": self.until(hours),
               "approver_quote": quote, "source": {"item": 77}}
        with open(os.path.join(self.hub, "delegations", "d1.json"), "w") as f:
            json.dump(rec, f, ensure_ascii=False)

    def test_slack_quote_matches(self):
        self.slack("시트 반영 18시까지 위임", "오늘 시트 반영 18시까지 위임할게")
        self.assertIsNotNone(self.d.allows("sheet", ["feat-x"]))

    def test_slack_quote_not_said_ignored(self):
        self.slack("계획 승인 18시까지 위임", "확인")
        self.assertIsNone(self.d.active("sheet", ["feat-x"]))

    def test_slack_quote_without_word_ignored(self):
        self.slack("좋아", "좋아")
        self.assertIsNone(self.d.active("sheet", ["feat-x"]))

    def test_slack_span_over_24h_ignored(self):
        self.slack("위임", "위임", hours=30)
        self.assertIsNone(self.d.active("sheet", ["feat-x"]))

    def guard(self, ev, role=""):
        p = subprocess.run([sys.executable, GUARD], input=json.dumps(ev), env={**self.env, "ORCA_ROLE": role}, capture_output=True, text=True)
        return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout.strip() else "pass"

    def test_guard_blocks_ledger_and_cli(self):
        led = os.path.join(self.hub, "delegations.jsonl")
        self.assertEqual(self.guard({"tool_name": "Write", "tool_input": {"file_path": led}}, "main"), "deny")
        self.assertEqual(self.guard({"tool_name": "Bash", "tool_input": {"command": f"echo x >> {led}"}}, "main"), "deny")
        self.assertEqual(self.guard({"tool_name": "Bash", "tool_input": {"command": f"{CLI} LRM review 18:00 x"}}, "main"), "deny")
        self.assertEqual(self.guard({"tool_name": "Bash", "tool_input": {"command": f"{CLI} --help"}}), "pass")

    def test_guard_slack_dir_main_only(self):
        p = os.path.join(self.hub, "delegations", "d1.json")
        self.assertEqual(self.guard({"tool_name": "Write", "tool_input": {"file_path": p, "content": "{}"}}), "deny")
        self.assertEqual(self.guard({"tool_name": "Write", "tool_input": {"file_path": p, "content": "{}"}}, "main"), "pass")


if __name__ == "__main__":
    unittest.main()
