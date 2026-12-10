#!/usr/bin/env python3
"""pr_smoke_judge 시험: exit-info 시각 거르기(crash·ANR)·logcat 오류·무시 규칙·기기 합산·건너뜀·확인 불가·점검 항목 상태."""
import os
import unittest
from unittest import mock

import helpers
import pr_smoke_core as core
import pr_smoke_judge as judge

EXIT = """ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)
  package: com.basakansoft.loverevolutionmaker.dev
        ApplicationExitInfo #0:
          timestamp=2026-12-09 23:10:05.100 pid=1 realUid=1 user=0
          process=com.basakansoft.loverevolutionmaker.dev reason=4 (APP CRASH(EXCEPTION)) subreason=0 status=0
        ApplicationExitInfo #1:
          timestamp=2026-12-09 22:00:00.000 pid=2 realUid=1 user=0
          process=x reason=6 (ANR) subreason=0
        ApplicationExitInfo #2:
          timestamp=2026-12-09 23:11:00.000 pid=3 realUid=1 user=0
          process=x reason=10 (USER REQUESTED) subreason=21
"""
LOG_OK = "12-09 23:10:01.000 I/Unity( 1): 시작\n12-09 23:10:02.000 E/Firebase( 1): FATAL EXCEPTION ignored by rule\n"
LOG_BAD = ("12-09 23:10:03.000 E/Unity   ( 1234): NullReferenceException: x\n"
           "12-09 23:10:03.000 E/Unity   ( 1234): at Shop.Open () Exception\n"
           "12-09 23:10:04.000 E/AndroidRuntime( 1234): FATAL EXCEPTION: main\n"
           "12-09 23:10:05.000 E/AndroidRuntime( 999): FATAL EXCEPTION: 다른 앱\n")
STARTED = "2026-12-09 23:10:00"


