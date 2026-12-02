"""같은 결정 번호 카드 두 번(12-02 D-UNDRLRMQBBB): 둘째는 새 카드 없이 첫 카드 자리에 본문·첨부 보강."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import test_sender  # noqa: E402
import report_sender  # noqa: E402


class RedecideTest(unittest.TestCase):
    setUp, report, calls, state = (test_sender.SenderTest.setUp, test_sender.SenderTest.report,
                                   test_sender.SenderTest.calls, test_sender.SenderTest.state)

    def decide(self, text, did="D-0101", files=()):
        return self.report(text=text, kind="decide", no_doc=not files, files=files,
                           options="1=확인 => 다음 단계,2=다시 => 보완", recommend="1", decision_id=did)

    def test_second_card_same_id_goes_to_first_card(self):
        self.conf.preview = self.p("no-preview.sh")
        self.decide("이해 확인\n1번째 이해 확인 요청\n배경: 자동 카드 배경 문장입니다\n용어: 없음")
        report_sender.run(self.conf)
        first = [c for c in self.calls() if "decide" in c]
        with open(self.p("doc.png"), "w") as f:
            f.write("x")
        self.decide("이해 확인\n배경: 작업자 카드 배경 문장입니다\n용어: 없음", files=[self.p("doc.png")])
        report_sender.run(self.conf)
        cards = [c for c in self.calls() if "--kind" in c and c[c.index("--kind") + 1] == "decide"]
        self.assertEqual(len(cards), 1, "새 결정 카드는 1장만")
        extra = [c for c in self.calls() if "보강 · 결정 D-0101" in c[-1]]
        self.assertEqual(len(extra), 1)

    def test_other_id_still_new_card(self):
        self.decide("가 정하기\n배경: 첫 결정 배경 문장입니다\n용어: 없음", did="D-0101")
        self.decide("나 정하기\n배경: 둘째 결정 배경 문장입니다\n용어: 없음", did="D-0102")
        report_sender.run(self.conf)
        cards = [c for c in self.calls() if "--kind" in c and c[c.index("--kind") + 1] == "decide"]
        self.assertEqual(len(cards), 2)


if __name__ == "__main__":
    unittest.main()
