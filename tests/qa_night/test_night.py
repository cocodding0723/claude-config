#!/usr/bin/env python3
"""qa_night_test.py 시험: 모드·시각 창·단계 흐름(발급→큐→착수 dry→draft PR)·아침 보고 문장·정리(닫기만)·실제 큐 무변경. 가짜 Ports 만 씀."""
import contextlib
import datetime
import io
import json
import os
import plistlib
import signal
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_night_test as nt  # noqa: E402
import qa_policy  # noqa: E402

POLICY = os.path.join(HERE, "../../hubs/qa-night-test.tsv")
HUB_REPORT = os.path.join(HERE, "../../hubs/scripts/hub_report.py")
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
        self.assertIn("draft PR 성공", self.reports[0])
        self.assertIn("PR 닫기 성공 · 티켓 닫기 성공", self.reports[0])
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
        self.assertIn("발급 실패(ConnectionError)", self.reports[0])
        self.assertIn("draft PR 건너뜀", self.reports[0])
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
        self.assertEqual(res["key"], self.pol.text("dry_key"))
        self.assertTrue(res["stages"]["start"])
        self.assertEqual((self.jira.created, self.pr.opened, self.reports), ([], [], []))
        self.assertEqual(res["report_sent"], "dry")

    def test_cleanup_failure_recorded_and_merge_never_called(self):
        self.set_mode("on")
        self.pr = FakePr(fail_close=True)
        res = self.go()
        self.assertEqual(res["cleanup"], [{"target": "pr", "ok": False, "reason": "OSError"}, {"target": "issue", "ok": True}])
        self.assertFalse(hasattr(self.pr, "merge"))
        self.assertIn("PR 닫기 실패(OSError) · 티켓 닫기 성공", self.reports[0])  # 정리 실패도 보고에 실림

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
        pr = nt.GhPr({"pr_repo": "", "pr_branch_tpl": "b/{day}", "pr_repo_missing": self.pol.text("pr_repo_missing")}, {})
        with self.assertRaisesRegex(RuntimeError, self.pol.text("pr_repo_missing")):
            pr.open("t", "b", "2026-12-02")

    def test_sigterm_in_stage_still_cleans_logs_and_reports(self):
        """결함: SIGTERM 의 SystemExit 가 step 의 except Exception 을 지나 티켓 닫기·아침 보고·기록이 모두 빠졌음"""
        self.set_mode("on")
        self.pr.open = lambda *a: nt._on_term(signal.SIGTERM, None)
        try:
            res = self.go()
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)  # 정리 중 두 번째 신호 무시
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
        self.assertEqual(res["terminated"], 128 + signal.SIGTERM)
        self.assertIs(res["stages"]["pr"], False)
        self.assertEqual(self.jira.closed, ["LRM-900"])
        self.assertEqual(len(self.reports), 1)
        self.assertIn(self.pol.text("stage_terminated"), self.reports[0])
        with open(os.path.join(self.root, "qa", "night-test.jsonl")) as f:
            self.assertEqual(json.loads(f.read())["terminated"], 128 + signal.SIGTERM)

    def term(self, *a, **k):
        nt._on_term(signal.SIGTERM, None)

    def run_term(self):
        self.set_mode("on")
        try:
            return self.go()
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

    def test_sigterm_in_cleanup_keeps_cleaning(self):
        """결함3: _try 의 except Exception 이 정리 중 신호를 삼켜 종료 0, 신호 뒤 정리도 멈출 수 있었음"""
        self.pr.close = self.term
        res = self.run_term()
        self.assertEqual(res["terminated"], 128 + signal.SIGTERM)
        self.assertEqual(self.jira.closed, ["LRM-900"])  # PR 닫기 중 신호 뒤에도 티켓 닫기 진행
        self.assertEqual(res["cleanup"][0], {"target": "pr", "ok": False, "reason": nt.Terminated.__name__})
        self.assertEqual(len(self.reports), 1)

    def test_sigterm_in_send_exits_143(self):
        """결함3: 보고 전송 중 신호가 전송 실패로 바뀌어 종료 3"""
        self.reports = []
        self.ports = lambda: nt.Ports(self.jira, self.pr, self.term)
        res = self.run_term()
        self.assertEqual(res["terminated"], 128 + signal.SIGTERM)
        self.assertEqual(res["report_sent"], nt.Terminated.__name__)
        self.assertEqual(self.jira.closed, ["LRM-900"])

    def test_sigterm_during_jira_call_is_stage_terminated(self):
        """결함3: qa_jira 가 발급 호출 중 신호를 JiraError 로 바꿔 stage_terminated 가 안 찍히고 종료 0"""
        import qa_jira
        jira = qa_jira.Jira({"base": "https://example.invalid", "project": "LRM", "issue_type": "Bug"}, "e", "t", opener=self.term)
        self.jira = nt.JiraPort(jira, "닫힘")
        res = self.run_term()
        self.assertEqual(res["terminated"], 128 + signal.SIGTERM)
        self.assertEqual(res["detail"]["issue"], self.pol.text("stage_terminated"))

    def test_sigterm_between_stages_still_cleans(self):
        """단계 사이(단계 밖) 신호도 같은 정리·보고를 탐"""
        orig = nt.Night.step

        def step(night, name, fn):
            if name == "start":
                nt._on_term(signal.SIGTERM, None)
            return orig(night, name, fn)
        nt.Night.step = step
        try:
            res = self.run_term()
        finally:
            nt.Night.step = orig
        self.assertEqual(res["terminated"], 128 + signal.SIGTERM)
        self.assertEqual(self.jira.closed, ["LRM-900"])
        self.assertEqual(len(self.reports), 1)

    def test_start_failure_text_from_policy(self):
        self.set_mode("dry")
        bad = os.path.join(self.root, "p.tsv")
        with open(POLICY, encoding="utf-8") as f:
            txt = f.read().replace("start_fail\t착수 안 됨({why})", "start_fail\tNOSTART[{why}]")
        with open(bad, "w", encoding="utf-8") as f:
            f.write(txt.replace("report_area\t매점", "report_area\t서버"))
        res = self.go(policy=bad)
        self.assertTrue(res["detail"]["start"].startswith("NOSTART["), res["detail"])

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
        start = int(self.pol.text("window").split("-")[0])
        self.assertEqual(p["StartCalendarInterval"], {"Hour": start, "Minute": 0})  # 시작 시각 기준은 표 window 한 곳
        self.assertTrue(p["ProgramArguments"][-1].endswith("/qa_night_test.py"))
        n = lambda k: self.pol.num(k)  # noqa: E731
        import qa_jira
        # SIGTERM 뒤 정리 최악: 진행 중 git 1 + 복귀 git 3 · PR 닫기·생성 중 gh 2 · Jira 닫기(전환 조회·전환) 2 · 보고 1
        self.assertGreaterEqual(p.get("ExitTimeOut", 20), 4 * n("git_timeout") + 2 * n("gh_timeout") + 2 * qa_jira.TIMEOUT_S
                                + n("report_timeout"))


