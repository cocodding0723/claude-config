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
CI = [{"name": "Unity Tests", "conclusion": "SUCCESS"}, {"name": "Run Unity validation / Unity validation", "conclusion": "SUCCESS"}, {"name": "prepare", "conclusion": "SKIPPED"}]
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
    os.environ["DOC_CHECK_DIR"] = os.path.join(HUB, "doc-check")
    sys.path.insert(0, dm.DOC_KIT)
    import doc_record
    doc_record.save(["abc-123", "0f-9"], [])
    p = mock.patch.object(pr_guard, "item_events", side_effect=lambda item: fake_events(item))
    p.start()
    unittest.addModuleCleanup(p.stop)


DOC = "변경 문서: https://claude.ai/artifact/abc-123"


def pr(draft=False, base="dev", checks=None, reviews=(), unresolved=0, mergeable="MERGEABLE", status="CLEAN", head=HEAD,
       body=DOC, comments=(), files=("A.cs",)):
    return {"body": body, "comments": [{"body": c} for c in comments], "files": [{"path": f} for f in files],"state": "OPEN", "headRefOid": head, "isDraft": draft, "baseRefName": base, "mergeable": mergeable, "mergeStateStatus": status,
            "statusCheckRollup": CI + AI if checks is None else checks, "latestReviews": list(reviews), "unresolved": unresolved}


class DocCheckTest(unittest.TestCase):
    """'변경 문서:' 링크 문서의 검사 기록(12-16 항목 792): 실패·기록 없음·검사 뒤 수정은 ready·병합 거부"""

    def setUp(self):
        import doc_record
        self.rec = doc_record

    def test_failed_doc_blocks_ready_and_merge(self):
        self.rec.save(["bad-doc-1"], ["PUML 이 코드 블록 글자로 들어 있음"])
        body = "변경 문서: https://claude.ai/artifact/bad-doc-1"
        self.assertIn("검사 실패", dm.why_not_ready(R, 1, pr(draft=True, body=body)))
        self.assertIn("검사 실패", dm.why_not_merge(R, 1, ["--merge"], pr(body=body)))

    def test_unchecked_doc_blocks_ready(self):
        self.rec.mark_write(["never-checked"])
        why = dm.why_not_ready(R, 1, pr(draft=True, body="변경 문서: https://claude.ai/artifact/never-checked"))
        self.assertIn("검사 기록 없음", why)
        self.assertIn("docs_skeleton.py check", why)

    def test_edit_after_check_blocks(self):
        import time
        self.rec.save(["edited-1", "1c014704-79f5-42b9-a61f-b62d1fc6b0c8"], [])
        time.sleep(0.01)
        self.rec.mark_write(["1c014704-79f5-42b9-a61f-b62d1fc6b0c8"])
        self.assertIn("판 뒤에 수정됨", dm.why_not_ready(R, 1, pr(draft=True, body="변경 문서: https://claude.ai/artifact/edited-1")))

    def test_body_link_wins_over_old_comment(self):
        self.rec.save(["bad-old-1"], ["화면 캡처 전 없음"])
        info = pr(draft=True, body="변경 문서: https://claude.ai/artifact/abc-123", comments=["변경 문서: https://claude.ai/artifact/bad-old-1"])
        self.assertEqual(dm.doc_check_why(info), "")
        self.assertIn("bad-old-1", dm.doc_check_why(pr(body="", comments=["변경 문서: https://claude.ai/artifact/bad-old-1"])))

    def test_no_link_at_ready_not_checked(self):
        self.assertEqual(dm.doc_check_why(pr(body="본문")), "")


