#!/usr/bin/env python3
"""pr_smoke 진입점 시험: off 무동작, night 단계 연결(가짜 gh·기기·Jira), 실행 실패에도 판정은 돎, precheck 빠진 항목 보고."""
import os
import unittest

import helpers
import pr_smoke
import pr_smoke_core as core
from test_file import FakeJira
from test_run import FakeTool


class Night(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.day = "2026-12-09"
        apk = os.path.join(self.root, "app.apk")
        open(apk, "w").close()
        os.utime(apk, (2000000000, 2000000000))
        helpers.edit_policy(self.root, apk=apk, apk_fetch_branch=None)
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
        self.assertNotIn("개발 APK", bad)

    def test_precheck_ci_apk_missing(self):
        class NoCi(FakeTool):
            def tid(self, serial):
                return "id"

            def fetch(self, branch, repo):
                raise pr_smoke.pr_smoke_run.StepError("성공한 개발 빌드 없음")
        helpers.edit_policy(self.root, apk_fetch_branch="dev")
        res = pr_smoke.precheck(self.root, run=lambda *a, **k: type("P", (), {"returncode": 0})(), tool=NoCi())
        bad = {c["name"]: c.get("fix", "") for c in res["checks"] if not c["ok"]}
        self.assertIn("성공한 개발 빌드 없음", bad["CI 개발 APK(dev)"])


class Precheck(unittest.TestCase):
    def test_devices_checked_when_tool_present(self):
        root = helpers.hub(self)

        class OneDevice(FakeTool):
            def tid(self, serial):
                if serial != "R3CX40MTWQT":
                    raise pr_smoke.pr_smoke_run.StepError("기기 R5CR30EPYZF 연결 안 됨")
                return "id"
        res = pr_smoke.precheck(root, run=lambda *a, **k: type("P", (), {"returncode": 0})(), tool=OneDevice())
        state = {c["name"]: c["ok"] for c in res["checks"]}
        self.assertTrue(state["기기 도구"])
        self.assertTrue(state["기기 S24"])
        self.assertFalse(state["기기 A42"])


if __name__ == "__main__":
    unittest.main()
