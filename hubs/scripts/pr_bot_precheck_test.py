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


def run(rid, name, conclusion="success", count=1, when="2026-12-01T01:00:00Z"):
    return {"id": rid, "name": name, "conclusion": conclusion, "completed_at": when,
            "output": {"annotations_count": count}}


def ann(path, line, msg="콘텐츠 ID 는 생성된 enum·키로 비교", level="warning"):
    return {"path": path, "start_line": line, "message": msg, "annotation_level": level}


class Warnings(unittest.TestCase):
    ANN = {1: [ann("A.cs", 241), ann("A.cs", 245), ann(".github", 2, "Node.js 20 is deprecated. x"),
               ann("B.cs", 1, "note", "notice")],
           2: [ann("old.cs", 1)], 3: [ann("C.cs", 9, "build broke", "failure")]}

    def keys(self, runs):
        return m.warnings(runs, lambda rid: self.ANN.get(rid, []))

    def test_success_run_warnings_collected_noise_removed(self):
        keys = self.keys([run(1, "Principle Guard")])
        self.assertEqual([k.split("|")[1:3] for k in keys], [["A.cs", "241"], ["A.cs", "245"]])

    def test_latest_run_only_and_cancelled_ignored(self):
        runs = [run(2, "PG", when="2026-12-01T00:00:00Z"), run(1, "PG"),
                run(3, "build", "cancelled", when="2026-12-01T09:00:00Z"), run(3, "build", "failure")]
        keys = self.keys(runs)
        self.assertNotIn("old.cs", " ".join(keys))
        self.assertIn("build|C.cs|9", " ".join(keys))

    def test_zero_count_not_fetched(self):
        self.assertEqual(m.warnings([run(1, "PG", count=0)], lambda rid: self.fail("fetched")), [])

    def test_news_only_new_warnings(self):
        base = {"head": "h", "conflict": False, "failed": [], "talk": 0}
        cur = dict(base, warns=self.keys([run(1, "Principle Guard")]))
        self.assertEqual(m.news(dict(base, warns=[]), cur), ["검사 경고: Principle Guard 2건 (A.cs:241 A.cs:245)"])
        self.assertEqual(m.news(cur, cur), [])
        self.assertEqual(m.news(base, dict(base, warns=[])), [])
        self.assertEqual(m.news(base, cur), [])  # 도입 전 상태는 기준선


if __name__ == "__main__":
    unittest.main()
