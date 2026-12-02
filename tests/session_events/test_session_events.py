"""session_events.py 검증. 세션 기록·단가 표·원장은 임시 폴더."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import event_collect as ec  # noqa: E402
import session_events  # noqa: E402,F401


def write(path, rows, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def asst(mid, ts, inp, out, cr=0, cw=0, branch="feat/LRM-5-x", model="claude-x"):
    return {"type": "assistant", "timestamp": ts, "cwd": "/w/ws", "gitBranch": branch,
            "message": {"id": mid, "model": model, "usage": {"input_tokens": inp, "output_tokens": out,
                                                             "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}}


def tok(ts, inp, cached, out):
    return {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}}}


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cc-sess.")
        self.env = dict(os.environ)
        self.cl = os.path.join(self.tmp, "claude")
        self.cx = os.path.join(self.tmp, "codex")
        os.makedirs(self.cl)
        os.makedirs(self.cx)
        os.environ.update({"LRM_HUB_DIR": os.path.join(self.tmp, "hub"), "LRM_EVENTS": os.path.join(self.tmp, "ev.jsonl"),
                           "BOARD_INCIDENTS": os.path.join(self.tmp, "inc.jsonl"), "LRM_TRANSCRIPT_DIRS": self.cl,
                           "LRM_CODEX_SESSIONS": self.cx, "LRM_TOKEN_PRICES": os.path.join(self.tmp, "prices.tsv")})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def tokens(self):
        return [e for e in ec.read_events() if e["kind"] == "tokens"]

    def test_claude_dedup_by_message_and_task(self):
        f = os.path.join(self.cl, "p", "s1.jsonl")
        write(f, [asst("m1", "2026-12-01T00:00:00Z", 2, 10, 100, 50), asst("m1", "2026-12-01T00:00:01Z", 2, 10, 100, 50),
                  asst("m2", "2026-12-01T00:01:00Z", 3, 20), asst("m3", "2026-12-01T00:02:00Z", 1, 1, branch="main")])
        res = ec.collect()
        self.assertEqual(res["errors"], {})
        t = {e["task"]: e["data"] for e in self.tokens()}
        self.assertEqual(t["LRM-5"]["input"], 5)
        self.assertEqual(t["LRM-5"]["output"], 30)
        self.assertEqual(t["LRM-5"]["cache_read"], 100)
        self.assertEqual(t["LRM-5"]["agent"], "claude")
        self.assertIsNone(t["LRM-5"]["cost_usd"])  # 단가 없음 → 비용 비움
        self.assertIn("", t)  # main 브랜치·cwd 에 키 없음 → 미배정
        write(f, [asst("m4", "2026-12-01T00:03:00Z", 7, 7)], "a")
        ec.collect()
        self.assertEqual(sum(e["data"]["input"] for e in self.tokens() if e["task"] == "LRM-5"), 12)
        self.assertEqual(ec.collect()["added"], 0)

    def test_prices_give_cost(self):
        with open(os.environ["LRM_TOKEN_PRICES"], "w") as f:
            f.write("# 주석\nclaude-x\t1\t2\t0.5\t3\n잘못된\t줄\n")
        write(os.path.join(self.cl, "s.jsonl"), [asst("m1", "2026-12-01T00:00:00Z", 1_000_000, 1_000_000, 2_000_000, 0)])
        ec.collect()
        self.assertEqual(self.tokens()[0]["data"]["cost_usd"], 4.0)

    def test_hook_deny_event(self):
        deny = {"type": "user", "timestamp": "2026-12-01T00:00:00Z", "cwd": "/w/coord-lrm-9", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "PreToolUse:Bash hook error: git reset --hard 차단됨. 이유"}]}}
        write(os.path.join(self.cl, "s.jsonl"), [deny])
        ec.collect()
        d = [e for e in ec.read_events() if e["kind"] == "hook.deny"]
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["task"], "LRM-9")
        self.assertEqual(d[0]["data"]["tool"], "Bash")

    def test_codex_cumulative_delta(self):
        f = os.path.join(self.cx, "2026", "rollout-a.jsonl")
        write(f, [{"type": "session_meta", "timestamp": "2026-12-01T00:00:00Z", "payload": {"cwd": "/w/fix-LRM-815-hud"}},
                  {"type": "turn_context", "timestamp": "2026-12-01T00:00:00Z", "payload": {"model": "gpt-x"}},
                  tok("2026-12-01T00:00:01Z", 100, 80, 5), tok("2026-12-01T00:00:02Z", 300, 200, 9)])
        ec.collect()
        write(f, [tok("2026-12-01T00:00:03Z", 400, 250, 10)], "a")
        ec.collect()
        rows = [e for e in self.tokens() if e["src"] == "codex"]
        self.assertEqual({e["task"] for e in rows}, {"LRM-815"})
        self.assertEqual(sum(e["data"]["input"] for e in rows), 150)
        self.assertEqual(sum(e["data"]["cache_read"] for e in rows), 250)
        self.assertEqual(sum(e["data"]["output"] for e in rows), 10)
        self.assertEqual(rows[0]["data"]["model"], "gpt-x")

    def test_registered_in_cli_list(self):
        self.assertIn("sessions", ec.all_sources())
        self.assertIn("codex", ec.all_sources())


if __name__ == "__main__":
    unittest.main()
