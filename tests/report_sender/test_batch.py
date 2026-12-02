"""진행 알림 묶음 시험: info 는 주기 동안 모았다가 허브별 한 글, 같은 내용은 1줄, done 은 바로. 가짜 전송 스크립트만 씀."""
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import hub_report  # noqa: E402
import report_sender  # noqa: E402

FAKE = os.path.join(HERE, "fake_notify.py")


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = self.p = lambda n: os.path.join(self.dir.name, n)
        with open(p("batch.tsv"), "w", encoding="utf-8") as f:
            f.write("# 표\n*\t30\nfast\t0\n")
        self.conf = report_sender.Conf(outbox=p("box.jsonl"), state=p("state.json"), notify=FAKE, ledger=p("ledger.tsv"),
                                       sync_state=p("sync.json"), sent=p("sent.jsonl"), log=p("log.txt"), backoff_s=0,
                                       batch=p("batch.tsv"))
        os.environ["FAKE_DIR"] = self.dir.name
        self.addCleanup(os.environ.pop, "FAKE_DIR", None)

    def add(self, text, kind="info", hub="feat-ingame-minigame", at=None, task="없음"):
        rep = hub_report.make_report(hub, task, kind, text, [])
        return hub_report.add(self.conf.outbox, rep, at if at is not None else time.time(), False)[0]

    def calls(self):
        try:
            with open(self.p("calls.jsonl"), encoding="utf-8") as f:
                return [json.loads(ln)["args"] for ln in f]
        except FileNotFoundError:
            return []

    def test_four_infos_in_13s_wait_then_one_post(self):
        now = time.time()
        for i in range(4):  # 12-02 16:15:10~23 실측: 13초 안에 4건
            self.add(f"단계 {i} 진행", at=now - 5 + i)
        res = report_sender.run(self.conf)
        self.assertEqual(self.calls(), [])
        self.assertTrue(any(ln.startswith("묶음 대기") for ln in res["lines"]))
        self.dir2 = None
        # 주기 경과 뒤 한 글
        with open(self.conf.outbox, encoding="utf-8") as f:
            rows = [json.loads(ln) for ln in f]
        with open(self.conf.outbox, "w", encoding="utf-8") as f:
            for r in rows:
                r["at"] -= 31 * 60
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        res = report_sender.run(self.conf)
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertIn("4건", calls[0][-1])
        self.assertEqual(res["sent"], 4)
        self.assertEqual(report_sender.run(self.conf)["sent"], 0)  # 다시 안 보냄
        report_sender.load_state(self.conf.state)  # 상태 모양 유효

    def test_same_text_one_line_and_repeat_dropped(self):
        old = time.time() - 31 * 60
        self.add("리뷰 대기 중 12:00", at=old)
        self.add("리뷰 대기 중 12:05", at=old + 1)
        report_sender.run(self.conf)
        self.assertIn("×2", self.calls()[0][-1])
        self.add("리뷰 대기 중 12:40", at=old + 2)
        report_sender.run(self.conf)
        self.assertEqual(len(self.calls()), 1)  # 직전 묶음과 같은 줄은 글 없이 처리

    def test_done_and_zero_window_go_now(self):
        self.add("끝", kind="warn")
        self.add("바로", hub="fast")
        report_sender.run(self.conf)
        self.assertFalse(any("진행 묶음" in c[-1] for c in self.calls()))
        self.assertGreaterEqual(len(self.calls()), 2)

    def test_no_table_means_no_batching(self):
        self.conf.batch = ""
        self.add("단계 진행")
        report_sender.run(self.conf)
        self.assertTrue(self.calls())


if __name__ == "__main__":
    unittest.main()
