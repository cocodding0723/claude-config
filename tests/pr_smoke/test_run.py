#!/usr/bin/env python3
"""pr_smoke_run 시험: 잠금·설치(wipe 기기만 지우고 재설치)·PR별 단계 순서·빌드 미포함·건너뜀·실패해도 반납·입구/무작위 조작. 가짜 Tool 만 씀."""
import json
import os
import threading
import unittest

import helpers
import pr_smoke_core as core
import pr_smoke_run as prun
import qa_policy


class FakeTool:
    def fetch(self, branch, repo):
        return "/ci/app.apk", "head"

    def contains(self, repo, head, sha):
        return True

    def __init__(self, fail=None, conflict=False, conflict_text="설치 실패: INSTALL_FAILED_UPDATE_INCOMPATIBLE. 기존 앱과 서명이 다름"):
        self.conflict_text = conflict_text
        self.calls, self.adbs, self.fail, self.conflict = [], [], fail or {}, conflict
        self.lock = threading.Lock()
        self.installs = {}

    def ready(self):
        return ""

    def call(self, *args, timeout=0):
        serial = args[args.index("--serial") + 1] if "--serial" in args else ""
        with self.lock:
            self.calls.append((serial,) + args)
        key = args[0] if args[0] != "record" and args[0] != "lock" else f"{args[0]} {args[1]}"
        if key in self.fail and serial in self.fail[key]:
            raise prun.StepError(f"{key} 실패")
        if args[0] == "install":
            n = self.installs[serial] = self.installs.get(serial, 0) + 1
            if self.conflict and n == 1:
                raise prun.StepError(self.conflict_text)
            return {"ok": True, "version": "0.1.0"}
        if "--out" in args:
            with open(args[args.index("--out") + 1], "w") as f:
                f.write("x")
        return {"ok": True}

    def adb(self, serial, *args, timeout=0):
        with self.lock:
            self.adbs.append((serial,) + args)
        return "exit-info text"


