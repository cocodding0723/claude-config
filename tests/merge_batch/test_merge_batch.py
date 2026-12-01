"""병합 묶음 승인 시험. gh·Slack 은 부르지 않음."""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import merge_batch as mb  # noqa: E402

H1, H2 = "1" * 40, "2" * 40


def pr(num, head=H1, **kw):
    d = {"number": num, "title": f"t{num}", "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE",
         "reviewDecision": "", "headRefOid": head, "baseRefName": "main", "statusCheckRollup": []}
    d.update(kw)
    return d


class MergeBatchTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for k, v in (("HUB_DIR", d.name), ("STORE", os.path.join(d.name, "merge-batch"))):
            p = mock.patch.object(mb, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.sent = []
        p = mock.patch.object(mb, "report", lambda kind, text, did="", dry=False: self.sent.append((kind, text, did)))
        p.start()
        self.addCleanup(p.stop)
        self.prs = {1: pr(1), 2: pr(2, mergeable="CONFLICTING"), 3: pr(3, statusCheckRollup=[{"conclusion": "FAILURE"}])}
        for name, fn in (("my_open_prs", lambda: [("o/r", n) for n in self.prs]), ("pr_state", lambda repo, n: self.prs[n])):
            p = mock.patch.object(mb, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def picked(self, yes):
        bf = mock.Mock()
        bf.first_option_picked.return_value = yes
        return mock.patch.object(mb, "board_flow", return_value=bf)

    def test_ask_bundles_only_mergeable_prs_in_one_card(self):
        self.assertEqual(mb.ask(False), 0)
        (kind, text, did), = self.sent
        self.assertEqual(kind, "decide")
        self.assertTrue(did.startswith("D-MRG"))
        self.assertIn("#1", text)
        self.assertNotIn("#2", text)
        self.assertNotIn("#3", text)

    def test_same_pr_is_not_asked_twice(self):
        mb.ask(False)
        mb.ask(False)
        self.assertEqual(len(self.sent), 1)

    def test_no_merge_without_user_pick(self):
        mb.ask(False)
        with self.picked(False), mock.patch.object(mb, "gh") as gh:
            mb.run(False)
        gh.assert_not_called()

    def test_merge_after_pick_with_head_pinned(self):
        mb.ask(False)
        with self.picked(True), mock.patch.object(mb, "gh") as gh:
            self.assertEqual(mb.run(False), 0)
        args = gh.call_args[0]
        self.assertEqual(args[:2], ("pr", "merge"))
        self.assertIn("--match-head-commit", args)
        self.assertIn(H1, args)
        self.assertIn("병합", self.sent[-1][1])

    def test_changed_head_is_skipped(self):
        mb.ask(False)
        self.prs[1] = pr(1, head=H2)
        with self.picked(True), mock.patch.object(mb, "gh") as gh:
            mb.run(False)
        gh.assert_not_called()
        self.assertIn("머리 커밋 바뀜", self.sent[-1][1])

    def test_done_batch_is_not_rerun(self):
        mb.ask(False)
        with self.picked(True), mock.patch.object(mb, "gh") as gh:
            mb.run(False)
            mb.run(False)
        self.assertEqual(gh.call_count, 1)

    def test_due_slot_once_per_time_slot(self):
        import datetime
        with mock.patch.dict(os.environ, {"MERGE_BATCH_HOURS": "10,17"}):
            self.assertEqual(mb.due_slot(datetime.datetime(2026, 12, 1, 9)), "")
            slot = mb.due_slot(datetime.datetime(2026, 12, 1, 11))
            self.assertEqual(slot, "20261201-10")
            mb.mark_slot(slot)
            self.assertEqual(mb.due_slot(datetime.datetime(2026, 12, 1, 12)), "")
            self.assertEqual(mb.due_slot(datetime.datetime(2026, 12, 1, 17)), "20261201-17")


if __name__ == "__main__":
    unittest.main()
