"""이미 답한 질문 재게시 방지 시험(12-09 항목 453): 판정·훅 거부·drain 생략·기한 만료 생략."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
SCRIPTS = os.path.join(ROOT, "hubs", "scripts")
sys.path.insert(0, SCRIPTS)
import item_asked  # noqa: E402

Q = "다음 재촬영을 어떤 방식으로 할까?"
EVENTS = [
    {"id": "e1", "kind": "commented", "actor": {"kind": "bot"}, "data": {"text": "x", "ask": {"questions": [{"prompt": Q}]}}},
    {"id": "e2", "kind": "commented", "actor": {"kind": "owner"}, "data": {"text": "지금 방식", "answers": "e1"}},
    {"id": "e3", "kind": "commented", "actor": {"kind": "bot"}, "data": {"text": "보고 문서: https://claude.ai/artifact/r1"}},
]
FAKE = """#!/bin/sh
echo "$@" >> "$LOG"
case "$*" in "bot item show"*) cat "$EVENTS_JSON"; exit 0 ;; esac
echo '{"ok":true,"result":{"item":{"uid":"it-1","number":1}}}'
"""


class JudgeTest(unittest.TestCase):
    def test_answered_same_question(self):
        self.assertEqual(item_asked.answer_of(EVENTS, "다음 재촬영을 어떤 방식으로 할까 (기한 12-09 21:00, 답 없으면 1번)"), "지금 방식")

    def test_unanswered_or_other_question(self):
        self.assertEqual(item_asked.answer_of(EVENTS[:1], Q), "")
        self.assertEqual(item_asked.answer_of(EVENTS, "배경색은 어떻게 할까?"), "")

    def test_free_comment_is_not_answer(self):
        ev = [EVENTS[0], {"id": "e2", "kind": "commented", "actor": {"kind": "owner"}, "data": {"text": "음"}}]
        self.assertEqual(item_asked.answer_of(ev, Q), "")

    def test_pages_followed(self):
        pages = {None: {"events": EVENTS[:1], "nextCursor": "e1"}, "e1": {"events": EVENTS[1:]}}
        got = item_asked.events_of("453", lambda a: pages[a[2] if len(a) > 1 else None])
        self.assertEqual(len(got), len(EVENTS))


class FakeOrca(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(p("orca"), "w") as f:
            f.write(FAKE)
        os.chmod(p("orca"), 0o755)
        with open(p("ev.json"), "w") as f:
            json.dump({"ok": True, "result": {"item": {"uid": "it-1"}, "events": EVENTS}}, f, ensure_ascii=False)
        self.env = {**os.environ, "LOG": p("log"), "EVENTS_JSON": p("ev.json"), "ORCA_BIN": p("orca"),
                    "LRM_HUB_DIR": self.d.name, "PATH": self.d.name + ":" + os.environ["PATH"]}
        self.p = p

    def log(self):
        with open(self.p("log")) as f:
            return f.read()

    def test_hook_denies_repeat(self):
        cmd = f"\"${{ORCA_CLI_COMMAND:-orca}}\" bot item set 453 --status needs-you --ask '{Q}' --option a"
        hook = os.path.join(ROOT, "claude", "hooks", "item-ask-guard.sh")
        r = subprocess.run([hook], input=json.dumps({"tool_input": {"command": cmd}}), env=self.env, capture_output=True, text=True)
        self.assertIn('"deny"', r.stdout)
        r = subprocess.run([hook], input=json.dumps({"tool_input": {"command": "orca bot item set 453 --ask '새 질문?'"}}),
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")

    def test_ask_skips_answered(self):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "orca_item.py"), "needs-you", "it-1", "--ask", Q, "--option", "a", "--option", "b"],
                           env=self.env, capture_output=True, text=True)
        log = self.log()
        self.assertNotIn("--status needs-you", log, r.stderr)
        self.assertIn("이미 답한 질문", log)

    def test_expire_does_not_override_answer(self):
        with open(self.p("orca-deadlines.json"), "w") as f:
            json.dump({"it-1": {"did": "D-1", "default": 2, "label": "b", "due": 0, "ws": "", "hub": "h", "text": Q}}, f)
        subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {SCRIPTS!r}); import orca_item; print(orca_item.expire())"],
                       env=self.env, capture_output=True, text=True)
        self.assertNotIn("기한 지나", self.log())
        with open(self.p("orca-deadlines.json")) as f:
            self.assertEqual(json.load(f), {})


if __name__ == "__main__":
    unittest.main()
