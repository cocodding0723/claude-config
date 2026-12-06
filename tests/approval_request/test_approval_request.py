"""거부 → 봇 항목 승인 질문 → 답 기록 → 재시도 통과 시험. orca 는 부르지 않고 항목 JSON 을 넘김. 임시 작업 폴더만 씀."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
SCRIPTS = os.path.realpath(os.path.join(ROOT, "hubs", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks", "lib"))
sys.path.insert(0, SCRIPTS)
import approval_request as areq  # noqa: E402

OWNER, BOT = {"kind": "owner"}, {"kind": "bot"}
CTX = {"ws": "coord-feat-mail", "work": "feat/mail", "pr": "o/r#12 「우편함」 (draft)", "why": "검토 받으려 함",
       "yes": "검토 대기로 바뀜", "no": "초안으로 남음"}


def item(*answers, by=OWNER):
    return {"events": [{"kind": "commented", "actor": by, "data": {"text": a}} for a in answers]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        tiers = os.path.join(self.tmp, "tiers")  # ready 를 owner 로 둔 표: 사람 승인 경로 시험(auto 는 AutoGrantTest)
        os.makedirs(tiers)
        with open(os.path.join(tiers, "approval_tiers.tsv"), "w", encoding="utf-8") as f:
            f.write("^D-\t-\towner\t시험\n")
        self.env = mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.tmp, "LRM_REPORT_OUTBOX": os.path.join(self.tmp, "hub-reports.jsonl"),
                                                "LRM_APPROVAL_TIERS_DIR": tiers, "LRM_APPROVAL_NOW": "12:05"})
        self.env.start()
        import answer_store
        self.store = answer_store.AnswerStore(self.tmp)

    def tearDown(self):
        self.env.stop()

    def outbox(self):
        with open(os.path.join(self.tmp, "hub-reports.jsonl"), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]


class RequestTest(Base):
    def test_writes_once(self):
        note = areq.request("D-RDY12", "o/r#12 PR 열기(ready) 승인", "사유", self.tmp, SCRIPTS, CTX)
        self.assertIn("Orca 항목에 올렸다", note)
        self.assertIn("기다려라", note)
        recs = self.outbox()
        self.assertEqual(len(recs), 1)
        self.assertEqual((recs[0]["kind"], recs[0]["decision_id"], recs[0]["topic"]), ("decide", "D-RDY12", "approval:D-RDY12"))
        import hub_report
        self.assertTrue(hub_report.valid_record(recs[0]))
        self.assertIn("이미", areq.request("D-RDY12", "다시", "사유", self.tmp, SCRIPTS, CTX))
        self.assertEqual(len(self.outbox()), 1)

    def test_drain_makes_needs_you_question(self):
        areq.request("D-RDY12", "o/r#12 PR 열기(ready) 승인", "사유", self.tmp, SCRIPTS, CTX)
        import orca_item
        calls = []

        def fake_run(args):
            calls.append(args)
            return {"item": {"uid": "it-1"}}
        with mock.patch.object(orca_item, "run", side_effect=fake_run), \
             mock.patch.object(orca_item, "feature_bot", return_value=""):
            self.assertEqual(orca_item.drain(), (1, ""))
        asks = [c for c in calls if "--ask" in c]
        self.assertTrue(asks and "needs-you" in asks[0])
        self.assertIn("승인", " ".join(asks[0]))
        with open(os.path.join(self.tmp, "orca-items.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["approval:D-RDY12"], "it-1")


class CardTest(Base):
    def test_card_has_context_and_did_last(self):
        areq.request("D-RDY12", "PR #12 검토 시작 승인", "사유", self.tmp, SCRIPTS, CTX)
        rec = self.outbox()[0]
        for word in ("coord-feat-mail", "feat/mail", "우편함", "draft", "검토 받으려 함"):
            self.assertIn(word, rec["text"])
        self.assertTrue(rec["text"].splitlines()[-1].startswith("참고:"))
        self.assertNotIn("D-RDY12", "\n".join(rec["text"].splitlines()[:-1]))
        self.assertIn("검토 대기로 바뀜", rec["options"])
        self.assertIn("초안으로 남음", rec["options"])

    def test_missing_field_makes_no_card(self):
        self.assertEqual(areq.request("D-RDY13", "t", "사유", self.tmp, SCRIPTS, dict(CTX, ws="")), "")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "hub-reports.jsonl")))


class ApprovedTest(Base):
    def prep(self):
        areq.request("D-RDY12", "t", "사유", self.tmp, SCRIPTS, CTX)
        with open(os.path.join(self.tmp, "orca-items.json"), "w", encoding="utf-8") as f:
            json.dump({"approval:D-RDY12": "it-1"}, f)

    def test_answer_recorded_then_passes(self):
        self.prep()
        self.assertTrue(areq.approved("D-RDY12", self.store, self.tmp, show=lambda i: item("승인")))
        self.assertIn("card:D-RDY12", self.store.approvals())
        self.assertTrue(areq.approved("D-RDY12", self.store, self.tmp, show=lambda i: None))

    def test_no_answer_refusal_or_bot(self):
        self.prep()
        for it in (item(), item("거절"), item("승인", by=BOT), item("승인", "거절")):
            self.assertFalse(areq.approved("D-RDY12", self.store, self.tmp, show=lambda i, it=it: it))

    def test_unrequested_did_ignored(self):
        self.assertFalse(areq.approved("D-RDY99", self.store, self.tmp, show=lambda i: item("승인")))


class GuardTest(Base):
    def test_ready_deny_mentions_request_then_passes(self):
        import pr_guard
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="화면 변경"), \
             mock.patch.object(pr_guard, "store_module_dir", return_value=SCRIPTS):
            res = pr_guard.check_cmd("gh pr ready 12 -R o/r", "/tmp")
            self.assertEqual(res[0], "deny")
            self.assertIn("Orca 항목에 올렸다", res[1])
            with open(os.path.join(self.tmp, "orca-items.json"), "w", encoding="utf-8") as f:
                json.dump({"approval:D-RDY12": "it-1"}, f)
            with mock.patch.object(areq, "_show", return_value=item("승인")):
                self.assertIsNone(pr_guard.check_cmd("gh pr ready 12 -R o/r", "/tmp"))

    def test_merge_deny_requests(self):
        import pr_guard
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard, "store_module_dir", return_value=SCRIPTS), \
             mock.patch.dict(os.environ, {"ORCA_BOT_ITEM": ""}):
            res = pr_guard.check_cmd("gh pr merge 7 -R o/r", "/tmp")
            self.assertEqual(res[0], "deny")
            self.assertIn("D-MRG7", res[1])

    def test_merged_pr_no_card(self):
        import pr_guard
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="화면 변경"), \
             mock.patch.object(pr_guard, "pr_state", return_value=("옛 PR", "merged")), \
             mock.patch.object(pr_guard, "store_module_dir", return_value=SCRIPTS):
            res = pr_guard.check_cmd("gh pr ready 1 -R o/r", "/tmp")
            self.assertEqual(res[0], "deny")
            self.assertIn("이미 병합", res[1])
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "hub-reports.jsonl")))


if __name__ == "__main__":
    unittest.main()


class AutoGrantTest(Base):
    """승인 등급 auto(12-06): 저장소 표에서 ready 는 사후 보고로 통과, 병합은 사람 승인"""

    def setUp(self):
        super().setUp()
        os.environ.pop("LRM_APPROVAL_TIERS_DIR")  # 저장소 기본 표

    def test_ready_auto_logged(self):
        self.assertTrue(areq.auto_grant("D-RDY12", "o/r#12 ready 전환", SCRIPTS))
        with open(os.path.join(self.tmp, "approval-auto.jsonl"), encoding="utf-8") as f:
            self.assertIn("D-RDY12", f.read())

    def test_merge_stays_owner(self):
        self.assertFalse(areq.auto_grant("D-MRG3", "dev 병합 묶음", SCRIPTS))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "approval-auto.jsonl")))

