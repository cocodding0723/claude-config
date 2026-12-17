import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import item_progress as ip  # noqa: E402
import status_doc as sd  # noqa: E402

from test_item_relay import Base  # noqa: E402

OUTLINE = ("<doc node='n' rev='7' outline='true'><paragraph id='ab1.0' heading='1'>제목</paragraph>"
           "<paragraph id='.14'><date id='.15' value='2026-12-16'/></paragraph><list id='.60'><gap blocks='3'/></list></doc>")


class Render(unittest.TestCase):
    def test_sections_in_owner_order(self):
        rows = [sd.Row("archive", "정지"), sd.Row("done", "끝"), sd.Row("pr", "#1"), sd.Row("hub", "허브", tags=["막힘"]),
                sd.Row("agent", "c", cols={"who": "코디네이터"}), sd.Row("owner", "결", tags=["결정"]), sd.Row("red", "빨", tags=["유기"])]
        text = sd.render(rows, "12-16 10:00", now=1_800_000_000)
        heads = [ln.split()[1] for ln in text.splitlines() if ln.startswith("## ")]
        self.assertEqual(heads, ["한눈에", "🔴", "🙋", "🤖", "🚧", "🔀", "✅", "🗄", "참고"])

    def test_summary_counts_match_tables_and_notes_go_last(self):
        pr = lambda n, **c: sd.Row("pr", n, key=n, cols={"draft": "ready", "ci": "성공", "ai": "통과", "conflict": "없음", **c})  # noqa: E731
        rows = [pr("#1", conflict="충돌"), pr("#2"), pr("#3", ai="실패"), sd.Row("owner", "답", tags=["병합 승인"], since=1_799_900_000),
                sd.Row("agent", "w", cols={"who": "작업자", "state": "모름"}), sd.Row("agent", "w2", cols={"who": "작업자", "state": "작업 중"})]
        text = sd.render(rows, "t", ("허브 못 읽음",), now=1_800_000_000)
        self.assertIn("작업자 1개(작업 중 1) · 열린 PR 3개", text)
        self.assertIn("위험한 PR 2건", text)
        self.assertIn("1건(병합 승인 1)", text)
        body = text.split("## 🔀")[1]
        self.assertLess(body.index("#1"), body.index("#3"), "충돌이 AI 리뷰 실패보다 먼저")
        self.assertLess(body.index("#3"), body.index("#2"))
        self.assertLess(text.index("## 참고"), text.index("허브 못 읽음"), "수집 실패는 참고 칸")
        self.assertIn("상태를 모르는 작업자 1개", text)

    def test_red_has_next_action_and_archive_is_summary(self):
        rows = [sd.Row("red", "feat-a", "세션 없음", key="feat-a", tags=["유기"]),
                sd.Row("archive", "a — 진행 1 (마지막 갱신 11-20) · 사용자 답"), sd.Row("archive", "a — 진행 1 (마지막 갱신 11-20) · 사용자 답"),
                sd.Row("archive", "b — (마지막 갱신 11-16)")]
        text = sd.render(rows, "t", now=1_800_000_000)
        self.assertIn(sd.NEXT["유기"], text)
        self.assertIn("정지 허브 2개", text)
        self.assertIn("가장 오래된 것: b", text)
        self.assertNotIn("- a —", text, "정지 허브는 줄로 펼치지 않음")

    def test_same_key_keeps_red_and_joins_reasons(self):
        rows = [sd.Row("doing", "feat-a", key="feat-a"), sd.Row("red", "feat-a", key="feat-a", tags=["유기"]),
                sd.Row("red", "feat-a", key="feat-a", tags=["시한 넘김"])]
        text = sd.render(rows, "t")
        self.assertEqual(text.count("feat-a"), 1)
        self.assertIn("유기 · 시한 넘김", text)

    def test_digest_ignores_stamp_line(self):
        rows = [sd.Row("hub", "a\nb")]
        self.assertEqual(sd.digest(sd.render(rows, "10:00")), sd.digest(sd.render(rows, "10:02")))
        self.assertIn("- a b", sd.render([sd.Row("hub", "a\nb")], "t"))

    def test_payload_replaces_all_but_title_with_rev_guard(self):
        args = sd.payload(OUTLINE, "본문", sd.Doc())
        op = args["payload"]["ops"][0]
        self.assertEqual(op["target"]["ids"], ["ab1.14", "ab1.60"])
        self.assertEqual(op["ifRev"], 7)
        self.assertEqual(sd.xml_of(json.dumps({"data": {"xml": OUTLINE}})), OUTLINE)
        bare = OUTLINE.replace(" rev='7'", "")
        self.assertEqual(sd.top_ids(sd.xml_of(json.dumps({"rev": 9, "xml": bare})))[0], 9, "ack 형식은 JSON rev 를 씀")


    def test_payload_embeds_flow_widget_only_when_set(self):
        text = sd.render([], "t", diagram=True)
        with_dia = sd.payload(OUTLINE, text, sd.Doc(diagram="w1"))["payload"]["ops"][0]["with"]
        self.assertEqual(with_dia["blocks"][sd.FLOW]["ref"], "node/w1")
        self.assertNotIn("blocks", sd.payload(OUTLINE, sd.render([], "t"), sd.Doc())["payload"]["ops"][0]["with"])
        self.assertIn("위젯 미설정", sd.render([], "t"))


