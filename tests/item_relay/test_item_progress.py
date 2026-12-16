import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import item_progress as ip  # noqa: E402

from test_item_relay import DESC, Base  # noqa: E402


BOARD = """🔴 막힘 매점 자판기

- 단계: 0 접수 → 1 이해 → ▶ 2 설계 → 3 구현
- 결과: 하위 카드 3/5 완료
- ⏳ C9 칸 수
- ⏳ C10 가격 띠
- 지금: 막힘: 스모크 증거 없음
👉 사용자 할 일: 없음
- 최근 갱신: 2026-12-09 09:15:00 UTC
"""


class Progress(Base):
    def test_block_has_stage_left_reason_time(self):
        text = ip.block(BOARD)
        for part in ("🔴 막힘", "2 설계 (4단계 중)", "남은 카드: 2개 (전체 5개)", "막힌 이유: 막힘: 스모크 증거 없음", "마지막 갱신:"):
            self.assertIn(part, text)

    def test_splice_replaces_only_progress_part(self):
        once = ip.splice(DESC, "## 진행 (자동 갱신)\n- 상태: A")
        twice = ip.splice(once, "## 진행 (자동 갱신)\n- 상태: B")
        self.assertTrue(twice.startswith("## 진행 (자동 갱신)\n- 상태: B"))
        self.assertNotIn("상태: A", twice)
        self.assertIn(DESC, twice)

    def test_collect_queues_only_changes_and_flush_writes_once(self):
        board = [BOARD]
        self.assertEqual(ip.collect("봇", lister=self.fake.list, reader=lambda e: board[0])["changed"], ["7"])
        self.assertEqual(ip.collect("봇", lister=self.fake.list, reader=lambda e: board[0])["changed"], [])
        calls = []

        def runner(args):
            calls.append(args)
            return {"item": {"description": DESC}} if args[0] == "show" else {}

        self.assertEqual(ip.flush(runner=runner), (1, ""))
        self.assertEqual([c[0] for c in calls], ["show", "set"])
        self.assertEqual(ip.flush(runner=runner), (0, ""), "바뀐 게 없으면 쓰지 않음")
        board[0] = BOARD.replace("3/5", "4/5")
        self.assertEqual(ip.collect("봇", lister=self.fake.list, reader=lambda e: board[0])["changed"], ["7"])

    def test_collect_drops_closed_item_row(self):
        ip.collect("봇", lister=self.fake.list, reader=lambda e: BOARD)
        done = lambda *a: {"items": [dict(i, status="done") for i in self.fake.list()["items"]]}  # noqa: E731
        res = ip.collect("봇", lister=done, reader=lambda e: BOARD)
        self.assertEqual(res["dropped"], ["7"])
        self.assertEqual(ip.pending(), [])

    def test_flush_drops_closed_item_without_failure(self):
        ip.collect("봇", lister=self.fake.list, reader=lambda e: BOARD)

        def runner(args):
            if args[0] == "show":
                return {"item": {"description": DESC, "status": "in_progress"}}
            raise RuntimeError("orca 오류 — item is already done")

        self.assertEqual(ip.flush(runner=runner), (0, ""))
        self.assertEqual(ip.pending(), [])

    def test_failed_board_keeps_last_block_with_note(self):
        ip.collect("봇", lister=self.fake.list, reader=lambda e: BOARD)
        seen = {}
        real = ip.refresh_status
        ip.refresh_status = lambda hubs, **k: seen.update(hubs=hubs, notes=k.get("extra_notes")) or {}
        self.addCleanup(setattr, ip, "refresh_status", real)

        def boom(e):
            raise TimeoutError("bd")

        res = ip.collect("봇", lister=self.fake.list, reader=boom)
        self.assertEqual(len(res["skipped"]), 1)
        self.assertEqual(len(seen["hubs"]), 1, "직전 칸 유지")
        self.assertIn("작업판 못 읽음", seen["notes"][0])

    def test_item_list_failure_still_refreshes_status(self):
        ip.collect("봇", lister=self.fake.list, reader=lambda e: BOARD)
        seen = {}
        real = ip.refresh_status
        ip.refresh_status = lambda hubs, **k: seen.update(hubs=hubs, notes=k.get("extra_notes")) or {}
        self.addCleanup(setattr, ip, "refresh_status", real)

        def down(*a, **k):
            raise RuntimeError("orca 꺼짐")

        with self.assertRaises(RuntimeError):
            ip.collect("봇", lister=down)
        self.assertEqual(len(seen["hubs"]), 1, "대기 표의 직전 칸 유지")
        self.assertIn("봇 항목 못 읽음", seen["notes"][0])

    def test_flush_skips_closed_status_from_show(self):
        ip.collect("봇", lister=self.fake.list, reader=lambda e: BOARD)
        calls = []
        runner = lambda a: calls.append(a[0]) or {"item": {"status": "done"}}  # noqa: E731
        self.assertEqual(ip.flush(runner=runner), (0, ""))
        self.assertEqual(calls, ["show"])
        self.assertEqual(ip.pending(), [])

    def test_flush_failure_keeps_other_items_going(self):
        with ip.queue() as q:
            for k in ("1", "2"):
                q[k] = {"epic": "e", "hub": "h", "block": "## 진행 (자동 갱신)", "hash": "h" + k, "written": ""}

        def runner(args):
            if args[1] == "1":
                raise RuntimeError("timeout")
            return {"item": {"description": DESC}} if args[0] == "show" else {}

        n, why = ip.flush(runner=runner)
        self.assertEqual(n, 1)
        self.assertIn("#1", why)
        self.assertEqual(ip.pending(), [], "실패 줄은 쉬는 동안 precheck 를 깨우지 않음")
        later = __import__("time").time() + ip.FAIL_BACKOFF_S
        self.assertEqual(ip.pending(later), ["1"], "쉰 뒤 재시도")

    def test_repeated_failure_folds_until_content_changes(self):
        with ip.queue() as q:
            q["1"] = {"epic": "e", "hub": "h", "block": "b", "hash": "h1", "written": ""}

        def runner(args):
            raise RuntimeError("timeout")

        for _ in range(ip.FAIL_LIMIT):
            with ip.queue() as q:
                q["1"]["fail_at"] = 0
            ip.flush(runner=runner)
        self.assertEqual(ip.pending(10 ** 12), [], "접은 칸은 시간이 지나도 깨우지 않음")
        with ip.queue() as q:
            q["1"] = {"epic": "e", "hub": "h", "block": "b2", "hash": "h2", "written": ""}
        self.assertEqual(ip.pending(), ["1"], "내용이 바뀌면 다시 시도")

    def test_prune_closed_reads_only(self):
        with ip.queue() as q:
            for k in ("1", "2"):
                q[k] = {"epic": "e", "hub": "h", "block": "b", "hash": "h" + k, "written": ""}
        calls = []

        def runner(args):
            calls.append(args[0])
            return {"item": {"status": "done" if args[1] == "1" else "in_progress"}}

        self.assertEqual(ip.prune_closed(runner), ["1"])
        self.assertEqual(set(calls), {"show"})
        self.assertEqual(ip.pending(), ["2"])


    def test_every_open_item_of_hub_gets_block(self):
        rows = self.fake.list()["items"] + [{"number": 9, "status": "needs_you", "version": 1, "title": "요청",
                                             "description": "참고\n- 허브: feat-shop"}]
        res = ip.collect("봇", lister=lambda *a: {"items": rows}, reader=lambda e: BOARD)
        self.assertEqual(sorted(res["changed"]), ["7", "9"])


if __name__ == "__main__":
    unittest.main()
