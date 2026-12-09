"""결정 등급 시험: 상한 표·auto 기록·묶음 보고·훅이 auto 답을 승인으로 치지 않음. Slack 은 부르지 않음."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks", "lib"))
import answer_store  # noqa: E402
import decide_tier as dt  # noqa: E402

TABLE = dt.load_table(os.path.join(ROOT, "hubs", dt.TABLE_NAME))


def card(did="D-COLOR1", rev="쉬움", rec=1):
    c = {"decision_id": did, "options": {"1": "파랑", "2": "빨강"}, "recommended": rec}
    if rev:
        c["reversible"] = rev
    return c


class TableTest(unittest.TestCase):
    def test_reversible_sets_cap(self):
        self.assertEqual(dt.allowed("D-COLOR1", "쉬움", TABLE)[0], "auto")
        self.assertEqual(dt.allowed("D-COLOR1", "보통", TABLE)[0], "proceed")
        self.assertEqual(dt.allowed("D-COLOR1", "", TABLE)[0], "block")

    def test_approval_ids_always_block(self):
        for did in ("D-RDY733", "D-PR12", "D-MRG1201AB", "D-JSTLRM612", "D-SHEETROW3", "D-VENDDEVMERGE1", "D-PLANLRM1", "D-REVWLRM1"):
            self.assertEqual(dt.allowed(did, "쉬움", TABLE)[0], "block", did)
            self.assertTrue(dt.check("auto", did, "쉬움", TABLE))

    def test_check_rejects_looser_than_cap_only(self):
        self.assertEqual(dt.check("auto", "D-COLOR1", "쉬움", TABLE), "")
        self.assertTrue(dt.check("auto", "D-COLOR1", "보통", TABLE))
        self.assertEqual(dt.check("block", "D-RDY1", "", TABLE), "")
        self.assertTrue(dt.check("fast", "D-COLOR1", "쉬움", TABLE))

    def test_missing_table_allows_block_only(self):
        self.assertEqual(dt.allowed("D-COLOR1", "쉬움", ({}, []))[0], "block")


class AutoTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        with open(os.path.join(self.dir, dt.TABLE_NAME), "w", encoding="utf-8") as f, open(os.path.join(ROOT, "hubs", dt.TABLE_NAME), encoding="utf-8") as src:
            f.write(src.read())

    def test_gate_auto_records_answer_with_auto_source(self):
        out = dt.gate("auto", card(), "버튼 색", "ui", self.dir)
        self.assertEqual(out, "auto D-COLOR1 1")
        store = answer_store.AnswerStore(self.dir)
        (c,) = store.cards("D-COLOR1")
        self.assertEqual(c["by"], answer_store.AUTO)
        self.assertTrue(c["ts"].startswith(dt.AUTO_TS))
        by, rec = store.find_answer("D-COLOR1", c["ts"])
        self.assertEqual((rec["pick"], rec["source"]), (1, "auto"))
        self.assertFalse(answer_store.is_human(rec))

    def test_gate_rejects_over_cap_without_writing(self):
        with self.assertRaises(dt.TierError):
            dt.gate("auto", card("D-RDY9"), "ready", "ui", self.dir)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "slack-inbox.jsonl")))

    def test_block_passes_through(self):
        self.assertEqual(dt.gate("block", card("D-RDY9", rev=""), "ready", "ui", self.dir), "block")

    def test_pr_guard_ignores_auto_answer(self):
        import pr_guard
        store = answer_store.AnswerStore(self.dir)
        dt.record_auto(card("D-RDY5"), "강제로 남긴 기록", "ui", self.dir)  # 표를 우회해 직접 기록해도
        with mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.dir}):
            self.assertFalse(pr_guard.decided("D-RDY5"))
            store.record(answer_store.Answer("D-RDY5", "1.2", "C", "t", "1", answer_store.SLACK, {"action": "pick", "pick": 1}))
            self.assertFalse(pr_guard.decided("D-RDY5"))  # 승인 원천은 항목 답뿐(12-09)
            store.approve("card:D-RDY5", "orca-item")
            self.assertTrue(pr_guard.decided("D-RDY5"))

    def test_digest_once_per_slot_with_revert_rows(self):
        dt.gate("auto", card(), "버튼 색", "ui", self.dir)
        dt.gate("auto", card("D-FONT1", rec=2), "글꼴", "ui", self.dir)
        sent = []
        noon = datetime.datetime(2026, 12, 1, 11, 0)
        with mock.patch.object(dt, "send_digest", lambda text, rows, slot: sent.append((text, dt.revert_rows(rows), slot)) or True):
            self.assertEqual(dt.digest(self.dir, if_due=True, now=datetime.datetime(2026, 12, 1, 9, 0)), 0)
            self.assertEqual(sent, [])
            self.assertEqual(dt.digest(self.dir, if_due=True, now=noon), 0)
            self.assertEqual(dt.digest(self.dir, if_due=True, now=noon), 0)
        (text, rows, slot), = sent
        self.assertIn("자동 진행한 결정 2건", text)
        self.assertEqual(slot, "20261201-10")
        self.assertEqual([r["options"] for r in rows], [{"2": "빨강"}, {"1": "파랑"}])

    def test_digest_reports_only_new_rows(self):
        dt.gate("auto", card(), "버튼 색", "ui", self.dir)
        sent = []
        with mock.patch.object(dt, "send_digest", lambda text, rows, slot: sent.append(rows) or True):
            dt.digest(self.dir)
            dt.digest(self.dir)
        self.assertEqual(len(sent), 1)


class SettleTest(AutoTest.__base__):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.store = answer_store.AnswerStore(self.dir)
        self.told = []

    def sent(self, did, at, ts, rev="쉬움"):
        rec = {"at": at, "channel": "C1", "ts": ts, "thread_ts": "", "kind": "text", "title": did, "tag": "ui", "form_kind": "decide", **card(did, rev)}
        dt.append(self.store.sent, rec)

    def settle(self, now):
        return dt.settle(self.dir, now=now, deliver=lambda store, c: self.told.append(c["decision_id"]))

    def test_proceed_confirms_after_window_only(self):
        with mock.patch.object(dt.time, "time", return_value=1000):
            dt.gate("proceed", card("D-P1", "보통"), "t", "ui", self.dir)
        self.sent("D-P1", 1001, "1001.1")
        self.assertEqual(self.settle(1001 + 29 * 60), [])
        self.assertEqual(self.settle(1001 + 31 * 60), [("proceed", "D-P1")])
        by, rec = self.store.find_answer("D-P1", "1001.1")
        self.assertEqual((by, rec["pick"]), ("auto", 1))
        self.assertEqual(self.told, [])

    def test_human_answer_inside_window_wins(self):
        with mock.patch.object(dt.time, "time", return_value=1000):
            dt.gate("proceed", card("D-P2", "보통"), "t", "ui", self.dir)
        self.sent("D-P2", 1001, "1001.2")
        self.store.record(answer_store.Answer("D-P2", "1001.2", "C1", "t", "2", answer_store.SLACK, {"action": "pick", "pick": 2}))
        self.assertEqual(self.settle(1001 + 31 * 60), [])

    def test_hold_stops_proceed_and_expiry(self):
        """멈춤 버튼을 누른 proceed 카드는 30분·24시간이 지나도 확정하지 않음(사람 답을 기다림)"""
        with mock.patch.object(dt.time, "time", return_value=1000):
            dt.gate("proceed", card("D-H1", "보통"), "t", "ui", self.dir)
        self.sent("D-H1", 1001, "1001.3")
        dt.hold(self.dir, "D-H1", "1001.3")
        self.assertTrue(dt.held("D-H1", self.dir))
        self.assertFalse(dt.held("D-H2", self.dir))
        self.assertEqual(self.settle(1001 + 31 * 60), [])
        self.assertEqual(self.settle(1001 + 25 * 3600), [])

    def test_proceed_rejected_for_easy_cap_block(self):
        with self.assertRaises(dt.TierError):
            dt.gate("proceed", card("D-P3", "어려움"), "t", "ui", self.dir)

    def test_expire_non_block_cards_after_24h_and_report(self):
        h = 3600
        self.sent("D-E1", 0, "1.1")                # 쉬움 → 만료
        self.sent("D-E2", 0, "1.2", rev="")        # 되돌리기 미지정 → block, 그대로
        self.sent("D-RDY3", 0, "1.3")              # 승인 번호 → block, 그대로
        self.sent("D-E4", -60 * h, "1.4")          # 48시간 넘은 옛 카드는 건드리지 않음
        self.assertEqual(self.settle(23 * h), [])
        self.assertEqual(self.settle(25 * h), [("expired", "D-E1")])
        self.assertEqual(self.told, ["D-E1"])
        self.assertEqual(self.settle(26 * h), [])
        rows = dt.pending_rows(self.dir, 0)
        self.assertEqual([r["decision_id"] for r in rows], ["D-E1"])
        self.assertIn("무응답", dt.digest_text(rows))


if __name__ == "__main__":
    unittest.main()
