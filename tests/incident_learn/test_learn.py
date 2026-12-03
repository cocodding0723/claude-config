"""incident_learn 시험: 임시 규칙 표·사건 기록·가짜 bd·가짜 hub_report 만 씀."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(ROOT, "hubs", "scripts", "incident_learn.py")
NOW = 1_800_000_000


class LearnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = self.tmp.name
        self.inc = os.path.join(d, "incidents.jsonl")
        os.makedirs(os.path.join(d, "board"))
        with open(os.path.join(ROOT, "hubs", "incident_learn.tsv"), encoding="utf-8") as f:
            rows = [l.rstrip("\n").split("\t") for l in f if l.strip() and not l.startswith("#")]
        over = {"incidents": self.inc, "unity_logs": os.path.join(d, "none.log"), "hook_stats": "off",
                "state": os.path.join(d, "state.json"), "board_dir": os.path.join(d, "board")}
        with open(os.path.join(d, "policy.tsv"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(f"{r[0]}\t{over.get(r[0], r[1])}\n")
        self.bdlog, self.replog = os.path.join(d, "bd.log"), os.path.join(d, "rep.log")
        for name, body in (("bd", 'import sys,json;open(sys.argv[0]+".log","a").write(json.dumps(sys.argv[1:])+"\\n");'
                                  'print("[]" if sys.argv[1]=="list" else json.dumps({"id":"lrm-x1"}))'),
                           ("rep", 'import sys,json;open(sys.argv[0]+".log","a").write(json.dumps(sys.argv[1:],ensure_ascii=False)+"\\n")')):
            with open(os.path.join(d, name), "w") as f:
                f.write(f"#!{sys.executable}\n{body}\n")
            os.chmod(os.path.join(d, name), 0o755)
        self.env = {**os.environ, "LRM_INCIDENT_LEARN_POLICY": os.path.join(d, "policy.tsv"), "BOARD_BD": os.path.join(d, "bd"),
                    "LRM_HUB_REPORT": os.path.join(d, "rep"), "LRM_INCIDENT_LEARN_NOW": str(NOW)}

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, cause, n, ago=3600, **extra):
        with open(self.inc, "a", encoding="utf-8") as f:
            for i in range(n):
                at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(NOW - ago - i))
                f.write(json.dumps({"at": at, "kind": "k", "cause": f"{cause} {i}", **extra}, ensure_ascii=False) + "\n")

    def run_learn(self, *a):
        return subprocess.run([sys.executable, SCRIPT, "--json", *a], capture_output=True, text=True, env=self.env)

    def lines(self, p):
        return open(p).read().splitlines() if os.path.exists(p) else []

    def test_repeated_cause_numbers_folded_and_proposed(self):
        self.add("증거 불합격 #", 4)
        self.add("드문 일", 2)
        out = json.loads(self.run_learn().stdout)
        self.assertEqual([g["count"] for g in out["candidates"]], [4])
        self.assertEqual(len(self.lines(self.bdlog)), 2)  # 찾기 + 만들기
        self.assertIn("decide", self.lines(self.replog)[0])

    def test_commit_hashes_folded(self):
        with open(self.inc, "a", encoding="utf-8") as f:
            for h in ("a1b2c3d4", "0f9e8d7c", "deadbeef"):
                f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(NOW - 60)), "kind": "k",
                                    "cause": f"git merge 로 들어감({h})"}) + "\n")
        self.assertEqual([g["count"] for g in json.loads(self.run_learn("--dry-run").stdout)["candidates"]], [3])

    def test_test_records_and_stale_causes_ignored(self):
        self.add("fake: slack 전송 실패", 5)
        self.add("상태 파일 오류", 5, state=tempfile.gettempdir() + "/x/state.json")
        self.add("이미 고친 문제", 5, ago=3 * 86400)
        self.assertEqual(json.loads(self.run_learn("--dry-run").stdout)["candidates"], [])

    def test_same_candidate_not_reproposed_until_doubled(self):
        self.add("반복", 4)
        self.run_learn()
        self.add("반복", 3, ago=60)
        self.run_learn()
        self.assertEqual(len(self.lines(self.replog)), 1)
        self.add("반복", 2, ago=30)
        self.run_learn()
        self.assertEqual(len(self.lines(self.replog)), 2)

    def test_dry_run_writes_nothing(self):
        self.add("반복", 4)
        self.run_learn("--dry-run")
        self.assertEqual(self.lines(self.bdlog) + self.lines(self.replog), [])


if __name__ == "__main__":
    unittest.main()
