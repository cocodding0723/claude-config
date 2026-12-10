"""ready·병합 기계 조건 판정 시험. gh 는 부르지 않고 PR 정보를 직접 넘김."""
import os
import sys
import tempfile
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


HEAD = "a" * 40
HUB = tempfile.mkdtemp(prefix="dm-hub.")


def setUpModule():
    """ready 증거(정적 분석·로컬 검증) 기록을 PR 1·7 머리 커밋에 깔아 둠"""
    os.environ["LRM_HUB_DIR"] = HUB
    os.makedirs(os.path.join(HUB, "ci-review"), exist_ok=True)
    os.makedirs(os.path.join(HUB, "local-verify"), exist_ok=True)
    for n in (1, 7):
        open(os.path.join(HUB, "ci-review", f"PR-{n}-{HEAD[:12]}-adv.md"), "w").close()
    open(os.path.join(HUB, "local-verify", f"{HEAD[:12]}.json"), "w").close()


def pr(draft=False, base="dev", checks=None, reviews=(), unresolved=0, mergeable="MERGEABLE", status="CLEAN", head=HEAD):
    return {"state": "OPEN", "headRefOid": head, "isDraft": draft, "baseRefName": base, "mergeable": mergeable, "mergeStateStatus": status,
            "statusCheckRollup": CI + AI if checks is None else checks, "latestReviews": list(reviews), "unresolved": unresolved}


class EvidenceTest(unittest.TestCase):
    def test_no_static_result_denied_with_command(self):
        why = dm.why_not_ready(R, 5, pr(draft=True, checks=CI))
        self.assertIn("정적 분석 기록 없음", why)
        self.assertIn(f"adv_review.py --pr 5 --head {HEAD}", why)
        self.assertNotIn("로컬 검증", why)

    def test_no_local_record_denied_with_command(self):
        b = "b" * 40
        open(os.path.join(HUB, "ci-review", f"PR-1-{b[:12]}-adv.md"), "w").close()
        with mock.patch.object(dm, "code_changed", return_value=True):
            why = dm.why_not_ready(R, 1, pr(draft=True, checks=CI, head=b))
        self.assertIn("로컬 검증 기록 없음", why)
        self.assertIn("lrm-verify gate", why)
        self.assertNotIn("정적 분석", why)

    def test_doc_only_commits_after_record_pass(self):
        with mock.patch.object(dm, "gh", return_value=["docs/a.md", "x.png"]):
            self.assertEqual(dm.why_not_ready(R, 1, pr(draft=True, checks=CI, head="c" * 40)), "")

    def test_code_commit_after_record_denied(self):
        with mock.patch.object(dm, "gh", return_value=["docs/a.md", "A.cs"]):
            self.assertIn("기록 없음", dm.why_not_ready(R, 1, pr(draft=True, checks=CI, head="c" * 40)))

    def test_other_repo_needs_no_record(self):
        self.assertEqual(dm.why_not_ready("o/ext", 5, pr(draft=True, checks=[])), "")

    def test_deny_hint_code(self):
        sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
        import deny_hint
        code = next(c for c, pat, _ in deny_hint.HINTS if __import__("re").search(pat, "o#1 ready 조건 미충족: 정적 분석 기록 없음 — x"))
        self.assertEqual(code, "pr-evidence")


