"""봇 항목 승인 병합 판정 시험. orca 는 부르지 않고 항목 JSON 을 직접 넘김."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import bot_merge  # noqa: E402
import pr_guard  # noqa: E402

BOT = {"kind": "bot", "botId": "b1"}
OWNER = {"kind": "owner"}


def item(answer="7건 모두 병합", by=OWNER, title="PR 병합 승인(#1504·#1499)", working=True):
    links = [{"kind": "dispatch", "ref": "ctx_1", "state": "working" if working else "done"}]
    ev = [{"kind": "commented", "actor": BOT, "data": {"text": "병합할까요?"}}]
    if answer:
        ev.append({"kind": "commented", "actor": by, "data": {"text": answer}})
    return {"item": {"owner": {"botId": "b1"}, "title": title, "description": None, "links": links}, "events": ev}


class WhyNotTest(unittest.TestCase):
    def why(self, it, pr="1504", cwd="/tmp"):
        return bot_merge.why_not("33", pr, cwd, item=it)

    def test_owner_answer_allows(self):
        self.assertIsNone(self.why(item()))
        self.assertIsNone(self.why(item(answer="병합")))

    def test_bot_comment_is_not_approval(self):
        self.assertIsNotNone(self.why(item(answer="7건 모두 병합", by=BOT)))

    def test_refusals(self):
        for a in ("보류", "하나씩 확인 후", "그대로 두고 일반 터미널에서 직접 병합", "봇 항목에 승인 기록이 있을 때만 봇 병합 허용(새 규칙)", None):
            self.assertIsNotNone(self.why(item(answer=a)), a)

    def test_pr_must_be_in_item(self):
        self.assertIsNotNone(self.why(item(), pr="150"))
        self.assertIsNotNone(self.why(item(), pr="9999"))

    def test_session(self):
        self.assertIsNotNone(self.why(item(working=False), cwd="/tmp"))
        bots = os.path.join(bot_merge.BOTS_DIR, "x")
        with mock.patch("os.path.realpath", side_effect=lambda p: p):
            self.assertIsNone(self.why(item(working=False), cwd=bots))

    def test_unreadable_or_not_bot(self):
        with mock.patch.object(bot_merge, "load", return_value=None):
            self.assertIsNotNone(bot_merge.why_not("33", "1504", "/tmp"))
        it = item(); it["item"]["owner"] = None
        self.assertIsNotNone(self.why(it))


class GuardTest(unittest.TestCase):
    def run_cmd(self, cmd, it=None):
        with mock.patch.object(bot_merge, "load", return_value=it or item()), \
             mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(bot_merge, "_orca_json", return_value=None), \
             mock.patch.dict(os.environ, {"ORCA_BOT_ITEM": ""}):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_marker_required(self):
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r --merge")[0], "deny")

    def test_marker_allows(self):
        self.assertIsNone(self.run_cmd("ORCA_BOT_ITEM=33 gh pr merge 1504 -R o/r --merge"))
        self.assertIsNone(self.run_cmd("ORCA_BOT_ITEM=33 gh pr merge https://github.com/o/r/pull/1499 --merge"))

    def test_marker_wrong_pr_or_branch(self):
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh pr merge 77 -R o/r")[0], "deny")
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh pr merge feat-1504 -R o/r")[0], "deny")

    def test_api_merge_still_denied(self):
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh api -X PUT repos/o/r/pulls/1504/merge")[0], "deny")


class ReadyTest(unittest.TestCase):
    """gh pr ready 도 ORCA_BOT_ITEM 항목의 owner 승인으로 통과(12-03)"""

    def run_cmd(self, cmd, it=None):
        with mock.patch.object(bot_merge, "load", return_value=it or item()), \
             mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard, "approved", return_value=False), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="화면 변경"), \
             mock.patch.object(pr_guard.areq, "auto_grant", return_value=False), \
             mock.patch.object(pr_guard, "ask_human", return_value="카드"), \
             mock.patch.object(bot_merge, "_orca_json", return_value=None), \
             mock.patch.dict(os.environ, {"ORCA_BOT_ITEM": ""}):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_marker_required(self):
        self.assertEqual(self.run_cmd("gh pr ready 1504 -R o/r")[0], "deny")

    def test_owner_answer_allows(self):
        for a in ("7건 모두 병합", "승인", "ready"):
            self.assertIsNone(self.run_cmd("ORCA_BOT_ITEM=33 gh pr ready 1504 -R o/r", item(answer=a)), a)

    def test_refusal_or_bot_or_wrong_pr(self):
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh pr ready 1504 -R o/r", item(answer="거절"))[0], "deny")
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh pr ready 1504 -R o/r", item(answer="승인", by=BOT))[0], "deny")
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33 gh pr ready 77 -R o/r")[0], "deny")

    def test_separate_marker_segment(self):
        """12-10 재현: 'ORCA_BOT_ITEM=33; gh pr ready …' 도 근거 항목으로 봄"""
        self.assertIsNone(self.run_cmd("ORCA_BOT_ITEM=33; gh pr ready 1504 -R o/r", item(answer="승인 병합")))
        self.assertIsNone(self.run_cmd("export ORCA_BOT_ITEM=33 && gh pr ready 1504 -R o/r", item(answer="승인 병합")))
        self.assertEqual(self.run_cmd("ORCA_BOT_ITEM=33; gh pr ready 1504 -R o/r", item(answer="보류"))[0], "deny")

    def test_merge_needs_merge_word(self):
        self.assertEqual(GuardTest.run_cmd(self, "ORCA_BOT_ITEM=33 gh pr merge 1504 -R o/r", item(answer="승인"))[0], "deny")


def linked(answer="병합", repo="o/r", pr=1504):
    it = item(answer=answer)
    it["item"]["links"] = [{"kind": "pr", "ref": f"{repo}#{pr}"}]
    return it


class LinkedApprovalTest(unittest.TestCase):
    """승인 한 번(12-07): ORCA_BOT_ITEM 없이도 그 PR 을 링크한 봇 항목의 owner 답으로 통과"""

    def run_cmd(self, cmd, it, listed=True):
        def orca(args):
            if args[:2] == ["bot", "list"]:
                return {"bots": [{"name": "b"}]}
            return {"items": [{"number": 33}] if listed else []}
        with mock.patch.object(bot_merge, "load", return_value=it), \
             mock.patch.object(bot_merge, "_orca_json", side_effect=orca), \
             mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard, "approved", return_value=False), \
             mock.patch.object(pr_guard, "decided", return_value=False), \
             mock.patch.object(pr_guard, "ask_human", return_value="카드"), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="화면 변경"), \
             mock.patch.object(pr_guard.areq, "auto_grant", return_value=False), \
             mock.patch.object(pr_guard, "said", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_BOT_ITEM": ""}):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_dispatch_pr_or_url_counts(self):
        """12-10 항목 210: PR 이 작업자 링크의 pr 칸에만 있거나 본문에 PR 주소로만 있어도 그 PR 을 가리킴"""
        nested = item(answer="승인 병합")
        nested["item"]["links"] = [{"kind": "dispatch", "ref": "ctx_1", "state": "completed", "pr": {"ref": "o/r#1504"}}]
        self.assertIsNone(self.run_cmd("gh pr ready 1504 -R o/r", nested))
        self.assertIsNone(self.run_cmd("gh pr merge 1504 -R o/r", nested))
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R x/y", nested)[0], "deny")
        url = item(answer="병합"); url["item"]["links"] = []; url["item"]["description"] = "https://github.com/o/r/pull/1504"
        self.assertIsNone(self.run_cmd("gh pr merge 1504 -R o/r", url))
        self.assertEqual(self.run_cmd("gh pr merge 150 -R o/r", url)[0], "deny")

    def test_owner_merge_answer_passes_merge_and_ready(self):
        self.assertIsNone(self.run_cmd("gh pr merge 1504 -R o/r --merge", linked()))
        self.assertIsNone(self.run_cmd("gh pr ready 1504 -R o/r", linked()))

    def test_ready_answer_does_not_pass_merge(self):
        self.assertIsNone(self.run_cmd("gh pr ready 1504 -R o/r", linked("ready")))
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", linked("ready"))[0], "deny")

    def test_out_of_scope_denied(self):
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", linked(pr=1499))[0], "deny")  # 다른 PR 링크
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", linked(repo="x/y"))[0], "deny")  # 다른 저장소
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", item())[0], "deny")  # 글자 언급만
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", linked("보류"))[0], "deny")
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", linked(), listed=False)[0], "deny")
        bot = linked(); bot["events"][-1]["actor"] = BOT
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", bot)[0], "deny")


class SaidTest(unittest.TestCase):
    """12-10: 대화의 사람 직접 지시(prompt_approval)로 ready·병합 통과, 승인 통과 뒤 거부 횟수 초기화"""

    def run_cmd(self, cmd, kinds):
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.object(pr_guard, "approved", return_value=False), \
             mock.patch.object(pr_guard, "decided", return_value=False), \
             mock.patch.object(pr_guard, "ask_human", return_value="카드"), \
             mock.patch.object(pr_guard.dev_merge, "covers", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="화면 변경"), \
             mock.patch.object(pr_guard.areq, "auto_grant", return_value=False), \
             mock.patch.object(bot_merge, "_orca_json", return_value=None), \
             mock.patch.object(pr_guard.ua, "find", side_effect=lambda ev, k, num="": "prompt:x" if k in kinds else ""), \
             mock.patch.object(pr_guard.deny_hint, "reset") as reset, \
             mock.patch.dict(os.environ, {"ORCA_BOT_ITEM": ""}):
            return pr_guard.check_cmd(cmd, "/tmp"), reset.called

    def test_merge_word_passes_both(self):
        self.assertEqual(self.run_cmd("gh pr ready 1504 -R o/r", {"ready", "merge"}), (None, True))
        self.assertEqual(self.run_cmd("gh pr merge 1504 -R o/r", {"ready", "merge"}), (None, True))

    def test_ready_only_does_not_merge(self):
        self.assertEqual(self.run_cmd("gh pr ready 1504 -R o/r", {"ready"}), (None, True))
        res, reset = self.run_cmd("gh pr merge 1504 -R o/r", {"ready"})
        self.assertEqual((res[0], reset), ("deny", False))

    def test_unreadable_transcript_falls_back_to_card(self):
        with mock.patch.object(pr_guard, "prompt_ok", side_effect=pr_guard.Unknown("x")):
            self.assertEqual(self.run_cmd("gh pr ready 1504 -R o/r", set())[0][0], "deny")


if __name__ == "__main__":
    unittest.main()
