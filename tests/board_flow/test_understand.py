"""이해 확인(board_flow.understand_block·ask_understand) 시험. 12-02 부터 어느 크기도 막지 않음(UNDERSTAND_GATE 빈 값).
관문 장치는 큰 기능을 UNDERSTAND_GATE 에 넣고 봄: 설계 이상에서 막고, 최근 카드의 1번 owner 항목 답만 인정, 대기 중이면 재발행 안 함."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402
import item_fixture as fx  # noqa: E402

DESC = "- 목표: x\n- 확인 방법: y\n- 확인하는 사람: 사용자\n- 작업 종류: 기능\n- 기능 코디네이터 허브: /w/coord-feat-mail-hub"
DID = bf.understand_id("lrm-big")


def epic(size="large", *extra):
    return {"id": "lrm-big", "issue_type": "epic", "title": "우편함", "description": DESC,
            "labels": [bf.FLOW_LABEL, bf.SIZE_HEAD + size, "feature:mail", *extra]}


def write(path, *rows):
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


class NoGate(unittest.TestCase):
    def test_no_size_needs_understand_by_default(self):
        hub = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, hub, True)
        for size in bf.SIZES:
            self.assertFalse(bf.understand_needed(epic(size)), size)
            for target in ("design", "build", "verify"):
                self.assertEqual(bf.understand_block(epic(size), target, hub), "", (size, target))


@mock.patch.object(bf, "UNDERSTAND_GATE", (bf.LARGE,))
class Understand(unittest.TestCase):
    def setUp(self):
        self.hub = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.hub, True)
        open(os.path.join(self.hub, bf.REPORT_NAME), "w").close()
        self._env = {k: os.environ.pop(k, None) for k in (bf.REPORT_ENV, "LRM_REPORT_OUTBOX")}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) for k, v in self._env.items() if v is not None])
        self.cards, self.answers = [], []
        p = mock.patch.object(bf, "item_events", lambda iid: fx.events(self.cards, self.answers))
        p.start()
        self.addCleanup(p.stop)

    def card(self, ts, first=f"{bf.CONFIRM_WORD} => 설계"):
        """ts 는 카드를 올린 순서(작을수록 먼저)"""
        self.cards.append(fx.card(DID, float(ts), f"1={first},2=다시 설명", epic="lrm-big"))
        write(os.path.join(self.hub, bf.OUTBOX_NAME), {"decision_id": DID, "kind": "decide", "card": "lrm-big", "at": float(ts),
                                                       "options": self.cards[-1]["options"]})
        with open(os.path.join(self.hub, "orca-items.json"), "w", encoding="utf-8") as f:
            json.dump({"card:lrm-big": fx.ITEM}, f)

    def answer(self, ts, pick, actor="owner"):
        n = next(i for i, c in enumerate(self.cards) if c["at"] == float(ts))
        self.answers.append(fx.answer(n, str(pick), actor=actor))

    def test_large_blocked_from_design_up(self):
        for target in ("design", "build", "verify"):
            self.assertIn(DID, bf.understand_block(epic(), target, self.hub))
        self.assertEqual(bf.understand_block(epic(), "understand", self.hub), "")

    def test_normal_small_pass(self):
        for size in ("normal", "small"):
            self.assertEqual(bf.understand_block(epic(size), "design", self.hub), "")

    def test_old_flow_pass(self):
        e = epic()
        e["labels"].remove(bf.FLOW_LABEL)
        self.assertEqual(bf.understand_block(e, "design", self.hub), "")

    def test_skip_understand_pass(self):
        self.assertEqual(bf.understand_block(epic("large", "skip:understand"), "design", self.hub), "")

    def test_first_answer_passes(self):
        self.card("1.1")
        self.answer("1.1", 1)
        self.assertEqual(bf.understand_block(epic(), "design", self.hub), "")

    def test_second_answer_blocks(self):
        self.card("1.1")
        self.answer("1.1", 2)
        self.assertTrue(bf.understand_block(epic(), "design", self.hub))

    def test_terminal_answer_blocks(self):
        self.card("1.1")
        self.answer("1.1", 1, actor="bot")
        self.assertTrue(bf.understand_block(epic(), "design", self.hub))

    def test_old_card_answer_blocks(self):
        self.card("1.1")
        self.answer("1.1", 1)
        self.card("2.2")
        self.assertTrue(bf.understand_block(epic(), "design", self.hub))

    def test_ask_posts_card(self):
        calls = []
        r = bf.ask_understand(epic(), self.hub, run=lambda c, **k: calls.append(c) or subprocess.CompletedProcess(c, 0, "", ""))
        self.assertTrue(r["posted"])
        a = {calls[0][i]: calls[0][i + 1] for i in range(len(calls[0]) - 1) if calls[0][i].startswith("--")}
        self.assertEqual((a["--decision-id"], a["--kind"], a["--recommend"]), (DID, "decide", "1"))
        self.assertTrue(a["--options"].startswith(f"1={bf.CONFIRM_WORD} =>"))
        self.assertEqual(a["--text"].split("\n")[0], "우편함" + bf.UNDERSTAND_TAIL)

    def test_pending_not_reposted(self):
        calls = []
        run = lambda c, **k: calls.append(c) or subprocess.CompletedProcess(c, 0, "", "")  # noqa: E731
        self.card("1.1")
        self.assertTrue(bf.ask_understand(epic(), self.hub, run=run)["skipped"])
        write(os.path.join(self.hub, bf.OUTBOX_NAME), {"decision_id": DID, "kind": "decide", "text": "우편함 이해 확인", "at": 9})
        self.assertTrue(bf.ask_understand(epic(), self.hub, run=run)["skipped"])
        self.assertEqual(calls, [])

    def test_in_progress_exempt(self):
        for now in ("design", "build"):
            for target in ("design", "build", "verify"):
                self.assertEqual(bf.understand_block(epic("large", bf.stage(now).label), target, self.hub), "")
        self.assertTrue(bf.understand_block(epic("large", bf.stage("understand").label), "design", self.hub))

    def dedup_run(self, calls):
        """실제 보고 도구처럼 같은 명령(본문)은 내용 해시로 중복 무시(종료 0)"""
        seen = set()

        def run(c, **k):
            h = hashlib.sha1("\0".join(c).encode()).hexdigest()[:12]
            if h in seen:
                return subprocess.CompletedProcess(c, 0, f"{bf.DUPLICATE_MARK}: {h} — 같은 내용이 이미 기록됨\n", "")
            seen.add(h)
            calls.append(c)
            return subprocess.CompletedProcess(c, 0, f"기록: {h}\n", "")
        return run

    def test_repost_after_second_answer(self):
        calls = []
        run = self.dedup_run(calls)
        self.assertTrue(bf.ask_understand(epic(), self.hub, run=run)["posted"])
        self.card("1.1")
        self.answer("1.1", 2)
        r = bf.ask_understand(epic(), self.hub, run=run)
        self.assertTrue(r["posted"], r)
        lines = [c[c.index("--text") + 1].split("\n")[1] for c in calls]
        self.assertEqual(lines, [bf.UNDERSTAND_ROUND.format(n=1), bf.UNDERSTAND_ROUND.format(n=2)])

    def test_duplicate_not_posted(self):
        run = self.dedup_run([])
        bf.ask_understand(epic(), self.hub, run=run)
        r = bf.ask_understand(epic(), self.hub, run=run)
        self.assertFalse(r["posted"])
        self.assertIn(bf.DUPLICATE_MARK, r["skipped"])

    def test_post_failure(self):
        r = bf.ask_understand(epic(), self.hub, run=lambda c, **k: subprocess.CompletedProcess(c, 1, "", "거부"))
        self.assertFalse(r["posted"])
        self.assertIn("거부", r["failed"])

    def test_old_card_answer_not_reposted(self):
        calls = []
        self.card("1.1")
        self.answer("1.1", 1)
        self.card("2.2")
        self.assertTrue(bf.ask_understand(epic(), self.hub, run=self.dedup_run(calls))["skipped"])
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
