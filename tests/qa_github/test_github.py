#!/usr/bin/env python3
"""GitHub 트래커 시험: gh 인자·키 형식·보드 등록 실패 허용·트래커 선택. 실제 gh 는 부르지 않음."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_core  # noqa: E402
import qa_github  # noqa: E402
import qa_jira  # noqa: E402

CONF = {"repo": "org/game", "project": 6, "key_prefix": "AA", "labels": ["QA"], "priority_labels": {"High": "P1"}}


class Gh:
    def __init__(self, fail_on=""):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, args, stdin=""):
        self.calls.append((args, stdin))
        if self.fail_on and self.fail_on in args:
            raise qa_core.TrackerError("gh 종료 1")
        if args[1:3] == ["issue", "create"]:
            return "https://github.com/org/game/issues/42\n"
        if args[1:3] == ["issue", "view"]:
            return '{"title": "t", "body": "b"}'
        return ""


class GitHubTest(unittest.TestCase):
    def test_create_returns_prefixed_key_and_adds_to_board(self):
        gh = Gh()
        key = qa_github.GitHub(CONF, run=gh).create("제목", "본문", "High")
        self.assertEqual(key, "AA-42")
        self.assertTrue(qa_core.KEY_RE.match(key))
        args, stdin = gh.calls[0]
        self.assertEqual(stdin, "본문")
        self.assertIn("P1", args)
        self.assertIn("QA", args)
        self.assertEqual(gh.calls[1][0][:4], ["gh", "project", "item-add", "6"])

    def test_board_failure_keeps_issue(self):
        self.assertEqual(qa_github.GitHub(CONF, run=Gh(fail_on="item-add")).create("t", "b", "Low"), "AA-42")

    def test_comment_read_link_use_issue_number(self):
        gh = Gh()
        t = qa_github.GitHub(CONF, run=gh)
        t.comment("AA-42", "고침")
        self.assertEqual(gh.calls[0][0][:4], ["gh", "issue", "comment", "42"])
        self.assertEqual(t.read("AA-42"), "t\n\nb")
        self.assertEqual(t.link("AA-42"), "https://github.com/org/game/issues/42")

    def test_foreign_key_and_attach_rejected(self):
        t = qa_github.GitHub(CONF, run=Gh())
        self.assertFalse(t.files)
        with self.assertRaises(qa_core.TrackerError):
            t.comment("LRM-1", "x")
        with self.assertRaises(qa_core.TrackerError):
            t.attach("AA-1", "a.png", b"")

    def test_gh_failure_is_tracker_error(self):
        with self.assertRaises(qa_core.TrackerError):
            qa_github.GitHub(CONF, run=Gh(fail_on="create")).create("t", "b", "Low")

    def test_make_tracker_picks_by_conf(self):
        self.assertIsInstance(qa_core.make_tracker({"tracker": "github", "github": CONF}, {}), qa_github.GitHub)
        self.assertIsInstance(qa_core.make_tracker({"jira": {"base": "b"}}, {}), qa_jira.Jira)
        self.assertFalse(qa_github.GitHub({}).ready)


if __name__ == "__main__":
    unittest.main()
