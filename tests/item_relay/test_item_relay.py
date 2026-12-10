import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import item_relay as ir  # noqa: E402

DESC = "참고\n- 허브: feat-shop\n- 주제: card:lrm-7yak\n- 작업 공간: coord-feat-shop-hub"


class Fake:
    """orca bot item list/show 대역. events 는 항목별 목록"""

    def __init__(self):
        self.version = 1
        self.events = [{"id": "e10", "kind": "commented", "actor": {"kind": "bot"}, "data": {"text": "질문 올림"}}]

    def list(self, *args):
        return {"items": [{"number": 7, "status": "needs_you", "version": self.version, "title": "매점: 결정",
                           "description": DESC},
                          {"number": 8, "status": "in_progress", "version": 1, "title": "다른 일", "description": "x"}]}

    def show(self, *args):
        return {"events": list(self.events)}

    def answer(self, eid, text, answers=""):
        self.events.append({"id": eid, "kind": "commented", "actor": {"kind": "owner"},
                            "data": {"text": text, "answers": answers}})
        self.version += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["LRM_HUB_DIR"] = self.tmp.name
        self.fake, self.sent = Fake(), []

    def tearDown(self):
        self.tmp.cleanup()

    def run_relay(self, ok=True):
        deliver = lambda hub, line: self.sent.append((hub, line)) or (("sent" if ok else "failed"), 1, [] if ok else ["x"], 1)  # noqa: E731
        return ir.run("봇", lister=self.fake.list, shower=self.fake.show, deliver=deliver)


class Relay(Base):
    def test_first_run_is_baseline_then_sends_only_new_owner_answer(self):
        self.fake.answer("e11", "옛 답")
        self.assertTrue(self.run_relay()["baseline"])
        self.assertEqual(self.sent, [])
        self.fake.answer("e12", "2번으로")
        res = self.run_relay()
        self.assertEqual([s[0] for s in self.sent], ["feat-shop"])
        self.assertIn("#7", self.sent[0][1])
        self.assertIn("2번으로", self.sent[0][1])
        self.assertEqual(len(res["sent"]), 1)
        self.run_relay()
        self.assertEqual(len(self.sent), 1, "같은 답을 다시 보내지 않음")

    def test_failure_retries_then_gives_up_to_bot(self):
        self.run_relay()
        self.fake.answer("e12", "1번")
        for _ in range(ir.FAIL_LIMIT):
            self.fake.version += 1  # 항목이 바뀐 것으로 보이게 해 다시 읽음
            res = self.run_relay(ok=False)
        self.assertFalse(res["failed"][-1]["retry"])
        with ir.state() as st:
            self.assertEqual(st["failed"][0]["item"], "7")

    def test_choice_answer_carries_question(self):
        self.run_relay()
        self.fake.events.append({"id": "e11", "kind": "asked", "actor": {"kind": "bot"}, "data": {"question": "칸 수?\n설명"}})
        self.fake.answer("e12", "3칸", answers="e11")
        self.run_relay()
        self.assertEqual(self.sent[0][1], "사용자 답(봇 항목 #7): 3칸 (질문: 칸 수?)")

    def test_free_comment_has_only_head_and_original(self):
        self.run_relay()
        self.fake.answer("e12", "이 기능 닫아\n다시 생각")
        self.run_relay()
        self.assertEqual(self.sent[0][1], "오너 댓글(대기 중인 질문의 답이 아님)(봇 항목 #7): 이 기능 닫아 다시 생각")

    def test_bot_comments_are_not_relayed(self):
        self.run_relay()
        self.fake.events.append({"id": "e13", "kind": "commented", "actor": {"kind": "bot"}, "data": {"text": "진행"}})
        self.fake.version += 1
        self.run_relay()
        self.assertEqual(self.sent, [])



class Paging(Base):
    """12-10 #453: show 는 쪽 단위. 첫 쪽만 읽으면 뒤 쪽 오너 답이 빠짐. 처음 보는 항목은 기준만 잡음"""

    def paged(self, *args):
        evs = self.fake.events
        if "--after" in args:
            cut = ir.ev_num(args[args.index("--after") + 1])
            return {"events": [e for e in evs if ir.ev_num(e["id"]) > cut]}
        return {"events": evs[:1], "nextCursor": evs[0]["id"]} if len(evs) > 1 else {"events": evs}

    def test_reads_every_page(self):
        deliver = lambda hub, line: self.sent.append(line) or ("sent", 1, [], 1)  # noqa: E731
        ir.run("봇", lister=self.fake.list, shower=self.paged, deliver=deliver)
        self.fake.answer("e12", "뒤 쪽 답")
        ir.run("봇", lister=self.fake.list, shower=self.paged, deliver=deliver)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("뒤 쪽 답", self.sent[0])

    def test_new_item_is_baseline_only(self):
        self.run_relay()
        late = Fake()
        late.answer("e20", "옛 답")
        rows = self.fake.list()["items"] + [{"number": 9, "status": "in_progress", "version": 5, "title": "요청",
                                             "description": DESC}]
        lister = lambda *a: {"items": rows}  # noqa: E731
        deliver = lambda hub, line: self.sent.append(line) or ("sent", 1, [], 1)  # noqa: E731
        ir.run("봇", lister=lister, shower=lambda *a: late.show() if a[1] == "9" else self.fake.show(), deliver=deliver)
        self.assertEqual(self.sent, [], "처음 보는 항목의 옛 답은 보내지 않음")

    def test_relayed_answer_is_remembered(self):
        self.run_relay()
        self.fake.answer("e12", "2번으로")
        self.run_relay()
        self.assertTrue(ir.relayed("7", "2번으로"))
        self.assertFalse(ir.relayed("7", "다른 답"))


if __name__ == "__main__":
    unittest.main()
