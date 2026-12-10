"""bot_chat 시험: 기본은 요청마다 새 대화방, --reuse 면 허브별 대화방 찾기·기록·이어 쓰기. 가짜 orca 실행 함수만 씀."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import bot_chat  # noqa: E402


class BotChatTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "bot-chats.json")
        self.rows = [{"id": "home", "title": "Home"}]
        self.sent = []

    def run_orca(self, a, t):
        if a[:2] == ["bot", "chats"]:
            return 0, {"result": {"chats": list(self.rows)}}
        self.sent.append(a)
        if a[a.index("--chat") + 1] == "new":  # 실제 orca 처럼 제목 = --subject 인 새 대화방
            self.rows.append({"id": f"c{len(self.rows)}", "title": a[a.index("--subject") + 1]})
        return 0, {}

    def chat_of(self, n):
        a = self.sent[n]
        return a[a.index("--chat") + 1]

    def test_default_new_chat_per_request(self):
        bot_chat.send(self.run_orca, "feat-mail", "CI 대기", "b", path=self.path)
        bot_chat.send(self.run_orca, "feat-mail", "정리", "b", path=self.path)
        self.assertEqual((self.chat_of(0), self.chat_of(1)), ("new", "new"))

    def test_first_new_then_reuse_and_record(self):
        rc, chat = bot_chat.send(self.run_orca, "feat-mail", "CI 대기", "범위: PR 1\n완료 기준: 통과", path=self.path, reuse=True)
        self.assertEqual((rc, self.chat_of(0)), (0, "new"))
        self.assertEqual(chat, "c1")
        self.assertEqual(bot_chat.load(self.path), {"통합": {"feat-mail": "c1"}})
        bot_chat.send(self.run_orca, "feat-mail", "정리", "범위: 작업 공간", path=self.path, reuse=True)
        self.assertEqual(self.chat_of(1), "c1")
        bot_chat.send(self.run_orca, "feat-other", "정리", "x", path=self.path, reuse=True)
        self.assertEqual(self.chat_of(2), "new")  # 허브가 다르면 따로

    def test_closed_chat_falls_back_to_new(self):
        bot_chat.remember(self.path, "통합", "feat-mail", "gone")
        self.assertEqual(bot_chat.resolve(self.run_orca, "feat-mail", path=self.path), "new")

    def test_list_failure_uses_record(self):
        bot_chat.remember(self.path, "통합", "feat-mail", "c9")
        self.assertEqual(bot_chat.resolve(lambda a, t: (1, None), "feat-mail", path=self.path), "c9")

    def test_send_failure_rc1(self):
        rc, _ = bot_chat.send(lambda a, t: (1, None), "feat-mail", "s", "b", path=self.path)
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