class BaseTest(unittest.TestCase):
    """쌓인 PR(기준이 다른 PR 브랜치)·필수 검사 누락은 ready 거부(12-11 항목 629)"""

    def test_stacked_base_denied(self):
        why = dm.why_not_ready(R, 1, pr(draft=True, checks=CI, base="refactor/a"))
        self.assertIn("기준 브랜치가 dev 가 아님", why)
        self.assertIn("다시 실행", why)

    def test_missing_required_check_denied(self):
        checks = [c for c in CI if c["name"] != "Run Unity validation / Unity validation"]
        why = dm.why_not_ready(R, 1, pr(draft=True, checks=checks))
        self.assertIn("필수 검사 성공 결과 없음: Run Unity validation / Unity validation", why)

    def test_skipped_required_check_denied(self):
        checks = [dict(c, conclusion="SKIPPED") if c["name"].startswith("Run Unity") else c for c in CI]
        self.assertIn("필수 검사 성공 결과 없음", dm.why_not_ready(R, 1, pr(draft=True, checks=checks)))

    def test_other_repo_any_base(self):
        self.assertEqual(dm.base_why("me/other", pr(base="feat/x")), "")

    def test_gate_ready_denies_stacked(self):
        with mock.patch.object(dm, "fetch", return_value=pr(draft=True, checks=CI, base="refactor/a")):
            res = pr_guard.gate_ready(R, 1)
        self.assertEqual(res[0], "deny")
        self.assertIn("기준 브랜치", res[1])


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

    def test_merge_static_once_per_pr_local_per_head(self):
        """정적 분석은 Ready 직전 1회: 병합 때 머리 커밋 결과가 없어도 이 PR 결과가 있으면 통과, 로컬 검증은 머리 기준"""
        b = "d" * 40
        open(os.path.join(HUB, "local-verify", f"{b[:12]}.json"), "w").close()
        with mock.patch.object(dm, "code_changed", return_value=True):
            self.assertEqual(dm.evidence_why(R, 1, {"headRefOid": b}, merge=True), "")
            self.assertIn("정적 분석", dm.evidence_why(R, 9, {"headRefOid": b}, merge=True))
            self.assertIn("정적 분석", dm.evidence_why(R, 1, {"headRefOid": b}))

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

    def test_ready_needs_table_base(self):
        """표 저장소 ready 는 표의 대상 브랜치 기준만(12-11 항목 629, 이전: 기준 무관)"""
        self.assertIn("기준 브랜치", dm.why_not_ready(R, 1, pr(draft=True, base="release/1.0", checks=CI)))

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

    def test_skipped_required_check_denied(self):
        checks = [dict(c, conclusion="SKIPPED") if c["name"].startswith("Run Unity") else c for c in CI]
        self.assertIn("필수 검사 성공 결과 없음", dm.why_not_ready(R, 1, pr(draft=True, checks=checks)))

    def test_other_repo_any_base(self):
        self.assertEqual(dm.why_not_ready("o/r", 1, pr(draft=True, base="main", checks=CI)), "")

    def test_ci_fail_blocked(self):
        self.assertIn("CI", dm.why_not_ready(R, 1, pr(draft=True, checks=[{"name": "Unity Tests", "conclusion": "FAILURE"}])))

    def test_unresolved_thread_blocked(self):
        self.assertIn("스레드", dm.why_not_ready(R, 1, pr(draft=True, unresolved=2)))

    def test_fetch_fail_blocked(self):
        self.assertIn("조회 실패", dm.common(R, 1, None))

    def test_fetch_retries_then_succeeds(self):
        """gh 일시 오류는 다시 시도해 성공하면 정보를 돌려줌"""
        with mock.patch.object(dm, "gh", side_effect=[OSError("timeout"), {"state": "OPEN"}]), \
             mock.patch.object(dm, "unresolved", return_value=0), mock.patch.object(dm, "record_title", return_value=""), \
             mock.patch.object(dm.time, "sleep") as nap:
            self.assertEqual(dm.fetch(R, 1), {"state": "OPEN", "unresolved": 0, "ai_record": ""})
        self.assertEqual(nap.call_count, 1)

    def test_fetch_gives_up_after_tries(self):
        with mock.patch.object(dm, "gh", side_effect=OSError("down")) as g, mock.patch.object(dm.time, "sleep"):
            self.assertIsNone(dm.fetch(R, 1))
        self.assertEqual(g.call_count, dm.FETCH_TRIES)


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

    def test_no_doc_link_blocked(self):
        why = self.why(pr(body="본문", files=("A.prefab",)))
        self.assertIn("비포|애프터 이미지가 없음", why)
        self.assertIn("--attach", why)

    def test_image_table_passes(self):
        self.assertEqual(self.why(pr(body="| 비포 | 애프터 |\n| ![a](https://github.com/user-attachments/assets/1-2) |", files=("A.prefab",))), "")

    def test_no_screen_files_need_no_image(self):
        self.assertEqual(self.why(pr(body="본문", files=("A.cs", "notes.txt"))), "")

    def test_doc_link_in_comment_passes(self):
        self.assertEqual(self.why(pr(body="", comments=["변경 문서 https://claude.ai/code/artifact/0f-9"])), "")

    def test_artifact_without_doc_word_blocked(self):
        """다른 아티팩트(게임·리뷰 퀴즈 등) 링크만으로는 통과 못 함"""
        self.assertIn("이미지가 없음", self.why(pr(body="PR 게임: https://claude.ai/artifact/q1\n변경 문서는 나중에", files=("A.prefab",))))

    def test_txt_or_image_needs_link(self):
        for f in ("ui.uss", "a.png"):
            self.assertIn("이미지가 없음", self.why(pr(body="", files=(f,))), f)

    def test_doc_only_pr_needs_no_link(self):
        self.assertEqual(self.why(pr(body="", files=("docs/a.md", "README.md"))), "")

    def test_stale_draft_gate_failure_ignored(self):
        """#1751·#1760 실제 검사 목록: 옛 실행의 게이트 실패가 남아도 최신 실행이 성공이면 통과"""
        import json
        for n in (1751, 1760):
            with open(os.path.join(HERE, "fixtures", f"rollup-{n}.json"), encoding="utf-8") as f:
                self.assertEqual(self.why(pr(checks=json.load(f))), "", n)

    def test_reused_verdict_run_passes(self):
        """#1792·#1810·#1794 실제 검사 목록: 최신 실행이 리뷰어 없이 게이트만 성공(이전 판정 재사용)이어도 통과"""
        import json
        for n in (1792, 1794, 1810):
            with open(os.path.join(HERE, "fixtures", f"rollup-{n}.json"), encoding="utf-8") as f:
                self.assertEqual(self.why(pr(checks=json.load(f))), "", n)

    def test_reused_from_other_commit_passes(self):
        """#1754 실제 검사 목록: 머리 커밋에 리뷰어가 아예 없음. Record 제목이 재사용 N/N PASS 면 통과, 아니면 거부"""
        import json
        with open(os.path.join(HERE, "fixtures", "rollup-1754.json"), encoding="utf-8") as f:
            checks = json.load(f)
        ok = dict(pr(checks=checks), ai_record="3/3 PASS · 이전 판정 재사용")
        self.assertEqual(self.why(ok), "")
        for title in ("", "2/3 PASS · 이전 판정 재사용", "3/3 PASS"):
            self.assertIn("AI 리뷰", self.why(dict(ok, ai_record=title)), title)

    def test_reused_verdict_with_failed_reviewer_blocked(self):
        gate = lambda r: {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": f"https://x/actions/runs/{r}/job/{r}"}
        revs = [dict(c, detailsUrl="https://x/actions/runs/1/job/9") for c in AI[:3]]
        for bad in ("FAILURE", "IN_PROGRESS"):
            revs[0] = dict(revs[0], conclusion=bad)
            self.assertIn("AI", self.why(pr(checks=CI + revs + [gate(1), gate(2)])), bad)

    def test_latest_gate_failure_blocked(self):
        old = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": "https://x/actions/runs/1/job/1"}
        new = {"name": "AI Review Gate (3/3)", "conclusion": "FAILURE", "detailsUrl": "https://x/actions/runs/2/job/2"}
        self.assertIn("AI", self.why(pr(checks=CI + AI[:3] + [old, new])))

    def test_late_all_skipped_run_ignored(self):
        ok = {"name": "AI Review Gate (3/3)", "conclusion": "SUCCESS", "detailsUrl": "https://x/actions/runs/1/job/1"}
        skip = {"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED", "detailsUrl": "https://x/actions/runs/2/job/2"}
        revs = [dict(c, detailsUrl="https://x/actions/runs/1/job/9") for c in AI[:3]]
        self.assertEqual(self.why(pr(checks=CI + revs + [ok, skip])), "")

    def test_new_run_without_gate_waits(self):
        """최신 실행의 리뷰어만 뜨고 게이트가 아직 없으면 옛 실행 성공으로 통과하지 않음"""
        old = [dict(c, detailsUrl="https://x/actions/runs/1/job/1") for c in AI]
        new = {"name": "Review / correctness / 0", "conclusion": "", "detailsUrl": "https://x/actions/runs/2/job/2"}
        why = self.why(pr(checks=CI + old + [new]))
        self.assertIn(dm.WAIT, why)

    def test_finished_run_without_gate_uses_earlier(self):
        """끝난 최신 실행의 게이트가 SKIPPED·다른 이름이면 영구 대기 대신 게이트 있는 전 실행을 봄"""
        old = [dict(c, detailsUrl="https://x/actions/runs/1/job/1") for c in AI]
        for gate in ({"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED"}, {"name": "AI Review self-check gate", "conclusion": "SUCCESS"}):
            new = [{"name": "Review / correctness / 0", "conclusion": "SUCCESS", "detailsUrl": "https://x/actions/runs/2/job/2"},
                   dict(gate, detailsUrl="https://x/actions/runs/2/job/3")]
            self.assertEqual(self.why(pr(checks=CI + old + new)), "", gate)

    def test_finished_run_failed_reviewer_blocked(self):
        """끝난 최신 실행의 리뷰어가 실패·취소·시간 초과면 게이트가 없어도 옛 성공 실행으로 넘어가지 않음"""
        old = [dict(c, detailsUrl="https://x/actions/runs/1/job/1") for c in AI]
        for bad in ("FAILURE", "CANCELLED", "TIMED_OUT"):
            new = [{"name": "Review / correctness / 0", "conclusion": bad, "detailsUrl": "https://x/actions/runs/2/job/2"},
                   {"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED", "detailsUrl": "https://x/actions/runs/2/job/3"}]
            why = self.why(pr(checks=CI + old + new))
            self.assertIn("최신 AI 리뷰 실행 실패", why, bad)
            self.assertIn("gh run rerun", why)

    def test_finished_run_no_gate_anywhere_blocked(self):
        new = [{"name": "Review / correctness / 0", "conclusion": "SUCCESS", "detailsUrl": "https://x/actions/runs/2/job/2"}]
        why = self.why(pr(checks=CI + new))
        self.assertIn("AI", why)
        self.assertNotIn(dm.WAIT, why)

    def test_skipped_alt_gate_passes(self):
        skip = {"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED"}
        self.assertEqual(self.why(pr(checks=CI + AI + [skip])), "")

    def test_only_skipped_gate_blocked(self):
        self.assertIn("AI", self.why(pr(checks=CI + AI[:3] + [{"name": "AI Review Gate (3/3)", "conclusion": "SKIPPED"}])))

    def test_over_100_files_no_exception(self):
        info = dict(pr(body="", files=("docs/a.md",)), changedFiles=150)
        self.assertIn("이미지가 없음", self.why(info))

    def test_app_generated_only_needs_no_link(self):
        info = dict(pr(body="", files=("Tools/game-data/data/a.json", "Assets/Resources/Localization/ko.csv")),
                    author={"login": "app/lrm-localization-ci"})
        self.assertEqual(self.why(info), "")

    def test_real_app_prs_need_no_link(self):
        """실제 app/lrm-localization-ci PR 의 파일 목록(#1759 표 구조·#1766 시나리오 상태·#1768 로컬라이제이션)"""
        for files in (("Assets/Game/Data/Table/Generated/TableFormat.g.cs", "Tools/game-data/data/sheet-pin.json"),
                      ("Tools/events/event_identity_map.json", "Tools/game-data/data/manuscript-pin.json"),
                      ("Assets/Game/Data/ExternalModule/LocalizationModule/Generated/LocalizationKey.g.cs",
                       "Assets/Resources/Localization/ko.json", "Tools/localization/dev-preview/index.html")):
            info = dict(pr(body="", files=files), author={"login": "app/lrm-localization-ci"})
            self.assertEqual(dm.why_not_merge(R, 1, ["--merge"], info), "", files)

    def test_app_mixed_files_blocked(self):
        info = dict(pr(body="", files=("Tools/game-data/data/a.json", "A.prefab")), author={"login": "app/lrm-localization-ci"})
        self.assertIn("이미지가 없음", self.why(info))

    def test_human_generated_only_blocked(self):
        info = dict(pr(body="", files=("Tools/game-data/data/a.png",)), author={"login": "someone"})
        self.assertIn("이미지가 없음", self.why(info))

    def test_release_base_blocked(self):
        self.assertIn("오너가 직접", self.why(pr(base="release/1.0")))


REPORT_EV = {"kind": "commented", "actor": {"kind": "bot"}, "at": 1, "data": {"text": "보고 문서: https://claude.ai/artifact/abc"}}


def fake_events(item):
    """보고 문서 댓글(시각 1) 뒤에 오너 댓글(시각 2) — 자료를 보고 승인한 순서"""
    return [REPORT_EV] + [{"kind": "commented", "actor": {"kind": "owner"}, "at": 2, "data": {"text": t}}
                          for t in pr_guard.owner_texts(item)]



class GuardTest(unittest.TestCase):
    """pr_guard 연결(12-10 항목 522): 승인 카드 없이 기계 조건만으로 ready·병합 판정"""
    QUOTE = " --body '승인 인용: \"PR 병합할까? → 병합\" (항목 9)'"
    OWNER = ["다른 질문 → 좋아\nPR 병합할까? → 병합"]

    def run_cmd(self, cmd, info, quote=True, owner=None):
        """병합 명령에는 기본으로 오너 원문 인용(--body)을 붙이고 항목 9 오너 댓글을 OWNER 로 둠"""
        if quote and " pr merge " in f" {cmd} ":
            cmd += self.QUOTE
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": "main"}), \
             mock.patch.object(pr_guard, "owner_texts", return_value=self.OWNER if owner is None else owner), \
             mock.patch.object(dm, "fetch", return_value=info):
            return pr_guard.check_cmd(cmd, "/tmp")

    def test_merge_without_quote_denied(self):
        res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(), quote=False)
        self.assertEqual(res[0], "deny")
        self.assertIn("--body '승인 인용:", res[1])
        self.assertIn("(항목 <번호>)", res[1])

    def test_merge_quote_not_in_owner_comment_denied(self):
        """지어낸 원문·다른 항목·봇 말은 거부(추측 없음)"""
        res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(), owner=["PR 병합할까? → 보류"])
        self.assertEqual(res[0], "deny")
        self.assertIn("항목 9 의 오너 댓글에", res[1])

    def test_merge_quote_lookup_failure_asks(self):
        with mock.patch.object(pr_guard, "owner_texts", side_effect=pr_guard.Unknown("항목 9 조회 실패")):
            with self.assertRaises(pr_guard.Unknown):
                pr_guard.quote_why('승인 인용: "x" (항목 9)', R, "1")

    def test_quote_whole_line_or_whole_answer(self):
        text = "다른 질문 → 좋아\nPR #5 병합할까? → 병합\n배포는 ㄱㄱ? → ㄱㄱ"
        for q in ("병합", "ㄱㄱ", "PR #5 병합할까? → 병합", "  병합 "):
            self.assertTrue(pr_guard.said(q, text), q)
        for q in ("병", "PR #5 병합할까?", "#5", "합", "좋"):
            self.assertFalse(pr_guard.said(q, text), q)

    def test_partial_quote_denied(self):
        res = self.run_cmd(f"gh pr merge 1 -R {R} --merge --body '승인 인용: \"병\" (항목 9)'", pr(), quote=False)
        self.assertEqual(res[0], "deny")

    def test_bash_c_merge_is_judged(self):
        """bash -c·eval 안의 병합도 관문이 판정함(인용 없으면 거부)"""
        for cmd in (f"bash -c 'gh pr merge 1 -R {R} --merge'", f"eval 'gh pr merge 1 -R {R} --merge'"):
            res = self.run_cmd(cmd, pr(), quote=False)
            self.assertEqual(res[0], "deny", cmd)
            self.assertIn("승인 원문 없음", res[1])

    def test_body_value_not_taken_as_pr_number(self):
        res = self.run_cmd(f"gh pr merge --body '승인 인용: \"PR 병합할까? → 병합\" (항목 9)' 1 -R {R} --merge", pr(), quote=False)
        self.assertEqual(res[0], "allow")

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
             mock.patch.object(pr_guard, "owner_texts", return_value=self.OWNER), \
             mock.patch.object(dm, "fetch", return_value=pr()):
            self.assertEqual(pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge" + self.QUOTE, "/tmp")[0], "allow")

    def test_report_after_approval_denied(self):
        """12-16 항목 776: 오너 승인 뒤에 올린 보고 문서는 자료를 보고 한 승인이 아님"""
        late = lambda item: [{**REPORT_EV, "at": 9}] + [{"kind": "commented", "actor": {"kind": "owner"}, "at": 2,
                                                       "data": {"text": t}} for t in self.OWNER]
        with mock.patch.object(pr_guard, "item_events", side_effect=late):
            res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr())
        self.assertEqual(res[0], "deny")
        self.assertIn("오너 승인보다 먼저", res[1])

    def test_no_local_record_at_merge_denied(self):
        """ready 뒤 새 커밋: 병합 때 머리 커밋 로컬 검증 기록 다시 봄"""
        other = "b" * 40
        with mock.patch.object(dm, "code_changed", return_value=True):
            res = self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(head=other))
        self.assertEqual(res[0], "deny")
        self.assertIn("기록 없음", res[1])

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

    def test_fetch_fail_asks_not_denies(self):
        """조회가 끝내 실패하면 거부 대신 확인 창(판정 불가). ready·병합 둘 다"""
        for cmd in (f"gh pr merge 1 -R {R} --merge", f"gh pr ready 1 -R {R}"):
            res = self.run_cmd(cmd, None)
            self.assertEqual(res[0], "ask", cmd)
            self.assertIn("판정 불가", res[1])

    def test_merge_conflict_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge", pr(mergeable="CONFLICTING"))[0], "deny")

    def test_admin_denied(self):
        self.assertEqual(self.run_cmd(f"gh pr merge 1 -R {R} --merge --admin", pr())[0], "deny")

    def test_repo_variable_denied_literal(self):
        """#1700·재대입·bash -c 작은따옴표 등 '$' 가 든 저장소는 풀지 않고 글자 그대로 쓰라고 거부"""
        for cmd in (f"R={R}; gh pr merge 1 -R $R --merge", "gh pr merge 1 -R $R --merge",
                    f"R={R}; IFS= read -r R <<< Org/Bad; gh pr merge 1 -R $R --merge",
                    f"R={R}; bash -c 'R=Org/Bad; gh pr merge 1 -R $R --merge'", "gh pr merge 1 -R ${R} --merge"):
            with self.subTest(cmd=cmd):
                res = self.run_cmd(cmd, pr())
                self.assertEqual(res[0], "deny")
                self.assertIn("글자 그대로", res[1])

    def test_api_merge_denied(self):
        self.assertEqual(self.run_cmd(f"gh api -X PUT repos/{R}/pulls/1/merge", pr())[0], "deny")

    def test_ready_met_passes(self):
        self.assertIsNone(self.run_cmd(f"gh pr ready 1 -R {R}", pr(draft=True, checks=CI)))

    def test_ready_api_met_passes(self):
        self.assertIsNone(self.run_cmd(f"gh api -X PATCH repos/{R}/pulls/1 -F draft=false", pr(draft=True, checks=CI)))

    def test_ready_unmet_denied(self):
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


