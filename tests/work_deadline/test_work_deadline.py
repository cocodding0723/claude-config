import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts"))
import item_progress as ip  # noqa: E402
import orca_item  # noqa: E402
import work_deadline as wd  # noqa: E402

NOW = 1_800_000_000.0


class Deadline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["LRM_HUB_DIR"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_are_owner_values(self):
        self.assertEqual([wd.set_deadline(k, k, now=NOW)["min"] for k in ("fix", "build", "coord")], [15, 60, 60])
        self.assertEqual(wd.set_deadline("x", "build", 5, now=NOW)["min"], 5)

    def test_overdue_alerts_once_and_never_closes(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)
        wd.set_deadline("feat-b", "coord", 90, now=NOW)
        sent = []
        alert = lambda *a: sent.append(a)  # noqa: E731
        rows = ip.overdue_rows(NOW + 20 * 60, {"feat-a": "- 지금 단계: 3 구현"}, alert)
        self.assertEqual([(r.name, r.section, r.tags) for r in rows], [("feat-a", "red", ["시한 넘김"])])
        self.assertIn("+10분", rows[0].what)
        ip.overdue_rows(NOW + 22 * 60, {}, alert)
        self.assertEqual(len(sent), 1, "같은 시한은 한 번만 알림")
        self.assertEqual(len(wd.rows()), 2, "넘겨도 지우지 않음")

    def test_decision_expiry_ignores_work_rows(self):
        wd.set_deadline("feat-a", "fix", now=NOW - 3600)
        with orca_item._locked(orca_item.DEADLINES) as dl:
            dl["42"] = {"did": "D-1", "default": 1, "label": "가", "due": NOW - 1}
        self.assertEqual([k for k, _ in orca_item.due(NOW)], ["42"])

    def test_cli_rejects_negative_minutes(self):
        self.assertEqual(wd.main(["set", "--name", "a", "--kind", "fix", "--min", "-1"]), 2)


if __name__ == "__main__":
    unittest.main()
