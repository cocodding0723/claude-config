#!/usr/bin/env python3
"""pr_smoke 진입점 시험: off 무동작, night 단계 연결(가짜 gh·기기·Jira), 실행 실패에도 판정은 돎, precheck 빠진 항목 보고."""
import os
import unittest
from unittest import mock

import helpers
import pr_smoke
import pr_smoke_core as core
from test_file import FakeJira
from test_run import FakeTool


def ok_run(*args, **kwargs):
    return type("P", (), {"returncode": 0})()


class Night(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.day = "2026-12-09"
        self.gh = helpers.FakeGh([helpers.pr(1, "2026-12-09T03:00:00Z"), helpers.pr(2, "2026-12-09T04:00:00Z", files=("docs/a.md",))])

    def test_off(self):
        res = pr_smoke.night(self.root, self.day, core.OFF, FakeTool(), self.gh, FakeJira())
        self.assertEqual(res["stages"], {})

    def test_dry_runs_all_stages(self):
        res = pr_smoke.night(self.root, self.day, core.DRY, FakeTool(), self.gh, FakeJira(), sleep=lambda s: None)
        self.assertEqual(list(res["stages"]), ["collect", "run", "judge", "file"])
        self.assertTrue(all(s["ok"] for s in res["stages"].values()))
        self.assertEqual(res["stages"]["judge"]["result"]["count"], {"pass": 1, "fail": 0, "na": 0, "skip": 1})
        self.assertTrue(os.path.isfile(os.path.join(core.day_dir(self.root, self.day), "night.json")))

    def test_run_failure_still_judges_as_na(self):
        class NoTool(FakeTool):
            def ready(self):
                return "기기 도구 없음"
        res = pr_smoke.night(self.root, self.day, core.DRY, NoTool(), self.gh, FakeJira())
        self.assertFalse(res["stages"]["run"]["ok"])
        self.assertIn("기기 도구 없음", res["stages"]["run"]["error"])
        self.assertEqual(res["stages"]["judge"]["result"]["count"]["na"], 1)

    def test_precheck_reports_missing(self):
        helpers.edit_policy(self.root, device_tool=os.path.join(self.root, "none.py"))
        res = pr_smoke.precheck(self.root, run=lambda *a, **k: type("P", (), {"returncode": 0})())
        self.assertFalse(res["ok"])
        bad = {c["name"] for c in res["checks"] if not c["ok"]}
        self.assertIn("기기 도구", bad)
        self.assertIn("모드 off", bad)
        self.assertIn("CI 개발 APK(최신)", bad)

    def test_precheck_ci_apk_missing(self):
        class NoCi(FakeTool):
            def apk_ready(self, branch, repo, timeout=0):
                raise pr_smoke.pr_smoke_run.StepError("성공한 개발 빌드 없음")
        res = pr_smoke.precheck(self.root, run=lambda *a, **k: type("P", (), {"returncode": 0})(), tool=NoCi())
        bad = {c["name"]: c.get("fix", "") for c in res["checks"] if not c["ok"]}
        self.assertIn("성공한 개발 빌드 없음", bad["CI 개발 APK(최신)"])


class Precheck(unittest.TestCase):
    BOTH = {"R3CX40MTWQT", "R5CR30EPYZF"}

    def check(self, offline):
        root = helpers.hub(self)
        with open(os.path.join(root, core.MODE_FILE), "w") as f:
            f.write("dry\n")
        tool = FakeTool()
        tool.offline = offline
        with mock.patch.object(pr_smoke.shutil, "which", lambda name: "/bin/" + name):
            res = pr_smoke.precheck(root, run=ok_run, tool=tool)
        return res, {c["name"]: c["ok"] for c in res["checks"]}

    def test_two_devices(self):
        _, state = self.check(set())
        self.assertTrue(state["기기 S24"] and state["기기 A42"] and state["연결 기기 2/2"])

    def test_one_device_passes_and_names_the_other(self):
        res, state = self.check({"R5CR30EPYZF"})
        self.assertTrue(state["기기 S24"])
        self.assertFalse(state["기기 A42"])
        self.assertTrue(state["연결 기기 1/2"])
        self.assertTrue(res["ok"])

    def test_no_device_fails(self):
        res, state = self.check(self.BOTH)
        self.assertFalse(state["연결 기기 0/2"])
        self.assertFalse(res["ok"])


class Budget(unittest.TestCase):
    """자동화가 precheck 을 120초에 끊으므로 바깥 호출 제한의 합이 그보다 작아야 함"""
    LIMIT = 120

    def test_apk_not_downloaded_and_every_call_bounded(self):
        root = helpers.hub(self)
        pol = core.Policy(core.policy_path(root))
        used = []

        class Recording(FakeTool):
            def fetch(self, branch, repo):
                raise AssertionError("precheck 은 APK 를 받지 않음")

            def apk_ready(self, branch, repo, timeout=0):
                used.append(timeout)

            def online(self, timeout=0):
                used.append(timeout)
                return super().online()

        def gh(*a, **k):
            used.append(k["timeout"])
            return ok_run()
        pr_smoke.precheck(root, run=gh, tool=Recording())
        self.assertEqual(len(used), 3)
        self.assertTrue(all(t > 0 for t in used))
        self.assertLess(sum(used), self.LIMIT)

    def test_hung_device_list_is_reported(self):
        class Hung(FakeTool):
            def online(self, timeout=0):
                raise pr_smoke.pr_smoke_run.StepError("devices 응답 없음")
        res = pr_smoke.precheck(helpers.hub(self), run=ok_run, tool=Hung())
        fixes = {c["name"]: c.get("fix", "") for c in res["checks"]}
        self.assertIn("devices 응답 없음", fixes["기기 S24"])
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
