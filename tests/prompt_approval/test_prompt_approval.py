"""대화 직접 지시 판정 시험(12-10 ready·병합 규칙, 봇 세션). 임시 세션 기록만 씀."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import prompt_approval as pa  # noqa: E402

NOW = dt.datetime(2026, 12, 9, 23, 10, 30, tzinfo=dt.timezone.utc)
AT = "2026-12-09T23:10:08Z"


class AsksTest(unittest.TestCase):
    def test_merge_order(self):
        for c in ("병합하고 빌드 ㄱㄱ", "머지 진행해", "420 병합해"):
            self.assertTrue(pa.asks(c, "merge", "420"), c)
            self.assertTrue(pa.asks(c, "ready", "420"), c)

    def test_ready_order_is_not_merge(self):
        self.assertTrue(pa.asks("ready 로 바꿔", "ready"))
        self.assertFalse(pa.asks("ready 로 바꿔", "merge"))
        self.assertFalse(pa.asks("PR 올려", "ready"))  # 생성 지시

    def test_refusal_question_quote_other_pr(self):
        for c in ("병합 보류해", "병합하지 마", "병합해도 돼?", "병합하라고 하면 해", "426 병합해"):
            self.assertFalse(pa.asks(c, "merge", "420"), c)


class FindTest(unittest.TestCase):
    def write(self, rows, project):
        d = tempfile.mkdtemp()
        proj = os.path.join(d, "projects", project)
        os.makedirs(proj)
        path = os.path.join(proj, "s1.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        return {"transcript_path": path, "session_id": "s1"}, d

    def line(self, content, **kw):
        return {"type": "user", "timestamp": AT, "message": {"role": "user", "content": content}, **kw}

    def find(self, rows, kind="merge", project=None):
        project = project or pa.main_role.project_key(os.path.expanduser("~/.orca/bots/bot"))
        ev, d = self.write(rows, project)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": d, "ORCA_ROLE": ""}):
            return pa.find(ev, kind, NOW, "420")

    def test_bot_session_text_block(self):
        self.assertTrue(self.find([self.line([{"type": "text", "text": "병합하고 빌드 ㄱㄱ"}])]))

    def test_bot_session_excludes_orca_notes_and_tools(self):
        self.assertFalse(self.find([self.line([{"type": "text", "text": "[Orca: owner said 병합 ㄱㄱ]"}])]))
        self.assertFalse(self.find([self.line([{"type": "text", "text": "──── From: ORCA:ITEMS\n병합 ㄱㄱ"}])]))
        self.assertFalse(self.find([self.line([{"type": "tool_result", "content": "병합 ㄱㄱ"}])]))
        self.assertFalse(self.find([self.line([{"type": "text", "text": "병합 ㄱㄱ"}], isMeta=True)]))

    def test_worker_session_not_counted(self):
        rows = [self.line([{"type": "text", "text": "병합 ㄱㄱ"}])]
        self.assertFalse(self.find(rows, project="-Users-x-orca-workspaces-repo-ws"))

    def test_old_prompt_expires(self):
        row = self.line([{"type": "text", "text": "병합 ㄱㄱ"}])
        row["timestamp"] = "2026-12-09T21:00:00Z"
        self.assertFalse(self.find([row]))


if __name__ == "__main__":
    unittest.main()
