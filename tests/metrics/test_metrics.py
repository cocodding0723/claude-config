"""metrics.py 검증. 원장은 임시 파일에 직접 쓴 이벤트."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import metrics  # noqa: E402

T0 = 1796000000
H = 3600


def e(at, kind, task="", actor="bot", **data):
    return {"id": f"{kind}:{at}:{task}", "src": "t", "at": at, "kind": kind, "task": task, "hub": "", "actor": actor, "ref": "", "data": data}


def sample():
    return [
        # LRM-1: AI 작업, 재작업 없이 병합
        e(T0, "report.done", "LRM-1", "ai"), e(T0 + H, "gh.pr_merged", "LRM-1"),
        # LRM-2: CI 실패 1 + 병합 거부 1 뒤 병합, 병합 뒤 실패는 안 셈
        e(T0, "task.state", "LRM-2", "ai", state="진행"), e(T0 + 10, "gh.ci_done", "LRM-2", result="failure", workflow="PR Test"),
        e(T0 + 20, "incident.merge_reject", "LRM-2", cause="범위 밖 파일 2개: a"), e(T0 + 2 * H, "gh.pr_merged", "LRM-2"),
        e(T0 + 3 * H, "gh.ci_done", "LRM-2", result="failure", workflow="PR Test"),
        # LRM-3: 사람 PR(AI 이벤트 없음) → 제외
        e(T0, "gh.pr_merged", "LRM-3"),
        # 결정 카드: 보고 → 답 10분·답 60분·미답
        e(T0, "report.decide", "LRM-1", "ai", decision_id="D-RDY12"), e(T0 + 600, "decision.answer", actor="user", decision_id="D-RDY12", pick=1),
        e(T0, "slack.sent", decision_id="D-PLANLRMX1"), e(T0 + 3600, "decision.answer", actor="user", decision_id="D-PLANLRMX1", pick=2),
        e(T0 + 5, "report.decide", decision_id="D-RDY13"),
        e(T0 + 50, "user.approval", actor="user"),
        # 토큰
        e(T0, "tokens", "LRM-1", "ai", input=10, output=5, cache_read=100, cache_write=0, cost_usd=None),
        e(T0, "tokens", "LRM-2", "ai", input=1, output=1, cache_read=0, cache_write=0, cost_usd=None),
        e(T0, "tokens", "", "ai", input=4, output=0, cache_read=0, cache_write=0, cost_usd=None),
        e(T0, "hook.deny", "LRM-2", tool="Bash", reason="git reset"),
        # 기간 밖
        e(T0 - 30 * 86400, "incident.revert", "LRM-1"),
    ]


class Metrics(unittest.TestCase):
    def setUp(self):
        self.m = metrics.compute(sample(), T0 - 86400, T0 + 86400)

    def test_first_pass_and_rework(self):
        fp, rw = self.m["first_pass"], self.m["rework"]
        self.assertEqual((fp["merged"], fp["passed"], fp["value"]), (2, 1, 50.0))
        self.assertIn("변경 요청", fp["note"])
        self.assertEqual(rw["value"], 1.0)
        self.assertEqual(rw["top"], [{"task": "LRM-2", "count": 2}])

    def test_human(self):
        h = self.m["human"]
        self.assertEqual((h["cards"], h["answered"], h["unanswered"], h["approvals"]), (3, 2, 1, 1))
        self.assertEqual(h["pick1_pct"], 50.0)
        self.assertEqual({t["type"]: t["p50_min"] for t in h["by_type"]}, {"D-RDY": 10.0, "D-PLAN": 60.0})
        self.assertEqual(h["by_type"][0]["type"], "D-PLAN")
        self.assertEqual(h["wait_p90_min"], 60.0)

    def test_tokens(self):
        t = self.m["tokens"]
        self.assertEqual((t["tasks"], t["total"], t["total_without_cache_read"]), (2, 121, 21))
        self.assertEqual(t["unassigned_pct"], round(100 * 4 / 121, 1))
        self.assertIsNone(t["cost_usd"])
        self.assertEqual(t["top"][0]["task"], "LRM-1")

    def test_failures(self):
        f = self.m["failures"]
        self.assertEqual(f["groups"], {"incident": 1, "hook_deny": 1, "ci_failure": 2})
        self.assertEqual(f["merge_reject_causes"][0]["key"], "범위 밖 파일 N개")

    def test_unmeasurable_with_reason(self):
        m = metrics.compute([e(T0, "alert.sent")], T0 - 10, T0 + 10)
        for k in metrics.NAMES:
            self.assertEqual(m[k]["status"], "unmeasurable", k)
            self.assertTrue(m[k]["reason"])
        self.assertIn("측정 불가", metrics.text_report(m))

    def test_percentile(self):
        self.assertEqual(metrics.pct([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90), 9)
        self.assertEqual(metrics.pct([5], 50), 5)
        self.assertIsNone(metrics.pct([], 50))
        self.assertEqual(metrics.decision_type("D-JSTLRM717"), "D-JST")
        self.assertEqual(metrics.decision_type("D-MRG20261201"), "D-MRG")
        self.assertEqual(metrics.decision_type("x"), "기타")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cc-metrics.")
        self.env = dict(os.environ)
        os.environ["LRM_EVENTS"] = os.path.join(self.tmp, "ev.jsonl")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cli(self):
        self.assertEqual(metrics.main(["--days", "0"]), 2)
        self.assertEqual(metrics.main(["--until", "어제"]), 2)
        self.assertEqual(metrics.main([]), 1)  # 원장 없음
        with open(os.environ["LRM_EVENTS"], "w") as f:
            f.write("".join(json.dumps(x) + "\n" for x in sample()) + "{깨진\n")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = metrics.main(["--days", "2", "--until", str(T0 + 86400), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["first_pass"]["value"], 50.0)
        out = io.StringIO()
        with redirect_stdout(out):
            metrics.main(["--days", "2", "--until", str(T0 + 86400)])
        self.assertIn("① 첫 리뷰 통과율: 50.0%", out.getvalue())


if __name__ == "__main__":
    unittest.main()
