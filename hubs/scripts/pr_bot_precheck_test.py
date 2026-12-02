#!/usr/bin/env python3
"""pr_bot_precheck 신호 계산 시험"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import pr_bot_precheck as m  # noqa: E402


def pr(checks=(), reviews=(), comments=()):
    return {"headRefOid": "abc" * 5, "mergeable": "MERGEABLE", "statusCheckRollup": list(checks),
            "reviews": list(reviews), "comments": list(comments)}


class Signals(unittest.TestCase):
    def test_rerun_success_overrides_cancelled(self):
        checks = [{"name": "Principle Guard", "conclusion": "CANCELLED", "completedAt": "2026-12-01T01:00:00Z"},
                  {"name": "Principle Guard", "conclusion": "SUCCESS", "completedAt": "2026-12-01T01:05:00Z"}]
        self.assertEqual(m.signals(pr(checks))["failed"], [])

    def test_latest_failure_counts(self):
        checks = [{"name": "build", "conclusion": "SUCCESS", "completedAt": "2026-12-01T01:00:00Z"},
                  {"name": "build", "conclusion": "FAILURE", "completedAt": "2026-12-01T02:00:00Z"},
                  {"context": "ci/legacy", "state": "ERROR", "startedAt": "2026-12-01T00:00:00Z"}]
        self.assertEqual(m.signals(pr(checks))["failed"], ["build", "ci/legacy"])

    def test_cancelled_skipped_not_failure(self):
        checks = [{"name": "a", "conclusion": "CANCELLED"}, {"name": "b", "conclusion": "SKIPPED"}]
        self.assertEqual(m.signals(pr(checks))["failed"], [])

    def test_bot_talk_excluded(self):
        talk = [{"author": {"login": "github-actions"}}, {"author": {"login": "foo[bot]"}},
                {"author": {"login": "x", "is_bot": True}}, {"author": {"login": "y", "type": "Bot"}}]
        human = [{"author": {"login": "reviewer"}}]
        self.assertEqual(m.signals(pr(reviews=human, comments=talk))["talk"], 1)
        self.assertEqual(m.news({"head": "abcabcabcabc", "conflict": False, "failed": [], "talk": 1},
                                m.signals(pr(reviews=human, comments=talk))), [])


if __name__ == "__main__":
    unittest.main()