class SessionQuoteTest(unittest.TestCase):
    """같은 세션 오너 발화 인용(12-10 항목 555): 시간 제한 없음, 병합 명령보다 앞, 사람 줄만"""
    NOW = "2026-12-10T12:00:00+00:00"

    def run_merge(self, lines, body="승인 인용: \"병합해\"", owner=(), item=True):
        import datetime, json
        d = tempfile.mkdtemp()
        tp = os.path.join(d, "s1.jsonl")
        with open(tp, "w") as f:
            for ts, text, extra in lines:
                row = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}
                row.update(extra)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        now = datetime.datetime.fromisoformat(self.NOW)
        real = pr_guard.ua.said_here
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": "main"}), \
             mock.patch.dict(pr_guard.EV, {"transcript_path": tp, "session_id": "s1"}), \
             mock.patch.object(pr_guard.ua, "transcript", return_value=tp), \
             mock.patch.object(pr_guard.ua, "said_here", lambda ev, q: real(ev, q, now)), \
             mock.patch.object(pr_guard, "owner_texts", return_value=list(owner)), \
             mock.patch.object(dm, "fetch", return_value=pr()):
            if "(항목" not in body and item:  # 12-16 항목 776: 보고 문서 대조용 항목 번호 필수
                body += " (항목 9)"
            return pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge --body '{body}'", "/tmp")

    H = {"origin": {"kind": "human"}}

    def test_owner_line_passes_with_report_on_item(self):
        self.assertEqual(self.run_merge([("2026-12-10T11:50:00Z", "확인했어\n  병합해 ", self.H)])[0], "allow")

    def test_owner_line_without_item_denied(self):
        """12-16 항목 776: 보고 문서를 대조할 항목 번호 없는 병합 거부"""
        res = self.run_merge([("2026-12-10T11:50:00Z", "병합해", self.H)], item=False)
        self.assertEqual(res[0], "deny")
        self.assertIn("항목 번호가 없음", res[1])

    def test_session_quote_without_report_denied(self):
        with mock.patch.object(pr_guard, "item_events", return_value=[]):
            res = self.run_merge([("2026-12-10T11:50:00Z", "병합해", self.H)])
        self.assertEqual(res[0], "deny")
        self.assertIn("검토 자료", res[1])

    def test_old_owner_line_passes(self):
        self.assertEqual(self.run_merge([("2026-12-09T08:00:00Z", "병합해", self.H)])[0], "allow")

    def test_line_after_merge_denied(self):
        res = self.run_merge([("2026-12-10T12:01:00Z", "병합해", self.H)])
        self.assertEqual(res[0], "deny")
        self.assertIn("이 세션 오너 발화에도", res[1])

    def test_handoff_or_agent_text_denied(self):
        for text, extra in (("<pasted_content>\n병합해\n</pasted_content>", self.H),
                            ("[허브→메인] 보고\n병합해", self.H),
                            ("병합해", {"origin": {"kind": "task-notification"}}),
                            ("병합해", {"origin": {"kind": "human"}, "isSidechain": True})):
            self.assertEqual(self.run_merge([("2026-12-10T11:00:00Z", text, extra)])[0], "deny", text)


    def run_bot(self, text, body):
        row = ("2026-12-10T11:00:00Z", [{"type": "text", "text": text}], {})
        with mock.patch.dict(os.environ, {"ORCA_ROLE": ""}), \
             mock.patch.object(pr_guard.ua, "bot_session", return_value=True):
            return self.run_merge([row], body=body)

    def test_bot_turn_with_notes_finds_owner_line(self):
        text = "[Your SOUL.md was updated. 다시 읽기]\n\n[Orca: 알림 <<< 내용\n여러 줄 >>> 끝]\n머지해주라"
        self.assertEqual(self.run_bot(text, "승인 인용: \"머지해주라\"")[0], "allow")

    def test_bot_mail_quote_not_owner(self):
        text = "확인\n──── From: RUN ────\n오너 지시: 머지해주라"
        self.assertEqual(self.run_bot(text, "승인 인용: \"오너 지시: 머지해주라\"")[0], "deny")

    def test_quote_with_other_pr_number_denied(self):
        h = [("2026-12-10T11:00:00Z", "#152 병합", self.H)]
        res = self.run_merge(h, body="승인 인용: \"#152 병합\"")
        self.assertEqual(res[0], "deny")
        self.assertIn("다른 PR 번호", res[1])
        self.assertEqual(self.run_merge([("2026-12-10T11:00:00Z", "#1 병합", self.H)], body="승인 인용: \"#1 병합\"")[0], "allow")

    def test_item_quote_pr_number_checked(self):
        with mock.patch.dict(pr_guard.EV, {"transcript_path": ""}), \
             mock.patch.object(pr_guard, "owner_texts", return_value=["#152 병합", "머지해주라"]):
            self.assertIn("다른 PR 번호", pr_guard.quote_why('승인 인용: "#152 병합" (항목 9)', R, "153"))
            self.assertEqual(pr_guard.quote_why('승인 인용: "#152 병합" (항목 9)', R, "152"), "")
            self.assertEqual(pr_guard.quote_why('승인 인용: "머지해주라" (항목 9)', R, "153"), "")

    def test_no_transcript_falls_back_to_item(self):
        with mock.patch.object(pr_guard, "self_merge", return_value=False), \
             mock.patch.dict(os.environ, {"ORCA_ROLE": "main"}), \
             mock.patch.dict(pr_guard.EV, {"transcript_path": "", "session_id": ""}), \
             mock.patch.object(pr_guard, "owner_texts", return_value=["병합해"]), \
             mock.patch.object(dm, "fetch", return_value=pr()):
            ok = pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge --body '승인 인용: \"병합해\" (항목 9)'", "/tmp")
            no = pr_guard.check_cmd(f"gh pr merge 1 -R {R} --merge --body '승인 인용: \"병합해\"'", "/tmp")
        self.assertEqual(ok[0], "allow")
        self.assertEqual(no[0], "deny")


if __name__ == "__main__":
    unittest.main()