class Judge(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.day = "2026-12-09"
        self.path = core.day_dir(self.root, self.day)
        self.scen = [{"pr": 1, "title": "a", "route": "explore", "entry": "", "items": ["매점 칸 보임"]},
                     {"pr": 2, "title": "b", "route": "skip", "entry": "", "items": []}]
        core.write_json(os.path.join(self.path, "scenarios.json"), {"day": self.day, "scenarios": self.scen})

    def put(self, pr, dev, status="ran", exit_info="", log=LOG_OK):
        rd = core.run_dir(self.path, pr, dev)
        core.write_json(os.path.join(rd, "run.json"), {"status": status, "started": STARTED, "seed": pr, "route": "explore",
                                                       "files": {"video": "video.mp4"}, "steps": [{"name": "launch", "ok": status == "ran", "error": "x"}]})
        for name, text in (("exit-info.txt", exit_info), ("logcat.txt", log)):
            with open(os.path.join(rd, name), "w") as f:
                f.write(text)

    def verdicts(self):
        res = judge.run(self.root, self.day)
        return res, {v["pr"]: v for v in core.read_json(os.path.join(self.path, "verdicts.json"))["verdicts"]}

    def test_exit_events_after_start_only(self):
        ev = judge.exit_events(EXIT, STARTED)
        self.assertEqual(ev, [{"kind": "crash", "at": "2026-12-09 23:10:05"}])

    def test_pass_when_clean_and_ignored_noise(self):
        self.put(1, "S24")
        self.put(1, "A42")
        res, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.PASS)
        self.assertEqual(v[2]["verdict"], judge.SKIP)
        self.assertEqual(res["count"], {"pass": 1, "fail": 0, "na": 0, "skip": 1})
        self.assertEqual(v[1]["items"], [{"text": "매점 칸 보임", "state": "unverified"}])

    def test_crash_on_one_device_fails_pr(self):
        self.put(1, "S24", exit_info=EXIT)
        self.put(1, "A42")
        res, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.FAIL)
        s24 = next(d for d in v[1]["devices"] if d["device"] == "S24")
        self.assertEqual(s24["kinds"], ["crash"])
        self.assertEqual(res["fail"], [1])

    def test_log_errors_and_anr_line(self):
        self.put(1, "S24", log=LOG_BAD + "12-09 23:10:09 E/ActivityManager: ANR in com.basakansoft.loverevolutionmaker.dev\n")
        self.put(1, "A42")
        _, v = self.verdicts()
        s24 = next(d for d in v[1]["devices"] if d["device"] == "S24")
        self.assertEqual(s24["kinds"], ["anr", "log"])
        self.assertIn("오류 로그 2건", s24["why"])  # 스택 2줄은 1건, 다른 앱 pid 999 는 제외
        self.assertEqual(len(s24["excerpt"]), 4)
        self.assertFalse(any("다른 앱" in ln for ln in s24["excerpt"]))

    def test_log_error_max_allows(self):
        helpers.edit_policy(self.root, log_error_max="5")
        self.put(1, "S24", log=LOG_BAD)
        self.put(1, "A42")
        _, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.PASS)

    def test_na_when_no_device_ran(self):
        self.put(1, "S24", status="not_in_build")
        self.put(1, "A42", status="error")
        _, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.NA)
        a42 = next(d for d in v[1]["devices"] if d["device"] == "A42")
        self.assertEqual(a42["why"][0], "실행 오류")

    def test_one_device_ran_is_enough_for_pass(self):
        self.put(1, "S24")
        _, v = self.verdicts()  # A42 기록 없음
        self.assertEqual(v[1]["verdict"], judge.PASS)

    def test_build_wide_error_is_common_not_pr_failure(self):
        boot = "12-09 23:10:02.000 E/Unity   ( 77): RemoteProviderException : Invalid path in AssetBundleProvider 123\n"
        extra = "12-09 23:10:08.000 E/Unity   ( 77): NullReferenceException: Shop\n"
        scen = [{"pr": n, "title": "x", "route": "explore", "entry": "", "items": []} for n in (1, 3, 4)]
        core.write_json(os.path.join(self.path, "scenarios.json"), {"day": self.day, "scenarios": scen})
        for n in (1, 3):
            self.put(n, "S24", log=boot)
        self.put(4, "S24", log=boot.replace("( 77)", "( 88)").replace("123", "456") + extra.replace("( 77)", "( 88)"))
        _, v = self.verdicts()
        self.assertEqual((v[1]["verdict"], v[3]["verdict"], v[4]["verdict"]), (judge.PASS, judge.PASS, judge.FAIL))
        s24 = next(d for d in v[4]["devices"] if d["device"] == "S24")
        self.assertEqual((s24["why"], s24["common_errors"]), (["오류 로그 1건"], 1))
        data = core.read_json(os.path.join(self.path, "verdicts.json"))
        self.assertEqual(len(data["common"]["S24"]), 1)

    def test_boot_failure_is_na(self):
        stuck = "12-09 23:10:02.000 E/Unity   ( 77): [RemoteAddressable] 원격 리소스 받기 실패 → 재시도 안내\n"
        self.put(1, "S24", log=stuck + LOG_BAD)
        self.put(1, "A42", log=stuck)
        _, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.NA)
        self.assertEqual(v[1]["devices"][0]["why"], ["부팅 실패(로딩에서 멈춤)"])

    def test_login_screen_is_na_unless_crash(self):
        self.put(1, "S24")
        self.put(1, "A42", exit_info=EXIT)
        same = lambda pol, shot, ref: 0.0 if os.path.basename(ref).startswith("sign-in-S24") and shot.endswith("boot.png") else 0.9
        with mock.patch.object(judge, "screen_diff", same):
            _, v = self.verdicts()
        s24, a42 = v[1]["devices"]
        self.assertEqual((s24["verdict"], a42["verdict"]), (judge.NA, judge.FAIL))
        self.assertIn("sign-in", s24["why"][0])
        self.assertEqual(v[1]["verdict"], judge.FAIL)

    def test_missing_logcat_is_na_not_pass(self):
        self.put(1, "S24")
        os.remove(os.path.join(core.run_dir(self.path, 1, "S24"), "logcat.txt"))
        _, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.NA)
        self.assertEqual(v[1]["devices"][0]["why"][0], "로그 수집 실패")

    def test_too_few_runs_no_common(self):
        self.put(1, "S24", log=LOG_BAD)
        _, v = self.verdicts()
        self.assertEqual(v[1]["verdict"], judge.FAIL)

    def test_screen_compare_only_with_entry_and_baseline(self):
        pol = core.Policy(core.policy_path(self.root))
        self.assertEqual(judge.screen_diff(pol, "/nope.png", "/nope2.png"), -1)


if __name__ == "__main__":
    unittest.main()
