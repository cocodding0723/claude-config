#!/usr/bin/env python3
"""qa_night_test.py 시험: 모드·시각 창·단계 흐름(발급→큐→착수 dry→draft PR)·아침 보고 문장·정리(닫기만)·실제 큐 무변경. 가짜 Ports 만 씀."""
import contextlib
import datetime
import io
import json
import os
import plistlib
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_night_test as nt  # noqa: E402
import qa_policy  # noqa: E402

POLICY = os.path.join(HERE, "../../hubs/qa-night-test.tsv")
FIX_POLICY = os.path.join(HERE, "../../hubs/qa-fix-policy.tsv")
NIGHT = datetime.datetime(2026, 12, 2, 2, 0).timestamp()
NOON = datetime.datetime(2026, 12, 2, 12, 0).timestamp()


class FakeJira:
    def __init__(self, fail=False):
        self.created, self.closed, self.fail = [], [], fail

    def create(self, title, body, priority, labels):
        if self.fail:
            raise ConnectionError("x")
        self.created.append((title, labels))
        return "LRM-900"

    def close(self, key):
        self.closed.append(key)


class FakePr:
    def __init__(self, fail_close=False):
        self.opened, self.closed, self.fail_close = [], [], fail_close

    def open(self, title, body, day):
        self.opened.append(title)
        return "https://example.invalid/pr/1"

    def close(self, url):
        if self.fail_close:
            raise OSError("x")
        self.closed.append(url)