class ReadyTest(unittest.TestCase):
    def test_draft_dev_ci_ok_passes_without_ai(self):
        self.assertEqual(dm.why_not_ready(R, 1, pr(draft=True, checks=CI)), "")

    def test_ready_any_base(self):
        """대상 브랜치 제한은 병합에만(ready 는 검토 시작)"""
        self.assertEqual(dm.why_not_ready(R, 1, pr(draft=True, base="release/1.0", checks=CI)), "")

    def test_ci_pending_says_watch(self):
        why = dm.why_not_ready(R, 7, pr(draft=True, checks=[{"name": "Unity Tests", "status": "IN_PROGRESS", "conclusion": ""}]))
        self.assertIn(dm.WAIT, why)
        self.assertIn("gh pr checks 7", why)

    def test_ci_failed_not_wait(self):
        why = dm.why_not_ready(R, 7, pr(draft=True, checks=[{"name": "Unity Tests", "conclusion": "FAILURE"}]))
        self.assertIn("CI 실패", why)
        self.assertNotIn(dm.WAIT, why)

    def test_table_repo_needs_ci(self):
        self.assertIn("CI 검사 없음", dm.why_not_ready(R, 1, pr(draft=True, checks=[])))

    def test_no_ci_repo_passes(self):
        """표 밖 저장소(CI 없음)는 있는 검사만 봄"""
        self.assertEqual(dm.why_not_ready("o/ext", 1, pr(draft=True, checks=[])), "")
        self.assertEqual(dm.why_not_merge("o/ext", 1, ["--merge"], pr(checks=[])), "")

    def test_table_repo_needs_ai_gate(self):
        self.assertIn("게이트 없음", dm.why_not_merge(R, 1, ["--merge"], pr(checks=CI)))

    def test_unresolved_paginates(self):
        pages = [{"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"}, "nodes": [{"isResolved": False}] * 100}}}}},
                 {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "pageInfo": {"hasNextPage": False}, "nodes": [{"isResolved": False}, {"isResolved": True}]}}}}}]
        with mock.patch.object(dm, "gh", side_effect=pages) as g:
            self.assertEqual(dm.unresolved(R, 1), 101)
        self.assertIn("c=c1", g.call_args_list[1][0][0])

    def test_other_repo_any_base(self):
        self.assertEqual(dm.why_not_ready("o/r", 1, pr(draft=True, base="main", checks=CI)), "")

    def test_ci_fail_blocked(self):
        self.assertIn("CI", dm.why_not_ready(R, 1, pr(draft=True, checks=[{"name": "Unity Tests", "conclusion": "FAILURE"}])))

    def test_unresolved_thread_blocked(self):
        self.assertIn("스레드", dm.why_not_ready(R, 1, pr(draft=True, unresolved=2)))

    def test_fetch_fail_blocked(self):
        self.assertIn("조회 실패", dm.common(R, 1, None))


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

    def test_old_draft_fail_overridden_passes(self):
        old = {"name": "AI Review Gate (3/3)", "conclusion": "FAILURE", "completedAt": "2026-12-10T06:04:06Z",
               "detailsUrl": "https://github.com/o/r/actions/runs/48482498326/job/1"}  # draft 실행 재실행: 늦게 끝남
        new = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "completedAt": "2026-12-10T05:55:59Z",
               "detailsUrl": "https://github.com/o/r/actions/runs/48483026961/job/2"}
        self.assertEqual(self.why(pr(checks=CI + AI[:3] + [old, new])), "")

    def test_ci_any_fail_still_blocked(self):
        old = {"name": "Unity Tests", "conclusion": "SUCCESS", "completedAt": "2026-12-10T01:00:00Z"}
        new = {"name": "Unity Tests", "conclusion": "FAILURE", "completedAt": "2026-12-10T02:00:00Z"}
        self.assertIn("CI 실패", self.why(pr(checks=[new, old] + AI)))

    def test_old_gate_other_count_overridden_passes(self):
        old = {"name": "AI Review Gate (0/3)", "conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/1/job/1"}
        new = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/2/job/2"}
        self.assertEqual(self.why(pr(checks=CI + AI[:3] + [old, new])), "")

    def test_new_skipped_keeps_old_fail(self):
        old = {"name": "AI Review Gate (3/3)", "conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/1/job/1"}
        new = {"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED", "detailsUrl": "https://github.com/o/r/actions/runs/2/job/2"}
        self.assertIn("AI", self.why(pr(checks=CI + AI[:3] + [old, new])))

    def test_pending_zero_time_not_hidden(self):
        new = {"name": "AI Review Gate (3/3)", "conclusion": "", "status": "IN_PROGRESS", "completedAt": "0001-01-01T00:00:00Z"}
        old = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "completedAt": "2026-12-10T05:55:59Z"}
        self.assertIn(dm.WAIT, self.why(pr(checks=CI + AI[:3] + [old, new])))

    def test_newer_ai_fail_blocked_any_order(self):
        old = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/1/job/1"}
        new = {"name": "AI Review Gate (3/3)", "conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/2/job/2"}
        for pair in ([old, new], [new, old]):
            self.assertIn("AI", self.why(pr(checks=CI + AI[:3] + pair)))

    def test_newer_ai_pending_waits(self):
        old = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/1/job/1"}
        new = {"name": "AI Review Gate (3/3)", "conclusion": "", "status": "IN_PROGRESS", "completedAt": "0001-01-01T00:00:00Z",
               "detailsUrl": "https://github.com/o/r/actions/runs/2/job/2"}
        for pair in ([old, new], [new, old]):
            self.assertIn(dm.WAIT, self.why(pr(checks=CI + AI[:3] + pair)))

    def test_no_run_id_fail_blocked(self):
        new = {"name": "AI Review Gate (2/3)", "conclusion": "FAILURE"}
        old = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS"}
        self.assertIn("AI", self.why(pr(checks=CI + AI[:3] + [new, old])))

    def test_ai_missing_blocked(self):
        self.assertIn("AI", self.why(pr(checks=CI)))

    def test_changes_requested_blocked(self):
        self.assertIn("변경 요청", self.why(pr(reviews=[{"state": "CHANGES_REQUESTED"}])))

    def test_not_clean_blocked(self):
        self.assertIn("CLEAN", self.why(pr(status="BLOCKED")))

    def test_draft_blocked(self):
        self.assertIn("draft", self.why(pr(draft=True)))

    def test_release_base_blocked(self):
        self.assertIn("오너가 직접", self.why(pr(base="release/1.0")))


