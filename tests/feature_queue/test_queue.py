"""feature_queue.py 시험. 가짜 gh·feature_open·알림과 임시 상태 파일만 씀"""
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "hubs", "scripts", "feature_queue.py")
TABLE = (
    "#id\tafter\topen_args\tnote\n"
    "one\tticket:LRM-1040\t--project lrm --ticket LRM-1042 --name '외부 모듈' --slug one\tm\n"
    "two\tticket:LRM-1040,pr:1291\t--project lrm --ticket LRM-1044 --name '대화 창' --slug two\tm\n"
)


def pr(n, title, branch="x", base="dev"):
    return {"number": n, "title": title, "headRefName": branch, "baseRefName": base}


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="fq-")
        self.addCleanup(shutil.rmtree, self.d)
        with open(self.p("queue.tsv"), "w", encoding="utf-8") as f:
            f.write(TABLE)
        self.env = dict(os.environ, FAKE_DIR=self.d, LRM_GH=os.path.join(HERE, "fake_gh.sh"),
                        LRM_FEATURE_OPEN=os.path.join(HERE, "fake_open.sh"), LRM_NOTIFY=os.path.join(HERE, "fake_notify.sh"),
                        LRM_FEATURE_QUEUE_TSV=self.p("queue.tsv"), LRM_FEATURE_QUEUE_STATE=self.p("state", "fq.json"), LRM_WORK_RANK_CACHE=self.p("rank.json"))
        self.ranks({})
        self.merged([])

    def ranks(self, ranks):
        # 시도 시각을 먼 미래로 둬 실제 Jira 를 부르지 않음
        with open(self.p("rank.json"), "w") as f:
            json.dump({"ranks": ranks, "tried": 1e12, "fetched": 1}, f)

    def p(self, *parts):
        return os.path.join(self.d, *parts)

    def merged(self, prs):
        with open(self.p("merged.json"), "w") as f:
            json.dump(prs, f)

    def view(self, n, state, base="dev"):
        with open(self.p(f"view-{n}.json"), "w") as f:
            json.dump({"number": n, "state": state, "baseRefName": base}, f)

    def touch(self, name, text=""):
        with open(self.p(name), "w") as f:
            f.write(text)

    def run_once(self, *extra):
        res = subprocess.run(["python3", SCRIPT, "--once", *extra], env=self.env, capture_output=True, text=True, timeout=60)
        self.out = res.stdout
        return res.returncode

    def calls(self, name):
        try:
            with open(self.p(f"{name}.log")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def sent(self, kind):
        return [c for c in self.calls("notify") if c.startswith(f"--kind {kind} ")]

    def assert_warned(self, rid, result):
        hits = [c for c in self.sent("warn") if f"--subject {rid} --state {result} " in c]
        self.assertEqual(len(hits), 1, self.calls("notify"))
        self.assertIn("--from feature_queue", hits[0])

    def state(self):
        try:
            with open(self.p("state", "fq.json")) as f:
                return json.load(f)["opened"]
        except FileNotFoundError:
            return {}

    def line(self, rid):
        return next(ln for ln in self.out.splitlines() if f" id={rid} " in ln + " ")

    def test_unmet_waits_without_calls(self):
        self.view(1291, "OPEN")
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=waiting", self.line("one"))
        self.assertEqual(self.calls("open"), [])
        self.assertEqual(self.calls("notify"), [])
        self.assertEqual(self.state(), {})

    def write_table(self, rows):
        with open(self.p("queue.tsv"), "w", encoding="utf-8") as f:
            f.write("".join(f"{r}\tticket:LRM-1040\t--project lrm --ticket {t} --type {k} --slug {r}\tm\n" for r, t, k in rows))

    def test_opens_in_rank_order(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.write_table([("low", "LRM-3", "refactor"), ("bug", "LRM-1", "fix"), ("spr", "LRM-2", "feat")])
        self.ranks({"LRM-1": 1, "LRM-2": 2, "LRM-3": 4})
        self.assertEqual(self.run_once(), 0)
        self.assertEqual([c.split("--slug ")[1] for c in self.calls("open")], ["bug", "spr", "low"])

    def test_side_rank_cap(self):
        # 4순위는 스프린트 밖(캐시 순위 3) refactor 티켓. 열린 것 중 미완료로 확인된 것만 셈
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.write_table([(f"r{i}", f"LRM-{i}", "refactor") for i in range(1, 6)])
        self.ranks({f"LRM-{i}": 3 for i in range(1, 6)})
        self.assertEqual(self.run_once("--dry-run"), 0)
        self.assertIn("4순위 동시 상한", self.line("r4"))
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.calls("open")), 3)
        self.run_once()
        self.assertEqual(len(self.calls("open")), 3)
        self.ranks({f"LRM-{i}": 3 for i in range(2, 6)})  # LRM-1 완료
        self.run_once()
        self.assertEqual(len(self.calls("open")), 4)

    def test_keyless_rows_never_stall(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.write_table([(f"k{i}", "''", "feat") for i in range(12)])
        self.run_once()
        self.assertEqual(len(self.calls("open")), 10)
        self.run_once()
        self.assertEqual(len(self.calls("open")), 12)

    def test_met_opens_once_and_notifies_once(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=opened", self.line("one"))
        self.assertIn("결과=waiting", self.line("two"))
        self.assertEqual(len(self.calls("open")), 1)
        self.assertIn("--slug one", self.calls("open")[0])
        self.assertIn("--name 외부 모듈", self.calls("open")[0])
        self.assertEqual(len(self.calls("notify")), 1)
        self.assertIn("--kind done", self.calls("notify")[0])
        self.assertTrue(self.state()["one"]["notified"])
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=done", self.line("-"))
        self.assertIn("one", self.line("-"))
        self.assertNotIn(" id=one ", self.out)
        self.assertEqual(len(self.calls("open")), 1)
        self.assertEqual(len(self.calls("notify")), 1)

    def test_ticket_in_branch_and_pr_condition(self):
        self.merged([pr(11, "분류표", "sprint-20261107/refactor-LRM-1040-iface")])
        self.view(1291, "MERGED")
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=opened", self.line("two"))
        self.assertEqual(len(self.calls("open")), 2)

    def test_word_boundary_and_base(self):
        self.merged([pr(12, "[LRM-10400] 다른 일"), pr(13, "[LRM-1040] main 으로", base="main")])
        self.view(1291, "MERGED", base="main")
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=waiting", self.line("one"))
        self.assertIn("pr:1291", self.line("two"))
        self.assertEqual(self.calls("open"), [])

    def test_open_failure_retries_next_round(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.touch("open_rc", "1")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=open_failed", self.line("one"))
        self.assertEqual(self.state(), {})
        self.assertEqual(self.sent("done"), [])
        self.assert_warned("one", "open_failed")
        os.remove(self.p("open_rc"))
        self.assertEqual(self.run_once(), 0)
        self.assertIn("결과=opened", self.line("one"))
        self.assertEqual(len(self.calls("open")), 2)
        self.assertEqual(len(self.sent("done")), 1)

    def test_notify_failure_retries_notify_only(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.touch("notify_rc", "1")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=notify_failed", self.line("one"))
        self.assertIn("one", self.state())
        os.remove(self.p("notify_rc"))
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.calls("open")), 1)
        self.assertEqual(len(self.calls("notify")), 2)
        self.assertTrue(self.state()["one"]["notified"])

    def test_gh_failure_skips_distinct_from_waiting(self):
        self.touch("gh_fail")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=gh_error", self.line("one"))
        self.assertNotIn("결과=waiting", self.out)
        self.assertEqual(self.calls("open"), [])
        self.assert_warned("one", "gh_error")
        self.assert_warned("two", "gh_error")

    def test_warn_failure_logged_not_fatal(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.touch("open_rc", "1")
        self.touch("notify_rc", "1")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("경고 알림 실패", self.line("one"))
        self.assertIn("결과=waiting", self.line("two"))

    def test_dry_run_sends_no_warn(self):
        self.touch("gh_fail")
        self.assertEqual(self.run_once("--dry-run"), 1)
        self.assertIn("결과=gh_error", self.line("one"))
        self.assertEqual(self.calls("notify"), [])

    def test_lock_blocks_second_round(self):
        os.makedirs(self.p("state"))
        fd = os.open(self.p("state", "fq.json.lock"), os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            self.merged([pr(10, "[LRM-1040] 분류표")])
            self.assertEqual(self.run_once(), 3)
            self.assertIn("결과=locked", self.out)
            self.assertEqual(self.calls("gh"), [])
            self.assertEqual(self.calls("open"), [])
        finally:
            os.close(fd)

    def test_dry_run_writes_nothing(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.assertEqual(self.run_once("--dry-run"), 0)
        self.assertIn("결과=would_open", self.line("one"))
        self.assertEqual(self.calls("open"), [])
        self.assertEqual(self.calls("notify"), [])
        self.assertFalse(os.path.exists(self.p("state", "fq.json")))

    def test_corrupt_state_opens_nothing(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        for text in ("{bad", '{"opened": {"one": "x"}}', "[]"):
            os.makedirs(self.p("state"), exist_ok=True)
            self.touch(os.path.join("state", "fq.json"), text)
            self.assertEqual(self.run_once(), 2, text)
            self.assertIn("결과=bad_state", self.out)
            self.assertNotIn("Traceback", self.out)
        self.assertEqual(self.calls("open"), [])
        hits = [c for c in self.sent("warn") if "--subject queue --state bad_state " in c]
        self.assertEqual(len(hits), 3)  # 대역에는 하루 1회 판정이 없어 회차마다 1건

    def test_unwritable_state_dir_opens_nothing(self):
        if os.geteuid() == 0:
            self.skipTest("root 는 권한 무시")
        os.makedirs(self.p("state"))
        self.touch(os.path.join("state", "fq.json.lock"))
        os.chmod(self.p("state"), 0o555)
        self.addCleanup(os.chmod, self.p("state"), 0o755)
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        for _ in range(2):
            self.assertEqual(self.run_once(), 1)
            self.assertIn("결과=state_failed", self.out)
        self.assertEqual(self.calls("open"), [])
        self.assertEqual(self.sent("done"), [])

    def test_killed_during_notify_keeps_record(self):
        self.merged([pr(10, "[LRM-1040] 분류표")])
        self.view(1291, "OPEN")
        self.touch("notify_kill")
        self.assertNotEqual(self.run_once(), 0)
        self.assertEqual(self.state()["one"]["notified"], False)
        os.remove(self.p("notify_kill"))
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.calls("open")), 1)
        self.assertEqual(len(self.sent("done")), 2)
        self.assertTrue(self.state()["one"]["notified"])

    def test_gh_non_list_json_skips_row(self):
        self.touch("merged.json", '{"message": "x"}')
        self.view(1291, "MERGED")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=gh_error", self.line("one"))
        self.assertIn("결과=gh_error", self.line("two"))
        self.assertNotIn("Traceback", self.out)
        self.touch("merged.json", "[]")
        self.touch("view-1291.json", "null")
        with open(self.p("queue.tsv"), "a", encoding="utf-8") as f:
            f.write("three\tpr:1291\t--slug three\tm\n")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=gh_error", self.line("three"))
        self.assertIn("결과=waiting", self.line("one"))

    def test_duplicate_id_is_bad_row(self):
        with open(self.p("queue.tsv"), "a", encoding="utf-8") as f:
            f.write("one\tticket:LRM-1\t--slug one\tm\n")
        self.merged([pr(10, "[LRM-1040] 분류표"), pr(11, "[LRM-1] x")])
        self.view(1291, "OPEN")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("중복", self.out)
        self.assert_warned("one", "bad_row")
        self.assertEqual(len(self.calls("open")), 1)

    def test_log_line_has_round_and_id(self):
        self.run_once()
        for ln in self.out.splitlines():
            self.assertRegex(ln, r"회차=\d{8}T\d{6} id=\S+ 결과=\w+")

    def test_bad_row_reported(self):
        with open(self.p("queue.tsv"), "a", encoding="utf-8") as f:
            f.write("bad\tafter:x\t--name x\tm\n")
        self.assertEqual(self.run_once(), 1)
        self.assertIn("결과=bad_row", self.line("bad"))
        self.assert_warned("bad", "bad_row")


if __name__ == "__main__":
    unittest.main()
