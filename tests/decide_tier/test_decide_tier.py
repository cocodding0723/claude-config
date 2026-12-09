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

    def test_gate_auto_records_log_row(self):
        out = dt.gate("auto", card(), "버튼 색", "ui", self.dir)
        self.assertEqual(out, "auto D-COLOR1 1")
        (row,) = dt.read_jsonl(os.path.join(self.dir, dt.LOG_NAME))
        self.assertEqual((row["kind"], row["decision_id"], row["recommended"]), ("auto", "D-COLOR1", 1))
        self.assertTrue(row["ts"].startswith(dt.AUTO_TS))

    def test_gate_rejects_over_cap_without_writing(self):
        with self.assertRaises(dt.TierError):
            dt.gate("auto", card("D-RDY9"), "ready", "ui", self.dir)
        self.assertFalse(os.path.exists(os.path.join(self.dir, dt.LOG_NAME)))

    def test_block_passes_through(self):
        self.assertEqual(dt.gate("block", card("D-RDY9", rev=""), "ready", "ui", self.dir), "block")

    def test_pr_guard_ignores_auto_answer(self):
        import pr_guard
        import approval_ledger
        dt.record_auto(card("D-RDY5"), "강제로 남긴 기록", "ui", self.dir)  # 표를 우회해 직접 기록해도
        with mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.dir}):
            self.assertFalse(pr_guard.decided("D-RDY5"))
            approval_ledger.Ledger(self.dir).approve("card:D-RDY5", "orca-item")  # 승인 원천은 항목 답뿐(12-09)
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


class ProceedTest(AutoTest):
    def test_proceed_rejected_for_easy_cap_block(self):
        with self.assertRaises(dt.TierError):
            dt.gate("proceed", card("D-P3", "어려움"), "t", "ui", self.dir)

    def test_hold_is_recorded(self):
        dt.hold(self.dir, "D-H1", "1001.3")
        self.assertTrue(dt.held("D-H1", self.dir))
        self.assertFalse(dt.held("D-H2", self.dir))


if __name__ == "__main__":
    unittest.main()
