import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import blocker_evidence as be  # noqa: E402


class Decision(unittest.TestCase):
    def test_decision_ref_is_unknown_without_card_table(self):
        r = be.Resolver({"gh": "gh", "repos": [], "ledger": "", "tasks": ""}, {}, 0, False)
        r._facts = type("F", (), {"errors": []})()
        self.assertEqual(r([{"kind": "decision", "id": "D-X"}]), be.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