class Night(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.mode = os.path.join(self.root, "qa-night-test.mode")
        self.jira, self.pr, self.reports = FakeJira(), FakePr(), []
        self.pol = qa_policy.Policy(POLICY)

    def set_mode(self, m):
        with open(self.mode, "w") as f:
            f.write(m)

    def ports(self):
        return nt.Ports(self.jira, self.pr, self.reports.append)

    def go(self, now=NIGHT, policy=POLICY, fix=FIX_POLICY, **kw):
        return nt.run(self.root, self.mode, policy, fix, now, self.ports(), **kw)

    def test_off_by_default_does_nothing(self):
        self.assertEqual(self.go(policy="/nope"), {"mode": "off"})
        self.assertEqual(os.listdir(self.root), [])

    def test_outside_window_skips(self):
        self.set_mode("on")
        self.assertEqual(self.go(now=NOON)["result"], "outside_window")
        self.assertEqual(self.jira.created, [])
        self.assertIn("stages", self.go(now=NOON, ignore_window=True))

    def test_on_full_flow_reports_and_closes(self):
        self.set_mode("on")
        res = self.go()
        self.assertTrue(all(res["stages"].values()), res)
        self.assertEqual(self.jira.created[0][1], [self.pol.text("ticket_label")])
        self.assertTrue(self.pr.opened[0].startswith(self.pol.text("pr_title_prefix")))
        self.assertEqual(len(self.reports), 1)
        self.assertIn("성공", self.reports[0].splitlines()[0])
        self.assertIn("draft PR: 성공", self.reports[0])
        self.assertEqual(self.pr.closed, ["https://example.invalid/pr/1"])
        self.assertEqual(self.jira.closed, ["LRM-900"])
        with open(os.path.join(self.root, "qa", "night-test.jsonl")) as f:
            self.assertEqual(json.loads(f.read())["key"], "LRM-900")

    def test_does_not_touch_real_fix_queue(self):
        self.set_mode("on")
        self.go()
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "qa"))), ["night-test.jsonl"])

    def test_issue_failure_skips_rest_and_still_reports(self):
        self.set_mode("on")
        self.jira = FakeJira(fail=True)
        res = self.go()
        self.assertEqual(res["stages"], {"report": True, "issue": False, "queue": None, "start": None, "pr": None})
        self.assertIn("발급: 실패 — ConnectionError", self.reports[0])
        self.assertIn("draft PR: 건너뜀", self.reports[0])
        self.assertEqual(res["cleanup"], [])

    def test_start_fails_when_report_outside_allow_scope(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "n.tsv")
        with open(POLICY, encoding="utf-8") as f:
            text = f.read().replace("report_area\t매점", "report_area\t서버")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        self.set_mode("on")
        res = self.go(policy=p)
        self.assertFalse(res["stages"]["start"])
        self.assertIn("영역 서버", res["detail"]["start"])
        self.assertEqual(self.pr.opened, [])
        self.assertEqual(self.jira.closed, ["LRM-900"])  # 만든 티켓은 닫음

    def test_dry_calls_nothing_external(self):
        self.set_mode("dry")
        res = self.go()
        self.assertEqual(res["key"], nt.DRY_KEY)
        self.assertTrue(res["stages"]["start"])
        self.assertEqual((self.jira.created, self.pr.opened, self.reports), ([], [], []))
        self.assertEqual(res["report_sent"], "dry")

    def test_cleanup_failure_recorded_and_merge_never_called(self):
        self.set_mode("on")
        self.pr = FakePr(fail_close=True)
        res = self.go()
        self.assertEqual(res["cleanup"], [{"target": "pr", "ok": False, "reason": "OSError"}, {"target": "issue", "ok": True}])
        self.assertFalse(hasattr(self.pr, "merge"))

    def test_keep_when_close_after_report_off(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "n.tsv")
        with open(POLICY, encoding="utf-8") as f:
            text = f.read().replace("pr_close_after_report\t1", "pr_close_after_report\t0")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        self.set_mode("on")
        self.go(policy=p)
        self.assertEqual((self.pr.closed, self.jira.closed), ([], []))

    def test_report_kind_found_from_channel_table(self):
        hubs = os.path.join(HERE, "../../hubs")
        self.assertEqual(nt.report_kind(hubs, self.pol.text("report_channel")), "warn")
        with self.assertRaises(qa_policy.PolicyError):
            nt.report_kind(hubs, "nope")

    def test_window_wraps_midnight(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "n.tsv")
        with open(POLICY, encoding="utf-8") as f:
            text = f.read().replace("window\t2-5", "window\t23-3")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        pol = nt.Policy(p)
        self.assertTrue(pol.in_window(datetime.datetime(2026, 12, 2, 0, 30).timestamp()))
        self.assertFalse(pol.in_window(NOON))

    def test_jira_labels_and_transition_by_name(self):
        import qa_jira
        sent = []

        def opener(req, timeout):
            sent.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
            if req.full_url.endswith("/transitions") and req.data is None:
                return io.BytesIO(b'{"transitions":[{"id":"7","name":"\xec\x99\x84\xeb\xa3\x8c"}]}')
            return io.BytesIO(b'{"key":"LRM-1"}' if req.full_url.endswith("/issue") else b"")
        j = nt.JiraPort(qa_jira.Jira({"base": "https://b", "project": "LRM", "issue_type": "버그"}, "e", "t", opener=opener), "완료")
        self.assertEqual(j.create("t", "d", "Low", ["qa-night-test"]), "LRM-1")
        self.assertEqual(sent[0][2]["fields"]["labels"], ["qa-night-test"])
        j.close("LRM-1")
        self.assertEqual(sent[-1], ("POST", "https://b/rest/api/2/issue/LRM-1/transitions", {"transition": {"id": "7"}}))
        with self.assertRaises(qa_jira.JiraError):
            nt.JiraPort(j.jira, "없는 전환").close("LRM-1")

    def test_pr_without_repo_fails_with_reason(self):
        pr = nt.GhPr({"pr_repo": "", "pr_branch_tpl": "b/{day}"})
        with self.assertRaises(RuntimeError):
            pr.open("t", "b", "2026-12-02")

    def test_main_off_and_plist(self):
        env = dict(os.environ)
        os.environ.update(LRM_HUB_DIR=self.root, LRM_QA_NIGHT_MODE=self.mode)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(nt.main([]), 0)
            self.assertEqual(json.loads(out.getvalue()), {"mode": "off"})
        finally:
            os.environ.clear()
            os.environ.update(env)
        with open(os.path.join(HERE, "../../hubs/launchd/ai.lrm.qanighttest.plist"), "rb") as f:
            p = plistlib.load(f)
        self.assertEqual(p["StartCalendarInterval"], {"Hour": 2, "Minute": 0})
        self.assertTrue(p["ProgramArguments"][-1].endswith("/qa_night_test.py"))


if __name__ == "__main__":
    unittest.main()
