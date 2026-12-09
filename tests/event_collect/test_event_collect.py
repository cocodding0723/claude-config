"""event_collect.py 검증. 허브 폴더·작업판·원장은 임시 폴더, 실제 기록은 읽지 않음."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import event_collect as ec  # noqa: E402


def write(path, rows, mode="w"):
    with open(path, mode, encoding="utf-8") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cc-evcol.")
        self.hub = os.path.join(self.tmp, "hub")
        os.makedirs(self.hub)
        self.env = dict(os.environ)
        os.environ.update({"LRM_HUB_DIR": self.hub, "LRM_EVENTS": os.path.join(self.tmp, "events.jsonl"),
                           "BOARD_INCIDENTS": os.path.join(self.tmp, "incidents.jsonl"),
                           "LRM_TRANSCRIPT_DIRS": os.path.join(self.tmp, "none"),
                           "LRM_CODEX_SESSIONS": os.path.join(self.tmp, "none")})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.hub, name)

    def ledger(self):
        return ec.read_events()


class TimeAndKey(Base):
    def test_time_forms(self):
        self.assertEqual(ec.to_epoch(1796123241), 1796123241)
        self.assertEqual(ec.to_epoch(1796015741.09978), 1796015741)
        self.assertEqual(ec.to_epoch(1796015741099), 1796015741)
        self.assertEqual(ec.to_epoch("2026-12-01T03:00:41+00:00"), ec.to_epoch("2026-12-01T12:00:41+09:00"))
        self.assertEqual(ec.to_epoch("2026-12-01T03:00:41Z"), ec.to_epoch("2026-12-01T03:00:41+00:00"))
        self.assertGreater(ec.to_epoch("2026-11-30T10:50:46"), 0)  # 시간대 없음 = 지역 시각
        self.assertEqual(ec.to_epoch("어제"), 0)
        self.assertEqual(ec.to_epoch(None), 0)

    def test_task_key_order(self):
        self.assertEqual(ec.task_key("x", branch="sprint-20261123/fix-LRM-999-null"), "LRM-999")
        self.assertEqual(ec.task_key("[LRM-1031] feat"), "LRM-1031")
        self.assertEqual(ec.task_key("coord-feat-lrm-673-hub"), "LRM-673")
        self.assertEqual(ec.task_key("본문", card="lrm-me9j.7"), "lrm-me9j.7")
        self.assertEqual(ec.task_key("카드 lrm-yda3.3 진행"), "lrm-yda3.3")
        self.assertEqual(ec.task_key("없음", branch="feat/foo"), "feat/foo")
        self.assertEqual(ec.task_key(""), "")


class Collect(Base):
    def seed(self):
        write(self.p("hub-reports.jsonl"), [
            {"id": "r1", "at": 1796119360, "hub": "h1", "task": "없음", "kind": "decide", "text": "고를 것\n배경",
             "decision_id": "D-X1", "card": "lrm-me9j.7"}])
        write(self.p("user-approvals.jsonl"), [
            {"kind": "merge", "text": "병합 승인", "ts": 1796119460, "session_id": "s1", "repo": "o/r", "branch": "fix/LRM-9-a"},
            "{깨진 줄"])
        write(self.p("gh-events.jsonl"), [
            {"kind": "pr_merged", "repo": "o/r", "pr": 5, "title": "[LRM-9] x", "branch": "fix/LRM-9-a",
             "ts": "2026-12-01T11:15:30+09:00", "url": "u5"}])
        write(self.p("tasks.jsonl"), [
            {"id": "T1", "text": "작업 (LRM-7)", "hub": "h", "history": [
                {"at": "2026-11-16T11:54:49+09:00", "state": "진행"}]}])
        write(os.environ["BOARD_INCIDENTS"], [
            {"at": "2026-12-01T09:49:27+00:00", "kind": "merge_reject", "cause": "범위 밖", "card": "lrm-yda3.3",
             "branch": "sprint/chore-LRM-1033-a"}])

    def test_normalize_and_shape(self):
        self.seed()
        res = ec.collect()
        self.assertEqual(res["added"], 5)
        self.assertEqual(res["bad"], {"user_approvals": 1})
        by = {e["kind"]: e for e in self.ledger()}
        self.assertEqual(set(by), {"report.decide", "user.approval", "gh.pr_merged", "task.state", "incident.merge_reject"})
        for e in by.values():
            self.assertEqual(set(e) >= {"id", "src", "at", "kind", "task", "hub", "actor", "ref", "data"}, True)
            self.assertIsInstance(e["at"], int)
            self.assertIn(e["actor"], ("user", "ai", "bot"))
        self.assertEqual(by["report.decide"]["task"], "lrm-me9j.7")
        self.assertEqual(by["user.approval"]["data"]["approval"], "merge")
        self.assertEqual(by["user.approval"]["actor"], "user")
        self.assertEqual(by["gh.pr_merged"]["task"], "LRM-9")
        self.assertEqual(by["task.state"]["task"], "LRM-7")
        self.assertEqual(by["incident.merge_reject"]["task"], "LRM-1033")
        ats = [e["at"] for e in self.ledger()]
        self.assertEqual(ats, sorted(ats))

    def test_incremental_no_duplicates(self):
        self.seed()
        ec.collect()
        self.assertEqual(ec.collect()["added"], 0)
        write(self.p("gh-events.jsonl"), [{"kind": "ci_done", "result": "failure", "branch": "fix/LRM-9-a", "ts": 1796120000}], "a")
        # 장부는 통째로 다시 씀: 기존 이력 + 새 상태
        write(self.p("tasks.jsonl"), [
            {"id": "T1", "text": "작업 (LRM-7)", "hub": "h", "history": [
                {"at": "2026-11-16T11:54:49+09:00", "state": "진행"}, {"at": "2026-11-16T13:00:00+09:00", "state": "완료"}]}])
        res = ec.collect()
        self.assertEqual(res["by_source"]["gh_events"], 1)
        self.assertEqual(res["by_source"]["tasks"], 1)
        self.assertEqual(len(self.ledger()), 7)
        self.assertEqual(len({e["id"] for e in self.ledger()}), 7)

    def test_partial_line_waits(self):
        with open(self.p("gh-events.jsonl"), "w") as f:
            f.write('{"kind":"pr_opened","ts":1796120000,"branch":"LRM-1"}\n{"kind":"pr_op')
        self.assertEqual(ec.collect()["by_source"]["gh_events"], 1)
        with open(self.p("gh-events.jsonl"), "a") as f:
            f.write('ened","ts":1796120001,"branch":"LRM-2"}\n')
        self.assertEqual(ec.collect()["by_source"]["gh_events"], 1)
        self.assertEqual([e["task"] for e in self.ledger()], ["LRM-1", "LRM-2"])

    def test_rewritten_file_rereads_without_dup(self):
        write(self.p("alert-dedup.jsonl"), [{"at": 1, "action": "sent", "key": "a"}, {"at": 2, "action": "sent", "key": "b"}])
        ec.collect()
        write(self.p("alert-dedup.jsonl"), [{"at": 2, "action": "sent", "key": "b"}])  # 앞을 잘라 낸 파일
        res = ec.collect()
        self.assertIn("alert_dedup", res["reread"])
        self.assertEqual(res["added"], 0)

    def test_crash_after_append_before_cursor(self):
        self.seed()
        ec.collect()
        cur = ec.load_cursor()
        write(self.p("gh-events.jsonl"), [{"kind": "ci_done", "ts": 1796120000, "branch": "LRM-3"}], "a")
        ec.collect()
        ec.save_cursor(cur)  # 커서 저장 전에 멈춘 상황 재현
        self.assertEqual(ec.collect()["added"], 0)
        self.assertEqual(len(self.ledger()), 6)

    def test_broken_source_does_not_stop_others(self):
        self.seed()
        orig = ec.SOURCES["user_approvals"]

        def broken(_):
            raise RuntimeError("망가짐")
        ec.SOURCES["user_approvals"] = (orig[0], broken, "append")
        try:
            res = ec.collect()
        finally:
            ec.SOURCES["user_approvals"] = orig
        self.assertIn("user_approvals", res["errors"])
        self.assertEqual(res["added"], 4)
        self.assertEqual(ec.collect()["by_source"]["user_approvals"], 1)  # 커서를 넘기지 않아 고친 뒤 다시 읽음

    def test_missing_source_is_quiet(self):
        res = ec.collect()
        self.assertEqual(res["added"], 0)
        self.assertEqual(res["errors"], {})
        self.assertIn("hub_reports", res["missing"])

    def test_dry_run_writes_nothing(self):
        self.seed()
        self.assertEqual(ec.collect(dry=True)["added"], 5)
        self.assertFalse(os.path.exists(os.environ["LRM_EVENTS"]))

    def test_cli(self):
        self.seed()
        self.assertEqual(ec.main(["--only", "nope"]), 2)
        self.assertEqual(ec.main(["--only", "gh_events", "--json"]), 0)
        self.assertEqual([e["src"] for e in self.ledger()], ["gh_events"])


if __name__ == "__main__":
    unittest.main()
