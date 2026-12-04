"""팀원 질문 카드(D-ASK) 답 수신 시험(사용자 12-04). 임시 작업 폴더만 씀, Slack 연결 없음.
실행: python3 -I tests/slack_socket/test_team_card.py"""
import json
import os
import sys
import tempfile
import unittest

HUB = tempfile.mkdtemp(prefix="cc-teamcard-")
os.environ["LRM_HUB_DIR"] = HUB
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "hubs", "scripts"))
import slack_socket as ss  # noqa: E402

OWNER, MATE, OTHER = "UOWNER01", "UMATE001", "UOTHER01"


def click(user, ts, did="D-ASK0001"):
    return {"type": "block_actions", "user": {"id": user}, "channel": {"id": "DMATE001"}, "message": {"ts": ts},
            "actions": [{"block_id": f"lrm_decide:{did}", "action_id": "pick", "value": f"{did}|1", "text": {"text": "오늘"}}]}


class TeamCard(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(HUB, "slack-sent.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": "1.1", "to_user": MATE, "decision_id": "D-ASK0001"}) + "\n")
            f.write(json.dumps({"ts": "2.2", "to_user": MATE, "decision_id": "D-RDY89"}) + "\n")
        self.d = ss.Decide.__new__(ss.Decide)
        self.d.me = OWNER
        self.got = []
        self.d.on_click = lambda p: self.got.append(self.d.by_line(p, "오늘"))

    def test_mate_answer_accepted_with_name(self):
        self.d.handle(click(MATE, "1.1"))
        self.assertEqual(self.got, [f"오늘 (답한 사람 <@{MATE}>)"])

    def test_owner_answer_unchanged(self):
        self.d.handle(click(OWNER, "9.9", "D-0001"))
        self.assertEqual(self.got, ["오늘"])

    def test_other_person_dropped(self):
        self.d.handle(click(OTHER, "1.1"))
        self.assertEqual(self.got, [])

    def test_non_ask_card_dropped(self):
        # 승인 카드 번호로 보낸 기록이 있어도 D-ASK 가 아니면 팀원 답을 받지 않음
        self.d.handle(click(MATE, "2.2", "D-RDY89"))
        self.assertEqual(self.got, [])

    def test_unknown_ts_dropped(self):
        self.d.handle(click(MATE, "3.3"))
        self.assertEqual(self.got, [])

    def test_modal_submit_checked_by_meta_ts(self):
        p = {"type": "view_submission", "user": {"id": MATE},
             "view": {"callback_id": ss.MODAL_ID, "private_metadata": json.dumps({"did": "D-ASK0001", "channel": "D", "ts": "1.1"})}}
        self.assertTrue(self.d.team_card(p, MATE))
        self.assertFalse(self.d.team_card(p, OTHER))


if __name__ == "__main__":
    unittest.main()