class Run(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.apk = os.path.join(self.root, "app.apk")
        with open(self.apk, "w") as f:
            f.write("apk")
        os.utime(self.apk, (2000000000, 2000000000))  # 2033년: 모든 PR 보다 새 빌드
        helpers.edit_policy(self.root, apk=self.apk, apk_fetch_branch=None)
        self.day = "2026-12-09"
        self.write_scen([self.scen(1, "explore"), self.scen(2, "skip")])

    def scen(self, pr, route, entry="", merged="2026-12-09T03:00:00Z"):
        return {"pr": pr, "title": "t", "route": route, "entry": entry, "merged_at": merged, "items": []}

    def write_scen(self, scen):
        core.write_json(os.path.join(core.day_dir(self.root, self.day), "scenarios.json"), {"day": self.day, "scenarios": scen})

    def go(self, tool, **kw):
        return prun.run(self.root, self.day, tool, sleep=lambda s: None, **kw)

    def run_json(self, pr, dev):
        with open(os.path.join(core.run_dir(core.day_dir(self.root, self.day), pr, dev), "run.json")) as f:
            return json.load(f)

    def test_both_devices_lock_install_release(self):
        tool = FakeTool()
        res = self.go(tool)
        self.assertEqual(set(res["devices"]), {"S24", "A42"})
        for serial in ("R3CX40MTWQT", "R5CR30EPYZF"):
            mine = [c[1:3] for c in tool.calls if c[0] == serial]
            self.assertEqual(mine[0], ("lock", "acquire"))
            self.assertEqual(mine[1][0], "install")
            self.assertEqual(mine[-1], ("lock", "release"))
        self.assertEqual(res["devices"]["S24"]["prs"], {"1": "ran", "2": "skip"})

    def test_step_order_records_before_launch(self):
        tool = FakeTool()
        self.go(tool, devices=["A42"])
        names = [c[1] if c[1] not in ("record", "lock") else f"{c[1]} {c[2]}" for c in tool.calls if c[0] == "R5CR30EPYZF"]
        self.assertEqual(names, ["lock acquire", "install", "stop", "record start", "launch", "screenshot", "record stop", "logs", "stop",
                                 "lock release"])
        r = self.run_json(1, "A42")
        self.assertEqual((r["status"], r["seed"]), ("ran", 1))
        self.assertEqual(r["files"], {"screen": "screen.png", "video": "video.mp4", "logcat": "logcat.txt", "exit_info": "exit-info.txt"})
        monkey = [a for a in tool.adbs if "monkey" in a]
        self.assertIn("-s", monkey[0])
        self.assertIn("com.basakansoft.loverevolutionmaker.dev", monkey[0])

    def test_wipe_device_reinstalls_on_signature_conflict(self):
        path = os.path.join(self.root, "pr-smoke.tsv")
        with open(path, encoding="utf-8") as f:
            text = f.read().replace("R5CR30EPYZF:A42:wipe", "R5CR30EPYZF:A42:keep")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        tool = FakeTool(conflict=True)
        res = self.go(tool)
        self.assertTrue(res["devices"]["S24"]["wiped"])
        self.assertIn(("R3CX40MTWQT", "uninstall", "com.basakansoft.loverevolutionmaker.dev"), tool.adbs)
        self.assertFalse(res["devices"]["A42"]["wiped"])  # keep 기기는 지우지 않고 실패
        self.assertIn("설치 실패", res["devices"]["A42"]["error"])
        self.assertFalse(any(a[0] == "R5CR30EPYZF" and a[1] == "uninstall" for a in tool.adbs))
        self.assertEqual(res["devices"]["A42"]["prs"], {})
        self.assertIn(("R5CR30EPYZF", "lock", "release"), [c[:3] for c in tool.calls])

    def test_wipe_device_reinstalls_on_version_downgrade(self):
        tool = FakeTool(conflict=True, conflict_text="Failure [INSTALL_FAILED_VERSION_DOWNGRADE: Downgrade detected]")
        res = self.go(tool, devices=["S24"])
        self.assertTrue(res["devices"]["S24"]["wiped"])
        self.assertEqual(res["devices"]["S24"]["prs"]["1"], "ran")

    def test_lock_fail_skips_device(self):
        tool = FakeTool(fail={"lock acquire": ["R5CR30EPYZF"]})
        res = self.go(tool)
        self.assertFalse(res["devices"]["A42"]["lock"])
        self.assertIn("잠금 실패", res["devices"]["A42"]["error"])
        self.assertFalse(any(c[0] == "R5CR30EPYZF" and c[1] == "install" for c in tool.calls))

    def test_not_in_build_when_apk_older(self):
        os.utime(self.apk, (1000000000, 1000000000))
        tool = FakeTool()
        res = self.go(tool, devices=["S24"])
        self.assertEqual(res["devices"]["S24"]["prs"]["1"], "not_in_build")
        self.assertFalse(any(c[1] == "launch" for c in tool.calls))

    def test_launch_fail_still_stops_record_and_logs(self):
        tool = FakeTool(fail={"launch": ["R3CX40MTWQT"]})
        res = self.go(tool, devices=["S24"])
        self.assertEqual(res["devices"]["S24"]["prs"]["1"], "error")
        names = [c[1] if c[1] != "record" else f"record {c[2]}" for c in tool.calls]
        self.assertIn("record stop", names)
        self.assertIn("logs", names)
        self.assertFalse(any("monkey" in a for a in tool.adbs))

    def test_entry_route_uses_entry_cmd(self):
        helpers.edit_policy(self.root, entry_cmd="am start -n {app}/x --es lrm_entry {entry}")
        self.write_scen([self.scen(5, "entry", "shop")])
        tool = FakeTool()
        self.go(tool, devices=["A42"])
        shells = [a for a in tool.adbs if a[1] == "shell" and "am" in a]
        self.assertEqual(shells[0][2:], ("am", "start", "-n", "com.basakansoft.loverevolutionmaker.dev/x", "--es", "lrm_entry", "shop"))

    def test_ci_apk_fetch_and_build_time(self):
        helpers.edit_policy(self.root, apk_fetch_branch="dev")
        self.write_scen([dict(self.scen(1, "explore"), sha="in"), dict(self.scen(2, "explore"), sha="out")])
        tool = FakeTool()
        tool.fetch = lambda branch, repo: ("/ci/app.apk", "head1")
        tool.contains = lambda repo, head, sha: sha == "in"
        res = self.go(tool, devices=["A42"])
        self.assertEqual(res["devices"]["A42"]["prs"], {"1": "ran", "2": "not_in_build"})
        self.assertIn(("R5CR30EPYZF", "install", "--apk", "/ci/app.apk"), [c[:4] for c in tool.calls])

    def test_ci_apk_fetch_failure_stops_run(self):
        helpers.edit_policy(self.root, apk_fetch_branch="dev")
        tool = FakeTool()

        def fail(branch, repo):
            raise prun.StepError("성공한 개발 빌드 없음")
        tool.fetch = fail
        with self.assertRaises(qa_policy.PolicyError):
            self.go(tool)

    def test_pr_filter(self):
        self.write_scen([self.scen(1, "explore"), self.scen(3, "explore")])
        res = self.go(FakeTool(), prs=[3], devices=["A42"])
        self.assertEqual(list(res["devices"]["A42"]["prs"]), ["3"])

    def test_missing_scenarios(self):
        os.remove(os.path.join(core.day_dir(self.root, self.day), "scenarios.json"))
        with self.assertRaises(qa_policy.PolicyError):
            self.go(FakeTool())

    def test_missing_tool(self):
        helpers.edit_policy(self.root, device_tool=os.path.join(self.root, "none.py"))
        pol = core.Policy(core.policy_path(self.root))
        with self.assertRaises(qa_policy.PolicyError):
            prun.run(self.root, self.day, prun.Tool(pol))


if __name__ == "__main__":
    unittest.main()
