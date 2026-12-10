"""item_sweep 시험: 판정은 항목 dict 로 직접, CLI 는 가짜 orca 로."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "hubs", "scripts")
sys.path.insert(0, SCRIPTS)
import item_sweep as sw  # noqa: E402

NOW = 1_000_000.0


def it(num, status="waiting", wait="", links=(), hours_ago=1):
    return {"_bot": "b", "number": num, "status": status, "title": f"t{num}", "wait": {"text": wait} if wait else None,
            "links": list(links), "lastActivityAt": (NOW - hours_ago * 3600) * 1000}


def pr(n, state):
    return {"kind": "pr", "ref": f"o/r#{n}", "pr": {"number": n, "state": state}}


class CheckTest(unittest.TestCase):
    def test_pr_done_only_when_all_linked_prs_finished(self):
        f = sw.check([it(1, links=[pr(5, "merged")]), it(2, links=[pr(6, "merged"), pr(7, "open")]), it(3)], set(), NOW)
        self.assertEqual([r["number"] for r in f["pr_done"]], [1])

    def test_waker_alive_from_reason_or_link(self):
        rows = [it(1, wait="깨울: ctx_aaaaaaaa"), it(2, links=[{"kind": "dispatch", "ref": "dispatch:ctx_bbbbbbbb"}]),
                it(3, wait="깨울: ctx_cccccccc"), it(4, status="in_progress")]
        f = sw.check(rows, {"ctx_aaaaaaaa", "ctx_bbbbbbbb"}, NOW)
        self.assertEqual([r["number"] for r in f["no_waker"]], [3])  # in_progress 는 대상 아님

    def test_stale_grouped_by_reason(self):
        rows = [it(1, wait="PR #9 병합 대기", hours_ago=30), it(2, wait="PR #9 병합 대기", hours_ago=40), it(3, hours_ago=2)]
        f = sw.check(rows, set(), NOW)
        self.assertEqual([r["number"] for r in f["stale"]], [1, 2])
        self.assertIn("- PR #9 병합 대기: b #1(30h), b #2(40h)", sw.render(f, []))

    def test_approval_item_goes_to_auto_done(self):
        a = {**it(1, links=[pr(5, "merged")]), "title": "PR #5 병합 승인"}
        b = {**it(2), "title": "o/r PR #6 검토 시작(ready) 승인"}  # 링크 없음 → 제목 번호로 조회
        c = {**it(3), "title": "PR #8 병합 승인"}
        state = lambda repo, n: {"6": "merged", "8": "open"}[n]
        f = sw.check([a, b, c, it(4, links=[pr(9, "closed")])], set(), NOW, state=state)
        self.assertEqual([(r["number"], r["pr"]) for r in f["approval_done"]], [(1, 5), (2, 6)])
        self.assertEqual([r["number"] for r in f["pr_done"]], [4])
        self.assertEqual(sw.title_prs(b, lambda repo, n: repo), [{"number": 6, "state": None}])


FAKE = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
open(os.environ["LOG"], "a").write(" ".join(a) + "\n")
def ok(r): print(json.dumps({"ok": True, "result": r})); sys.exit(0)
if a[:2] == ["bot", "list"]: ok({"bots": [{"name": "b"}]})
if a[:3] == ["bot", "item", "list"]:
    ok({"items": [{"number": 7, "status": "waiting", "title": "x", "wait": {"text": "깨울: ctx_dead0000"}, "lastActivityAt": 1000,
                   "links": [{"kind": "pr", "pr": {"number": 5, "state": "merged"}}]},
                  {"number": 8, "status": "in_progress", "title": "PR #6 병합 승인", "lastActivityAt": 1000,
                   "links": [{"kind": "pr", "pr": {"number": 6, "state": "merged"}}]}]})
if a[:2] == ["orchestration", "worker-list"]: ok({"workers": []})
if a[:2] == ["terminal", "list"]: ok({"terminals": []})
if a[:2] == ["automations", "list"]: ok({"automations": []})
ok({})
'''


class CliTest(unittest.TestCase):
    def test_apply_wakes_waiting_item_and_exit_3(self):
        with tempfile.TemporaryDirectory() as d:
            fake, log = os.path.join(d, "orca"), os.path.join(d, "log")
            with open(fake, "w") as f:
                f.write(FAKE)
            os.chmod(fake, 0o755)
            env = {**os.environ, "ORCA_BIN": fake, "LOG": log, "ITEM_SWEEP_NOW": str(NOW)}
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "item_sweep.py"), "--apply", "--json"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 3, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual([len(out[k]) for k in ("approval_done", "pr_done", "no_waker", "stale")], [1, 1, 1, 1])
            with open(log) as f:
                lines = f.read().splitlines()
            self.assertTrue(any(l.startswith("bot item set 7 --status in-progress") for l in lines))
            self.assertIn("bot item done 8 --note PR #6 병합 확인 --json", lines)


if __name__ == "__main__":
    unittest.main()
