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
        self.assertFalse(pr_guard.card_ok(store, "D-RDY5"))
        store.record(answer_store.Answer("D-RDY5", "1.2", "C", "t", "1", answer_store.SLACK, {"action": "pick", "pick": 1}))
        self.assertTrue(pr_guard.card_ok(store, "D-RDY5"))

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


if __name__ == "__main__":
    unittest.main()