class Status(Base):
    def test_refresh_marks_change_once_and_failed_source_is_note(self):
        def boom():
            raise OSError("없음")

        src = [("가", lambda: [sd.Row("hub", "x")]), ("나", boom)]
        first = ip.refresh_status({}, now=1_800_000_000, sources=src)
        self.assertTrue(first["changed"])
        self.assertIn("나 못 읽음", first["notes"][0])
        self.assertFalse(ip.refresh_status({}, now=1_800_000_120, sources=src)["changed"])

    def test_status_cli_flow_pending_payload_written(self):
        import contextlib
        import io

        ip.refresh_status({}, now=1_800_000_000, sources=[("가", lambda: [sd.Row("hub", "x")])])
        self.assertEqual(ip.main(["status", "pending"]), 0)
        path = os.path.join(os.environ["LRM_HUB_DIR"], "outline.xml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(OUTLINE)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(ip.main(["status", "payload", "--outline", path]), 0)
        self.assertEqual(json.loads(out.getvalue())["payload"]["ops"][0]["ifRev"], 7)
        digest = err.getvalue().split()[-1]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ip.main(["status", "written", "--hash", "틀림"]), 1)
            self.assertEqual(ip.main(["status", "written", "--hash", digest]), 0)
        self.assertEqual(ip.main(["status", "pending"]), 1)

    def test_pending_backs_off_same_failing_hash(self):
        ip.refresh_status({}, now=1_800_000_000, sources=[("가", lambda: [sd.Row("hub", "x")])])
        self.assertEqual([ip.main(["status", "pending"]) for _ in range(ip.RETRY_FREE)], [0] * ip.RETRY_FREE, "한두 번 실패는 바로 재시도")
        self.assertEqual(ip.main(["status", "pending"]), 1, "거듭 실패하면 쉼")
        ip.refresh_status({}, now=1_800_000_060, sources=[("가", lambda: [sd.Row("hub", "y")])])
        self.assertEqual(ip.main(["status", "pending"]), 0, "본문이 바뀌면 바로")

    def test_written_old_hash_keeps_doc_in_sync(self):
        import contextlib
        import io

        a = [("가", lambda: [sd.Row("hub", "A")])]
        b = [("가", lambda: [sd.Row("hub", "B")])]
        ip.refresh_status({}, now=1_800_000_000, sources=a)
        with ip._locked_status() as st:
            ha = st["hash"]
            st["written"] = ha
        ip.refresh_status({}, now=1_800_000_060, sources=b)
        with ip._locked_status() as st:
            hb = st["hash"]
        ip.refresh_status({}, now=1_800_000_120, sources=a)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ip.main(["status", "written", "--hash", hb]), 0, "봇이 쓰는 사이 바뀐 직전 해시도 기록")
        self.assertEqual(ip.main(["status", "pending"]), 0, "문서는 B, 지금은 A → 다시 씀")

    def test_snapshot_rows_skip_ledger_and_map_decisions(self):
        path = os.path.join(os.environ["LRM_HUB_DIR"], "snap.json")
        items = [{"key": "ledger:F1", "bucket": "doing", "title": "장부", "group": "장부"},
                 {"key": "d:1", "bucket": "wait", "title": "결정 하나", "group": "결정", "since": 5},
                 {"key": "hub:feat-a:t:1f2e", "bucket": "doing", "title": "허브 a 일 1", "group": "feat-a"},
                 {"key": "hub:feat-a:w:1", "bucket": "wait", "title": "a: dev 병합 대기", "group": "feat-a"},
                 {"key": "hub:old", "bucket": "block", "title": "정지 허브: old — (마지막 갱신 11-16)", "group": "old"},
                 {"key": "pr:o/r#1", "bucket": "block", "title": "PR #1", "group": "PR", "link": "u"}]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f)
        rows = ip.snapshot_rows(path)
        self.assertEqual([(r.section, r.key, r.tags) for r in rows],
                         [("owner", "d:1", ["결정"]), ("hub", "hub:feat-a:t:1f2e", ["진행"]), ("owner", "hub:feat-a:w:1", ["병합 승인"]), ("archive", "hub:old", [])])
        self.assertEqual((rows[0].name, rows[0].since), ("하나", 5))
        merged = sd.merge(rows + [sd.Row("red", "feat-a", "시한", key="feat-a")])
        self.assertNotIn("hub:feat-a:t:1f2e", [r.key for r in merged], "허브 빨강 줄이 있으면 같은 허브 진행 줄은 뺌")

    def test_snapshot_notes_and_age_go_to_notes(self):
        path = os.path.join(os.environ["LRM_HUB_DIR"], "snap.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"updatedAt": 1000, "notes": ["PR 조회 실패(이전 값 유지)"], "items": []}, f)
        notes = []
        ip.snapshot_rows(path, notes, 1000 + 3600)
        self.assertEqual(notes, ["진행 스냅샷: PR 조회 실패(이전 값 유지)", f"진행 스냅샷이 {ip.datetime.fromtimestamp(1000).strftime('%m-%d %H:%M')} 것 — panel_collect 확인"])
        notes = []
        ip.snapshot_rows(path, notes, 1000 + 60)
        self.assertEqual(len(notes), 1)

    def test_merged_today_keeps_cache_on_gh_failure(self):
        class Ok:
            returncode, stdout, stderr = 0, json.dumps([{"number": 1, "title": "t", "url": "u", "repository": {"name": "r", "nameWithOwner": "o/r"}}]), ""

        class Bad:
            returncode, stdout, stderr = 1, "", "rate limit"

        now = 1_800_000_000.0
        self.assertEqual(len(ip.merged_today(now, run=lambda c, **k: Ok())), 1)
        notes = []
        rows = ip.merged_today(now + ip.MERGED_TTL_S + 1, run=lambda c, **k: Bad(), notes=notes)
        self.assertEqual(([r.key for r in rows], len(notes)), (["pr:o/r#1"], 1))
        import subprocess

        def slow(c, **k):
            raise subprocess.TimeoutExpired(c, 30)

        self.assertEqual(len(ip.merged_today(now + ip.MERGED_TTL_S + 2, run=slow, notes=[])), 1, "시간 초과도 이전 값")

    def test_live_dispatches_follows_page_cursor_and_refuses_partial(self):
        pages = [{"workers": [{"dispatchId": "ctx_a", "dispatchStatus": "running"}], "page": {"nextCursor": "c2"}},
                 {"workers": [{"dispatchId": "ctx_b", "dispatchStatus": "dispatched"}, {"dispatchId": "ctx_c", "dispatchStatus": "completed"}], "page": {}}]
        it = iter(pages)
        self.assertEqual(ip.live_dispatches(lambda a: next(it)), {"ctx_a", "ctx_b"})
        with self.assertRaises(RuntimeError):
            ip.live_dispatches(lambda a: pages[0], pages=3)

    def test_merge_prefers_merged_pr_and_keeps_block_reason(self):
        rows = sd.merge([sd.Row("pr", "PR 1", key="pr:o/r#1"), sd.Row("done", "PR 1", key="pr:o/r#1"),
                         sd.Row("hub", "feat-a", "3 구현 · CI", key="feat-a", tags=["막힘"]), sd.Row("red", "feat-a", "시한", key="feat-a")])
        self.assertEqual([(r.section, r.what) for r in rows], [("red", "시한 · 막힘: 3 구현 · CI"), ("done", "")])

    def test_merge_keeps_hub_block_beside_coordinator_and_drops_merged_owner(self):
        rows = sd.merge(ip.agent_rows([{"hub": "feat-a", "work": "w", "mins": 0}], 1000.0)
                        + [sd.Row("hub", "feat-a", "CI", key="feat-a", tags=["막힘"]), sd.Row("owner", "PR 1", key="pr:o/r#1:merge"), sd.Row("done", "PR 1", key="pr:o/r#1")])
        self.assertEqual([(r.section, r.since) for r in rows], [("agent", 1000.0), ("hub", 0.0), ("done", 0.0)])

    def test_merge_keeps_decide_and_joins_red_text(self):
        rows = sd.merge([sd.Row("owner", "feat-a", "답 필요", key="feat-a"), sd.Row("red", "feat-a", "시한", key="feat-a", tags=["시한 넘김"]),
                         sd.Row("red", "feat-a", "역전", key="feat-a", tags=["순위 역전"])])
        self.assertEqual([(r.section, r.what) for r in rows], [("red", "시한 · 역전"), ("owner", "답 필요")])

    def test_merged_today_uses_merged_at_with_zone(self):
        calls = []

        class P:
            returncode, stdout, stderr = 0, "[]", ""

        ip.merged_today(1_800_000_000.0, run=lambda c, **k: calls.append(c) or P())
        i = calls[0].index("--merged-at")
        self.assertRegex(calls[0][i + 1], r"^>=\d{4}-\d\d-\d\dT00:00:00[+-]\d\d:\d\d$")
        self.assertNotIn("--merged", calls[0])

    def test_board_rows_pick_section_from_state(self):
        rows = ip.board_rows({"feat-a": "- 상태: 🔴 막힘\n- 지금 단계: 3 구현\n- 막힌 이유: CI",
                              "feat-b": "- 상태: 🟡 사용자 답 기다림\n- 지금 단계: 5 검수\n- 오너 할 일: dev 병합 승인"})
        self.assertEqual([(r.section, r.what, r.tags) for r in rows],
                         [("hub", "3 구현 · CI", ["막힘"]), ("owner", "5 검수 · dev 병합 승인", ["병합 승인"])])

    def test_pr_rows_columns_and_merge_ready_goes_to_owner(self):
        class P:
            returncode, stderr = 0, ""
            stdout = json.dumps([
                {"number": 1, "title": "t", "url": "u", "isDraft": False, "reviewDecision": "", "mergeable": "MERGEABLE", "headRefName": "feat/x",
                 "createdAt": "2026-12-15T00:00:00Z", "statusCheckRollup": [{"name": "Unity Tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                                                                           {"name": "AI Review Gate (3/3)", "status": "COMPLETED", "conclusion": "SUCCESS"}]},
                {"number": 2, "title": "t2", "url": "u2", "isDraft": True, "mergeable": "CONFLICTING", "headRefName": "y",
                 "statusCheckRollup": [{"name": "lint", "status": "IN_PROGRESS", "conclusion": ""}, {"name": "AI Review Gate (3/3)", "status": "COMPLETED", "conclusion": "FAILURE"}]}])

        os.environ["LRM_DIGEST_REPOS"] = "o/r"
        self.addCleanup(os.environ.pop, "LRM_DIGEST_REPOS")
        rows = ip.pr_rows(1_800_000_000, run=lambda c, **k: P(), branches={"feat/x": "feat-x"})
        prs = {r.key: r.cols for r in rows if r.section == "pr"}
        self.assertEqual(prs["pr:o/r#1"], {"draft": "ready", "ci": "성공", "ai": "통과", "conflict": "없음", "review": "", "owner": "feat-x"})
        self.assertEqual((prs["pr:o/r#2"]["ci"], prs["pr:o/r#2"]["ai"], prs["pr:o/r#2"]["conflict"]), ("진행", "실패", "충돌"))
        self.assertEqual([(r.key, r.tags) for r in rows if r.section == "owner"], [("pr:o/r#1:merge", ["병합 승인"])])

    def test_worker_rows_state_and_name(self):
        res = {"workers": [{"dispatchId": "d", "taskId": "t", "dispatchStatus": "dispatched", "projection": {
            "stage": {"activity": "working"}, "workspace": {"id": "x::/a/repo/wt"}, "provider": {"model": "m"}, "evidence": {"lastObservedAt": 5000}}},
            {"dispatchId": "e", "dispatchStatus": "completed"}]}
        rows = ip.worker_rows(lambda a: res)
        self.assertEqual([(r.name, r.what, r.since, r.cols) for r in rows], [("repo/wt", "m", 5.0, {"who": "작업자", "state": "작업 중"})])

    def test_abandoned_coordinator_goes_red(self):
        rows = ip.abandoned_rows(0, finder=lambda now: [{"hub": "feat-a", "why": "30시간째 멈춤"}])
        self.assertEqual((rows[0].section, rows[0].tags, rows[0].what), ("red", ["유기"], "30시간째 멈춤"))


class Rank(unittest.TestCase):
    RANKS = {"a": 4, "b": 4, "c": 4, "d": 4, "e": 2, "f": 3, "g": 1}

    def ranker(self, name):
        return self.RANKS[name.split()[0]]

    def test_side_rank_over_cap_goes_red(self):
        coords = [{"hub": h, "work": h, "why": ""} for h in "abcd"]
        rows = ip.rank_rows(coords, self.ranker, (4, 3))
        self.assertEqual([r.name for r in rows], list("abcd"))
        self.assertIn("4순위 동시 4개(상한 3)", rows[0].what)
        self.assertEqual(ip.rank_rows(coords[:3], self.ranker, (4, 3)), [])

    def test_high_rank_left_while_lower_runs(self):
        rows = ip.rank_rows([{"hub": "e", "work": "e", "why": "살아 있는 세션 없음"}, {"hub": "f", "work": "f", "why": ""}], self.ranker, (4, 3))
        self.assertEqual([(r.name, r.tags) for r in rows], [("e", ["순위 역전"])])
        self.assertEqual(ip.rank_rows([{"hub": "e", "work": "e", "why": "x"}], self.ranker, (4, 3)), [], "낮은 순위가 안 돌면 역전 아님")
        rows = ip.rank_rows([{"hub": "g", "work": "g", "why": "x"}, {"hub": "e", "work": "e", "why": ""}], self.ranker, (4, 3))
        self.assertEqual([r.name for r in rows], ["g"], "1순위 유기 중 2순위 진행도 역전")

    def test_real_rank_sees_side_work_not_hub_name(self):
        import work_rank

        data = {"ranks": {}}
        ranker = lambda n: work_rank.rank(n, data, stage_of=lambda: "dev")  # noqa: E731
        coords = [{"hub": f"feat-{i}", "work": f"문서 {i} branch:docs/x{i}", "why": ""} for i in range(4)]
        self.assertEqual(ip.rank_name(coords[0]["work"]), "문서 0 docs/x0")
        self.assertEqual(len(ip.rank_rows(coords, ranker, (4, 3))), 4, "feat- 허브 이름 때문에 3순위로 잘못 보지 않음")

    def test_sprint_file_mismatch(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("20261203\n")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(ip.sprint_rows({"sprint": "20261203"}, f.name), [])
        self.assertIn("Jira 현재 20261217", ip.sprint_rows({"sprint": "20261217"}, f.name)[0].what)
        self.assertEqual(ip.sprint_rows({}, f.name), [], "Jira 값을 모르면 판정 안 함")


if __name__ == "__main__":
    unittest.main()