class Report(unittest.TestCase):
    """아침 보고가 실제 hub_report add 검사를 통과하는지. 결함: 6줄 보고가 3줄 상한에 걸려 거부되고 예외가 삼켜짐"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.mode = os.path.join(self.root, "qa-night-test.mode")
        with open(self.mode, "w") as f:
            f.write("on")

    def hub_report_dry(self, text):
        env = dict(os.environ, LRM_HUB_DIR=self.root, LRM_REPORT_OUTBOX=os.path.join(self.root, "o.jsonl"))
        return subprocess.run([sys.executable, "-I", HUB_REPORT, "add", "--hub", "qa-night-test", "--task", "없음", "--kind", "warn",
                               "--text", text, "--auto", "--dry-run"], env=env, capture_output=True, text=True, timeout=60)

    def morning(self, jira=None, pr=None):
        sent = []
        nt.run(self.root, self.mode, POLICY, FIX_POLICY, NIGHT, nt.Ports(jira or FakeJira(), pr or FakePr(), sent.append))
        return sent[0]

    def test_sigterm_report_accepted_by_hub_report(self):
        pr = FakePr()
        pr.open = lambda *a: nt._on_term(signal.SIGTERM, None)
        try:
            text = self.morning(pr=pr)
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
        r = self.hub_report_dry(text)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_sigterm_in_cleanup_report_accepted_by_hub_report(self):
        pr = FakePr()
        pr.close = lambda url: nt._on_term(signal.SIGTERM, None)
        try:
            text = self.morning(pr=pr)
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
        self.assertIn(nt.Terminated.__name__, text)
        r = self.hub_report_dry(text)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_success_accepted_by_hub_report(self):
        r = self.hub_report_dry(self.morning())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_long_failure_accepted_by_hub_report(self):
        class LongFail(FakeJira):
            def create(self, *a, **k):
                raise RuntimeError("가" * 500)
        text = self.morning(jira=LongFail())
        self.assertLessEqual(len(text.splitlines()), 3)
        r = self.hub_report_dry(text)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cleanup_failure_accepted_by_hub_report(self):
        r = self.hub_report_dry(self.morning(pr=FakePr(fail_close=True)))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_send_failure_recorded_and_exit_code(self):
        def bad(text):
            raise subprocess.CalledProcessError(2, "hub_report", stderr="오류: --text 가 6줄 — 3줄 이내로\n")
        res = nt.run(self.root, self.mode, POLICY, FIX_POLICY, NIGHT, nt.Ports(FakeJira(), FakePr(), bad))
        self.assertEqual(res["report_sent"], "CalledProcessError(2): 오류: --text 가 6줄 — 3줄 이내로")
        with open(os.path.join(self.root, "qa", "night-test.jsonl")) as f:
            self.assertIn("CalledProcessError", json.loads(f.read())["report_sent"])
        env = dict(os.environ)
        orig = nt.real_ports
        os.environ.update(LRM_HUB_DIR=self.root, LRM_QA_NIGHT_MODE=self.mode, LRM_QA_NIGHT_POLICY=POLICY,
                          LRM_QA_FIX_POLICY=FIX_POLICY, LRM_QA_NIGHT_NOW=str(NIGHT))
        nt.real_ports = lambda root, pol: nt.Ports(FakeJira(), FakePr(), bad)
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(nt.main([]), nt.EXIT_REPORT)
            self.assertIn("전송 실패", err.getvalue())
        finally:
            nt.real_ports = orig
            os.environ.clear()
            os.environ.update(env)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

    def test_outside_window_logged_one_line(self):
        nt.run(self.root, self.mode, POLICY, FIX_POLICY, NOON, nt.Ports())
        with open(os.path.join(self.root, "qa", "night-test.jsonl")) as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([r["result"] for r in rows], ["outside_window"])


class GhPrCleanup(unittest.TestCase):
    """push 뒤 PR 생성 실패·SIGTERM 에도 원래 브랜치 복귀·시험 브랜치(로컬·원격) 삭제"""

    T = {"pr_repo": "/repo", "pr_branch_tpl": "qa-night-test/{day}", "pr_base": "main", "pr_marker": "m.md"}
    N = {"git_timeout": 1, "gh_timeout": 1}

    def make(self, fail_on):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if fail_on(cmd):
                if fail_on(cmd) is SystemExit:
                    raise SystemExit(143)
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="home\n" if "rev-parse" in cmd else "https://x/pr/1\n")
        return nt.GhPr(dict(self.T, pr_repo=tempfile.mkdtemp()), self.N, run), calls

    def git_tail(self, calls):
        return [c[3:] for c in calls if c[0] == "git"][-3:]

    def test_pr_create_failure_cleans_branches(self):
        pr, calls = self.make(lambda c: c[:3] == ["gh", "pr", "create"])
        with self.assertRaises(subprocess.CalledProcessError):
            pr.open("t", "b", "2026-12-02")
        self.assertEqual(self.git_tail(calls), [["switch", "--force", "home"], ["branch", "-D", "qa-night-test/2026-12-02"],
                                                ["push", "origin", "--delete", "qa-night-test/2026-12-02"]])

    def test_sigterm_during_push_cleans_branches(self):
        pr, calls = self.make(lambda c: SystemExit if c[3:5] == ["push", "-u"] else None)
        with self.assertRaises(SystemExit):
            pr.open("t", "b", "2026-12-02")
        self.assertEqual(self.git_tail(calls)[-1], ["push", "origin", "--delete", "qa-night-test/2026-12-02"])
        try:
            with self.assertRaises(nt.Terminated):
                nt._on_term(signal.SIGTERM, None)
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

    def test_success_keeps_remote_and_returns_home(self):
        pr, calls = self.make(lambda c: None)
        self.assertEqual(pr.open("t", "b", "2026-12-02"), "https://x/pr/1")
        self.assertEqual(self.git_tail(calls)[-2:], [["switch", "--force", "home"], ["branch", "-D", "qa-night-test/2026-12-02"]])
        self.assertFalse(any("--delete" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
