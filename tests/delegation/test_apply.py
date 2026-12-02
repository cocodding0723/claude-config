"""위임 적용 시험: Jira 가드·결정 카드 길·작업판 검수 관문·묶음 보고. 위임 기록은 test_delegation 과 같은 방식으로 만듦."""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "board", "lib"))
import test_delegation  # noqa: E402

JIRA = os.path.join(ROOT, "claude", "hooks", "jira-approval-guard.sh")


class ApplyTest(test_delegation.DelegationTest):
    def jira(self, key="ZZZ-1"):
        ev = {"tool_name": "mcp__atlassian__transitionJiraIssue", "tool_input": {"issueIdOrKey": key, "transitionName": "완료"}}
        p = subprocess.run(["bash", JIRA], input=json.dumps(ev), env=self.env, capture_output=True, text=True)
        return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout.strip() else "pass"

    def log(self):
        p = os.path.join(self.hub, "decide-tier.jsonl")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(x) for x in f]

    def test_jira_without_delegation_denied(self):
        self.assertEqual(self.jira(), "deny")

    def test_jira_any_delegation_passes_and_reports(self):
        self.grant("--cond", "any", "ZZZ", "jira", self.until(), "지라 위임")
        self.assertEqual(self.jira(), "pass")
        self.assertEqual(self.jira("OTHER-1"), "deny")
        self.assertEqual([r["kind"] for r in self.log()], ["delegated"])
        self.jira()  # 다시 조회해도 보고 줄은 하나
        self.assertEqual(len(self.log()), 1)

    def test_jira_checks_delegation_not_enough(self):
        self.grant("ZZZ", "jira", self.until(), "x")
        self.assertEqual(self.jira(), "deny")

    def card(self, did):
        return {"decision_id": did, "options": {"1": "반영", "2": "보류"}, "recommended": 2, "reversible": "어려움"}

    def test_sheet_card_delegated_and_digest(self):
        import decide_tier as dt
        self.assertEqual(dt.gate("block", self.card("D-XSHEET1"), "시트 반영", "feat-x", self.hub), "block")
        self.grant("--cond", "any", "feat-x", "sheet", self.until(), "시트 위임")
        self.assertEqual(dt.gate("block", self.card("D-XSHEET1"), "시트 반영", "feat-x", self.hub), "auto D-XSHEET1 1")
        self.assertEqual(dt.gate("block", self.card("D-MRG1"), "병합", "feat-x", self.hub), "block")
        rows = dt.pending_rows(self.hub, 0)
        text = dt.digest_text(rows)
        self.assertIn("위임으로 자동 승인", text)
        self.assertIn("board-delegate --revoke feat-x sheet", text)

    def test_autopilot_card_scope(self):
        import decide_tier as dt
        easy = {"decision_id": "D-RECX1", "options": {"1": "화면 녹화", "2": "GIF"}, "recommended": 2, "reversible": "보통"}
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-x", self.hub), "block")
        self.grant("feat-x", "autopilot", "7d", "자율주행")
        self.grant("*", "away", "1d", "자리 비움")
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-x", self.hub), "auto D-RECX1 2")
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-y", self.hub), "block")  # 다른 프로젝트
        self.assertEqual(dt.gate("block", easy, "범위", "feat-x", self.hub, needs_user=True), "block")
        hard = {**easy, "decision_id": "D-RECX2", "reversible": "어려움"}
        self.assertEqual(dt.gate("block", hard, "삭제", "feat-x", self.hub), "block")
        for did in ("D-REVWX1", "D-RDY1", "D-PR1", "D-MRG1", "D-JSTX1", "D-XSHEET1"):
            self.assertEqual(dt.gate("block", {**easy, "decision_id": did, "reversible": "쉬움"}, "t", "feat-x", self.hub), "block", did)
        self.assertEqual(dt.gate("block", {**easy, "decision_id": "D-PLANX1", "reversible": "어려움"}, "계획", "feat-x", self.hub),
                         "auto D-PLANX1 2")
        text = dt.digest_text(dt.pending_rows(self.hub, 0))
        self.assertIn("자율주행으로 자동 진행(2번 GIF", text)
        self.assertIn("board-delegate --revoke feat-x autopilot", text)

    def sent_card(self, did):
        with open(os.path.join(self.hub, "slack-sent.jsonl"), "a") as f:
            f.write(json.dumps({"at": 1, "ts": "1.1", "form_kind": "decide", "decision_id": did, "options": {"1": "승인"}, "recommended": 1}) + "\n")

    def test_cowork_present_proceeds_with_card(self):
        """자율주행 + 자리에 있음: 카드는 보내고(proceed) 묶음 보고 줄은 없음. 범위 밖은 그대로 block"""
        import decide_tier as dt
        easy = {"decision_id": "D-RECX1", "options": {"1": "화면 녹화", "2": "GIF"}, "recommended": 2, "reversible": "보통"}
        self.grant("feat-x", "autopilot", "7d", "자율주행")
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-x", self.hub), "proceed")
        self.assertEqual(dt.gate("block", {**easy, "decision_id": "D-MRG1"}, "병합", "feat-x", self.hub), "block")
        self.assertEqual(dt.gate("block", easy, "범위", "feat-x", self.hub, needs_user=True), "block")
        self.assertEqual([r["kind"] for r in self.log()], ["proceed"])
        self.grant("--revoke", "*", "away", "복귀")  # 취소 기록만 있으면 자리에 있음
        self.grant("*", "away", "1d", "자리 비움")
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-x", self.hub), "auto D-RECX1 2")
        self.grant("--revoke", "*", "away", "복귀")
        self.assertEqual(dt.gate("block", easy, "녹화 방식", "feat-x", self.hub), "proceed")

    def test_cowork_night_is_away(self):
        import decide_tier as dt
        with open(os.path.join(self.hub, "night-ask.mode"), "w") as f:
            f.write("on\n")
        with open(os.path.join(self.hub, "night_policy.tsv"), "w") as f:
            f.write("window_start\t0\nwindow_end\t24\n")
        self.assertEqual(dt.presence("feat-x", self.hub), dt.AWAY)
        os.environ["LRM_NIGHT_ASK"] = os.path.join(self.hub, "none")
        self.assertEqual(dt.presence("feat-x", self.hub), dt.PRESENT)

    def test_cowork_table_rows(self):
        import decide_tier as dt
        p = os.path.join(self.hub, "t.tsv")
        with open(p, "w") as f:
            f.write("cowork\tpresent\tblock\tx\ncowork\taway\tbogus\tx\n")
        self.assertEqual(dt.load_cowork(p), {"present": "block", "away": "auto"})
        self.assertEqual(dt.load_cowork(""), {"present": "auto", "away": "auto"})

    def test_cowork_board_gate_needs_card_and_hold_blocks(self):
        import board_delegation
        import decide_tier as dt
        self.grant("feat-x", "autopilot", "7d", "자율주행")
        self.assertFalse(board_delegation.autopilot(["feat-x"], "D-PLANC1", "계획", self.hub))  # 카드 전
        self.sent_card("D-PLANC1")
        self.assertTrue(board_delegation.autopilot(["feat-x"], "D-PLANC1", "계획", self.hub))
        dt.hold(self.hub, "D-PLANC1", "1.1")
        self.assertFalse(board_delegation.autopilot(["feat-x"], "D-PLANC1", "계획", self.hub))
        self.assertNotIn("delegated", [r["kind"] for r in self.log()])

    def test_autopilot_board_gates(self):
        import board_delegation
        import board_flow
        epic = {"id": "c1", "labels": ["feature:x"]}
        plan = board_flow.approval(self.hub, epic)
        self.assertFalse(plan("D-PLANC1"))
        self.assertFalse(board_delegation.autopilot(["feat-x"], "D-UNDRC1", "이해", self.hub))
        self.grant("feat-x", "autopilot", "7d", "자율주행")
        self.grant("*", "away", "1d", "자리 비움")
        self.assertTrue(plan("D-PLANC1"))
        self.assertTrue(board_delegation.autopilot(["feat-x"], "D-UNDRC1", "이해", self.hub))
        self.assertFalse(board_delegation.autopilot(["feat-x"], "D-REVWC1", "검수", self.hub))  # 최종 검수는 범위 밖
        self.assertFalse(board_delegation.autopilot(["feat-y"], "D-PLANC2", "계획", self.hub))
        self.assertIn("자율주행으로 자동 진행", __import__("decide_tier").digest_text(__import__("decide_tier").pending_rows(self.hub, 0)))

    def test_review_gate_uses_delegation(self):
        import board_delegation
        self.assertFalse(board_delegation.delegated("review", ["feat-x"], "D-REVW1", "검수", "", self.hub))
        self.grant("--cond", "any", "feat-x", "review", self.until(), "검수 위임")
        self.assertTrue(board_delegation.delegated("review", ["feat-x"], "D-REVW1", "검수", "", self.hub))
        self.grant("feat-y", "review", self.until(), "검사 조건 위임")
        self.assertFalse(board_delegation.delegated("review", ["feat-y"], "D-REVW2", "검수", "/nonexistent", self.hub))


if __name__ == "__main__":
    unittest.main()