class GuardTest(unittest.TestCase):
    """pr_guard 연결(12-10 항목 522): 승인 카드 없이 기계 조건만으로 ready·병합 판정"""
    def run_cmd(self, cmd, info):
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": "main"}), \
             mock.patch.object(dm, "fetch", return_value=info):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_worker_session_merge_denied(self):
        """봇·메인 세션 밖(작업자·코디네이터)은 조건을 채워도 병합 거부(12-10 항목 522)"""
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": "worker"}), \
             mock.patch.object(dm, "fetch", return_value=pr()):
            res = pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge", "/tmp")
        self.assertEqual(res, ("deny", pr_guard.SESSION_REASON))

    def test_bot_session_merge_passes(self):
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": ""}), \
             mock.patch.object(pr_guard.ua, "bot_session", return_value=True), \
             mock.patch.object(dm, "fetch", return_value=pr()):
            self.assertEqual(pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge", "/tmp")[0], "allow")

    def test_merge_met_passes_with_note(self):
        res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr())
        self.assertEqual(res[0], "allow")
        self.assertIn("승인 인용", res[1])

    def test_merge_unmet_denied(self):
        res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(unresolved=1))
        self.assertEqual(res[0], "deny")
        self.assertIn("스레드", res[1])

    def test_merge_ai_partial_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(checks=CI + AI[:2]))[0], "deny")

    def test_merge_conflict_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(mergeable="CONFLICTING"))[0], "deny")

    def test_admin_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge --admin", pr())[0], "deny")

    def test_api_merge_denied(self):
        self.assertEqual(self.run_cmd(f"gh api -X PUT repos/{R}/pulls/1/merge", pr())[0], "deny")

    def test_ready_met_passes(self):
        self.assertIsNone(self.run_cmd(f"gh pr ready 1 -R {R}", pr(draft=True, checks=CI)))

    def test_ready_api_met_passes(self):
        self.assertIsNone(self.run_cmd(f"gh api -X PATCH repos/{R}/pulls/1 -F draft=false", pr(draft=True, checks=CI)))

    def test_ready_unmet_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr ready 1 -R {R}", pr(draft=True, unresolved=1))[0], "deny")

    def test_fetch_fail_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", None)[0], "deny")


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


if __name__ == "__main__":
    unittest.main()
