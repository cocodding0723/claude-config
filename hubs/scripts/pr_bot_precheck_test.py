#!/usr/bin/env python3
"""pr_bot_precheck 신호 계산 시험"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import pr_bot_precheck as m  # noqa: E402


def pr(checks=(), reviews=(), comments=(), draft=False):
    return {"headRefOid": "abc" * 5, "isDraft": draft, "mergeable": "MERGEABLE", "statusCheckRollup": list(checks),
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

    def test_draft_gate_not_failure(self):
        checks = [{"name": "AI Review Gate (3/3)", "conclusion": "FAILURE"}, {"name": "build", "conclusion": "FAILURE"}]
        self.assertEqual(m.signals(pr(checks[:1], draft=True))["failed"], [])
        self.assertEqual(m.signals(pr(checks, draft=True))["failed"], ["build"])
        self.assertEqual(m.signals(pr(checks[:1]))["failed"], ["AI Review Gate (3/3)"])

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


class Dev(unittest.TestCase):
    def test_dev_signals_latest_failure_and_warns(self):
        runs = [run(1, "PG"), run(2, "build", "failure", 0, "2026-12-01T00:00:00Z"),
                run(4, "build", "success", 0), run(5, "lint", "failure", 0), run(6, "x", "cancelled", 0)]
        cur = m.dev_signals("d" * 40, runs, lambda rid: Warnings.ANN.get(rid, []))
        self.assertEqual(cur["failed"], ["lint"])
        self.assertEqual(len(cur["warns"]), 2)
        self.assertEqual(cur["head"], "d" * 12)


class Main(unittest.TestCase):
    """gh 를 가짜로 바꿔 전체 흐름 확인"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.state, self.out = os.path.join(self.dir, "s.json"), os.path.join(self.dir, "t.json")
        self.prs = [dict(pr(), number=7, title="t", url="u", headRefName="feat/x", author={"login": "other"})]
        self.dev_runs = [run(9, "build", "success", 0)]
        self.orig = m.open_prs, m.gh_json
        m.open_prs = lambda repo: self.prs
        m.gh_json = self.gh

    def tearDown(self):
        m.open_prs, m.gh_json = self.orig

    def gh(self, path):
        if path.endswith("/commits/dev"):
            return {"sha": "d" * 40}
        if "/commits/" in path:
            return {"check_runs": self.dev_runs if "/commits/ddd" in path else []}
        return []

    def run_main(self):
        return m.main(["--repo", "o/r", "--state", self.state, "--out", self.out])

    def test_baseline_then_news(self):
        self.prs[0]["statusCheckRollup"] = [{"name": "build", "conclusion": "FAILURE"}]
        self.dev_runs = [run(9, "build", "failure", 0)]
        self.assertEqual(self.run_main(), 1)  # 첫 실행은 기준선
        self.assertEqual(set(json.load(open(self.state))), {"o/r#7", "o/r@dev"})
        self.prs.append(dict(self.prs[0], number=8))
        self.assertEqual(self.run_main(), 1)  # 새 키도 기준선
        self.prs[0]["comments"] = [{"author": {"login": "rev"}}]
        self.dev_runs = [run(9, "build", "failure", 0), run(10, "lint", "failure", 0)]
        self.assertEqual(self.run_main(), 0)
        todo = {t["pr"]: t for t in json.load(open(self.out))}
        self.assertEqual(todo["o/r#7"]["author"], "other")
        self.assertEqual(todo["o/r@dev"], {"pr": "o/r@dev", "branch": "dev", "sha": "d" * 40,
                                           "new": ["CI 실패: build, lint"]})
        self.assertNotIn("o/r#8", todo)


if __name__ == "__main__":
    unittest.main()
