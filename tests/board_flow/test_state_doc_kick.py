"""상태 문서 자동 재생성 신호(board_flow.state_doc_kick): 띄우는 명령, 끄기, 카드 id 아닌 인자 무시, 실패 무시."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402


class Kick(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.env = mock.patch.dict(os.environ, {bf.STATE_DOC_ENV: "", bf.STATE_DOC_GEN_ENV: ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def popen(self, cmd, **kw):
        self.calls.append((cmd, kw))

    def test_runs_generator_in_background(self):
        self.assertTrue(bf.state_doc_kick("lrm-quxg.3", popen=self.popen))
        cmd, kw = self.calls[0]
        self.assertTrue(cmd[1].endswith("feature_state_doc.py") and os.path.isfile(cmd[1]))
        self.assertEqual(cmd[2], "lrm-quxg.3")
        self.assertTrue(kw["start_new_session"], "본 흐름과 분리")

    def test_off_and_non_card_args(self):
        for arg in ("--review-batch", "", "co", "LRM-1"):
            self.assertFalse(bf.state_doc_kick(arg, popen=self.popen), arg)
        os.environ[bf.STATE_DOC_ENV] = "off"
        self.assertFalse(bf.state_doc_kick("lrm-x", popen=self.popen))
        self.assertEqual(self.calls, [])

    def test_failure_is_swallowed(self):
        def boom(*a, **k):
            raise OSError("없음")
        self.assertFalse(bf.state_doc_kick("lrm-x", popen=boom))


if __name__ == "__main__":
    unittest.main()
