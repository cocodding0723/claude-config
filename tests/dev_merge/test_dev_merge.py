"""dev 자동 ready·병합 판정 시험. gh 는 부르지 않고 PR 정보를 직접 넘김."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import dev_merge as dm  # noqa: E402
import pr_guard  # noqa: E402

R = "Basakansoft/LoveRevolutionMaker"
CI = [{"name": "Unity Tests", "conclusion": "SUCCESS"}, {"name": "prepare", "conclusion": "SKIPPED"}]
AI = [{"name": f"Review / {r} / 0", "conclusion": "SUCCESS"} for r in ("correctness", "security", "maintainability")] + \
     [{"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS"}]


def pr(draft=False, base="dev", checks=None, reviews=(), unresolved=0, mergeable="MERGEABLE", status="CLEAN"):
    return {"state": "OPEN", "isDraft": draft, "baseRefName": base, "mergeable": mergeable, "mergeStateStatus": status,
            "statusCheckRollup": CI + AI if checks is None else checks, "latestReviews": list(reviews), "unresolved": unresolved}


class ReadyTest(unittest.TestCase):
    def test_draft_dev_ci_ok_passes_without_ai(self):
        self.assertEqual(dm.why_not_ready(R, 1, pr(draft=True, checks=CI)), "")

    def test_main_base_blocked(self):
        self.assertIn("대상 브랜치", dm.why_not_ready(R, 1, pr(draft=True, base="main")))

    def test_other_repo_blocked(self):
        self.assertIn("대상 브랜치", dm.why_not_ready("o/r", 1, pr(draft=True)))

    def test_ci_fail_blocked(self):
        self.assertIn("CI", dm.why_not_ready(R, 1, pr(draft=True, checks=[{"name": "Unity Tests", "conclusion": "FAILURE"}])))

    def test_unresolved_thread_blocked(self):
        self.assertIn("스레드", dm.why_not_ready(R, 1, pr(draft=True, unresolved=2)))

    def test_fetch_fail_blocked(self):
        self.assertIn("조회 실패", dm.common(R, None))


class MergeTest(unittest.TestCase):
    def why(self, info, flags=("--merge",)):
        return dm.why_not_merge(R, 1, list(flags), info)

    def test_all_ok_passes(self):
        self.assertEqual(self.why(pr()), "")

    def test_squash_blocked(self):
        self.assertIn("--merge", self.why(pr(), ("--squash",)))

    def test_admin_blocked(self):
        self.assertIn("--admin", self.why(pr(), ("--merge", "--admin")))

    def test_ai_partial_blocked(self):
        self.assertIn("AI", self.why(pr(checks=CI + [{"name": "AI Review Gate (2/3)", "conclusion": "SUCCESS"}])))

    def test_ai_missing_blocked(self):
        self.assertIn("AI", self.why(pr(checks=CI)))

    def test_changes_requested_blocked(self):
        self.assertIn("변경 요청", self.why(pr(reviews=[{"state": "CHANGES_REQUESTED"}])))

    def test_not_clean_blocked(self):
        self.assertIn("CLEAN", self.why(pr(status="BLOCKED")))

    def test_draft_blocked(self):
        self.assertIn("draft", self.why(pr(draft=True)))

    def test_release_base_blocked(self):
        self.assertIn("대상 브랜치", self.why(pr(base="release/1.0")))


class GuardTest(unittest.TestCase):
    """pr_guard 연결(12-09): 조건을 채워도 ready·병합은 오너 승인 없이 거부"""
    def run_cmd(self, cmd, info):
        with mock.patch.object(dm, "fetch", return_value=info):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_merge_met_still_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr())[0], "deny")

    def test_merge_unmet_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(unresolved=1))[0], "deny")

    def test_api_merge_denied(self):
        self.assertEqual(self.run_cmd(f"gh api -X PUT repos/{R}/pulls/1/merge", pr())[0], "deny")

    def test_ready_met_still_denied(self):
        with mock.patch.object(pr_guard, "approved", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="x"):
            self.assertEqual(self.run_cmd(f"gh pr ready 1 -R {R}", pr(draft=True, checks=CI))[0], "deny")

    def test_ready_unmet_falls_back(self):
        with mock.patch.object(pr_guard, "approved", return_value=False), \
             mock.patch.object(pr_guard.auto_ready, "why_not", return_value="x"):
            self.assertEqual(self.run_cmd(f"gh pr ready 1 -R {R}", pr(draft=True, unresolved=1))[0], "deny")


class ScopeTest(unittest.TestCase):
    """기능 통합 브랜치 PR 은 board-merge-check --epic 결과로 병합 판정"""
    def run_check(self, rc, epic=("lrm-1", "~/repo")):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "check")
            with open(fake, "w") as f:
                f.write(f"#!/bin/sh\nexit {rc}\n")
            os.chmod(fake, 0o755)
            info = dict(pr(), headRefName="feature/x")
            with mock.patch.dict(os.environ, {"BOARD_MERGE_CHECK": fake}), \
                    mock.patch.object(dm, "feature_epic", return_value=epic):
                return dm.why_not_merge(R, 1, ["--merge"], info)

    def test_in_scope_passes(self):
        self.assertEqual(self.run_check(0), "")

    def test_out_of_scope_blocked(self):
        self.assertIn("범위 밖", self.run_check(4))

    def test_check_error_blocked(self):
        self.assertIn("범위 검사 실패", self.run_check(3))

    def test_not_feature_branch_skips(self):
        self.assertEqual(self.run_check(4, epic=None), "")


class AdminTest(unittest.TestCase):
    """--admin 병합: 이 PR 승인 기록이 있을 때 한 번만 통과, 없으면 거부"""
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.dir})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def run_cmd(self, approvals=None, card=False, num=1554):
        store = mock.Mock()
        store.approvals.return_value = approvals or {}
        with mock.patch.object(pr_guard, "open_store", return_value=store), \
             mock.patch.object(pr_guard, "decided", return_value=card), \
             mock.patch.object(dm, "fetch", return_value=pr(unresolved=1)):
            return pr_guard.check_cmd(f"gh pr merge {num} -R {R} --merge --admin", "/tmp")

    def test_no_approval_denied(self):
        r = self.run_cmd()
        self.assertEqual(r[0], "deny")
        self.assertIn("--admin", r[1])

    def test_card_approval_once(self):
        self.assertIsNone(self.run_cmd(card=True))
        self.assertEqual(self.run_cmd(card=True)[0], "deny")  # 소모 뒤 재사용 거부

    def test_other_pr_approval_denied(self):
        import time
        self.assertEqual(self.run_cmd({f"pr:{R}#9": {"at": int(time.time())}}, num=1554)[0], "deny")

    def test_pr_approval_ttl(self):
        import time
        self.assertIsNone(self.run_cmd({f"pr:{R}#1554": {"at": int(time.time())}}))
        self.assertEqual(self.run_cmd({f"pr:{R}#1554": {"at": int(time.time()) - 1}})[0], "deny")
        self.assertEqual(self.run_cmd({f"pr:{R}#1554": {"at": int(time.time()) - 25 * 3600}}, num=1555)[0], "deny")


if __name__ == "__main__":
    unittest.main()
