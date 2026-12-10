"""poll_guard 시험: sleep 합계·for 반복·셸 루프, 같은 결과 반복만 세는 우편·PR 확인, 새 우편 알림 예외."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "claude", "hooks", "lib"))
import poll_guard as pg  # noqa: E402

NOW = 1_000_000.0


def hook(cmd, out=None, transcript=""):
    return {"tool_input": {"command": cmd}, "tool_response": out if out is not None else {"stdout": ""}, "transcript_path": transcript}


class SleepTest(unittest.TestCase):
    def denied(self, cmd):
        return pg.pre(hook(cmd), {}, NOW) is not None

    def test_short_sleep_passes(self):
        self.assertFalse(self.denied("sleep 5 && curl localhost"))

    def test_long_sleep_denied(self):
        self.assertTrue(self.denied("sleep 60"))
        self.assertTrue(self.denied("sleep 2m; gh pr view 3"))

    def test_chained_sleeps_summed(self):
        self.assertTrue(self.denied("sleep 20 && sleep 20 && sleep 20"))
        self.assertFalse(self.denied("sleep 10; sleep 10"))

    def test_for_loop_multiplied(self):
        self.assertTrue(self.denied("for i in 1 2 3; do sleep 20; done"))
        self.assertTrue(self.denied("for i in {1..5}; do x; sleep 5; done"))
        self.assertFalse(self.denied("for i in 1 2; do sleep 3; done"))
        self.assertTrue(self.denied("for f in $(ls); do sleep 1; done"), "반복 횟수를 모르면 거부")

    def test_while_loop_denied(self):
        self.assertTrue(self.denied("while true; do x; sleep 5; done"))

    def test_word_sleep_not_command(self):
        self.assertFalse(self.denied("echo sleeper 900"))


class RepeatTest(unittest.TestCase):
    def setUp(self):
        self.state = {}

    def call(self, cmd, out, at=NOW, transcript=""):
        """pre 판정 뒤 통과하면 post 기록. 거부면 True"""
        h = hook(cmd, out, transcript)
        if pg.pre(h, self.state, at):
            return True
        pg.post(h, self.state, at)
        return False

    def test_mail_with_new_messages_never_denied(self):
        for i in range(6):
            self.assertFalse(self.call("orca orchestration check", {"stdout": f"msg {i}"}))

    def test_empty_mail_third_denied(self):
        self.assertFalse(self.call("orca orchestration check", {"stdout": ""}))
        self.assertFalse(self.call("orca orchestration check", {"stdout": ""}))
        self.assertTrue(self.call("orca orchestration check", {"stdout": ""}))

    def test_wait_not_counted(self):
        for _ in range(4):
            self.assertFalse(self.call("orca orchestration check --wait", {"stdout": ""}))

    def test_notice_allows_check(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("You have 2 orchestration messages")
        self.addCleanup(os.unlink, f.name)
        self.state = {"mail": {"finger": "x", "same": 2, "at": os.path.getmtime(f.name) - 1}}
        self.assertIsNone(pg.pre(hook("orca orchestration check", transcript=f.name), self.state, os.path.getmtime(f.name)))

    def test_pr_changed_state_resets(self):
        self.assertFalse(self.call("gh pr view 12 --json state", {"stdout": "pending"}))
        self.assertFalse(self.call("gh pr checks 12", {"stdout": "pending"}))
        self.assertFalse(self.call("git push", {"stdout": ""}))
        self.assertFalse(self.call("gh pr view 12", {"stdout": "pass"}), "push 뒤는 초기화")
        self.assertFalse(self.call("gh pr view 12", {"stdout": "pass"}))
        self.assertTrue(self.call("gh pr view 12", {"stdout": "pass"}))
        self.assertFalse(self.call("gh pr view 13", {"stdout": "pass"}), "다른 PR 은 따로")

    def test_new_event_turn_allows_pr_view(self):
        """같은 채팅에서 PR 이벤트를 연달아 받는 봇: 새 턴 뒤 보기는 막지 않음"""
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps({"type": "assistant"}) + "\n" + json.dumps({"type": "user", "message": {"content": "PR 5 checks finished"}}) + "\n")
        self.addCleanup(os.unlink, f.name)
        self.state = {"pr:5": {"finger": "f", "same": 2, "at": os.path.getmtime(f.name) - 1}}
        self.assertIsNone(pg.pre(hook("gh pr view 5", transcript=f.name), self.state, os.path.getmtime(f.name)))

    def test_tool_result_is_not_new_turn(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps({"type": "assistant"}) + "\n" + json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}) + "\n")
        self.addCleanup(os.unlink, f.name)
        self.state = {"pr:5": {"finger": "f", "same": 2, "at": os.path.getmtime(f.name) - 1}}
        self.assertIsNotNone(pg.pre(hook("gh pr view 5", transcript=f.name), self.state, os.path.getmtime(f.name)))

    def test_window_expires(self):
        self.call("gh pr view 1", {"stdout": "a"})
        self.call("gh pr view 1", {"stdout": "a"})
        self.assertFalse(self.call("gh pr view 1", {"stdout": "a"}, at=NOW + pg.WINDOW + 1))

    def test_deny_names_next_command(self):
        self.state = {"pr:5": {"finger": "f", "same": 2, "at": NOW}}
        out = json.loads(pg.pre(hook("gh pr view 5"), self.state, NOW))["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", out, "경고만, 차단 안 함")
        reason = out["additionalContext"]
        self.assertIn("orca automations watch-pr", reason)
        self.assertNotIn("--bot PR ", reason)


if __name__ == "__main__":
    unittest.main()
