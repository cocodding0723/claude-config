import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts"))
import item_progress as ip  # noqa: E402
import orca_item  # noqa: E402
import work_deadline as wd  # noqa: E402

NOW = 1_800_000_000.0


class Deadline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["LRM_HUB_DIR"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_are_owner_values(self):
        self.assertEqual([wd.set_deadline(k, k, now=NOW)["min"] for k in ("fix", "build", "coord")], [15, 60, 60])
        self.assertEqual(wd.set_deadline("x", "build", 5, now=NOW)["min"], 5)

    def test_overdue_rows_stable_text_and_alert_once(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)
        wd.set_deadline("feat-b", "coord", 90, now=NOW)
        rows = ip.overdue_rows(NOW + 20 * 60)
        self.assertEqual([(r.name, r.section, r.tags) for r in rows], [("feat-a", "red", ["시한 넘김"])])
        self.assertEqual(rows[0].what, ip.overdue_rows(NOW + 25 * 60)[0].what, "회차마다 같은 글")
        sent = []
        ok = lambda *a: sent.append(a) or True  # noqa: E731
        self.assertEqual(ip.deadline_alerts(NOW + 20 * 60, {}, None, ok), 0, "열린 기능 목록을 못 읽은 회차는 미룸")
        ip.deadline_alerts(NOW + 20 * 60, {}, {"feat-a", "feat-b"}, ok)
        ip.deadline_alerts(NOW + 22 * 60, {}, {"feat-a", "feat-b"}, ok)
        self.assertEqual(len(sent), 1, "같은 시한은 한 번만 알림")
        self.assertEqual(len(wd.rows()), 2, "넘겨도 지우지 않음")

    def test_failed_alert_retried(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)
        self.assertEqual(ip.deadline_alerts(NOW + 20 * 60, {}, {"feat-a"}, lambda *a: False), 0)
        self.assertEqual(ip.deadline_alerts(NOW + 21 * 60, {}, {"feat-a"}, lambda *a: True), 1, "실패하면 다음 회차 재시도")

    def test_owner_wait_board_skips_red_and_alert(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)
        hubs = {"feat-a": "- 상태: 🟡 사용자 답 기다림\n- 지금 단계: 3 구현"}
        self.assertEqual(ip.overdue_rows(NOW + 3600, {"feat-a"}, hubs), [])
        self.assertEqual(ip.deadline_alerts(NOW + 3600, hubs, {"feat-a"}, lambda *a: True), 0)
        st = lambda now: {"feat-a": "stage:build"}  # noqa: E731
        ip.deadline_upkeep(NOW + 3600, hubs, st, lambda: set(), lambda *a: True)
        go = {"feat-a": "- 상태: 🟢 진행"}
        sent = []
        ip.deadline_upkeep(NOW + 3 * 3600, go, st, lambda: set(), lambda *a: sent.append(1) or True)
        self.assertEqual((sent, ip.overdue_rows(NOW + 3 * 3600, {"feat-a"}, go)), ([], []), "답 직후는 시한 새로 시작")
        ip.deadline_upkeep(NOW + 3 * 3600 + 11 * 60, go, st, lambda: set(), lambda *a: sent.append(1) or True)
        self.assertEqual(sent, [1], "다시 시한을 넘기면 알림")

    def test_decide_report_holds_deadline_while_board_green(self):
        wd.set_deadline("feat-a", "coord", 60, now=NOW)
        go = {"feat-a": "- 상태: 🟢 진행"}
        st = lambda now: {"feat-a": "stage:build"}  # noqa: E731
        sent = []
        up = lambda t, asked: ip.deadline_upkeep(t, go, st, lambda: set(), lambda *a: sent.append(1) or True, lambda: asked)  # noqa: E731
        up(NOW + 600, {"feat-a": NOW + 300})
        up(NOW + 3000, {"feat-a": NOW + 300})
        self.assertEqual((sent, ip.overdue_rows(NOW + 3000, {"feat-a"}, go)), ([], []), "결정 보고 뒤 대기 중")
        up(NOW + 300 + 3700, {"feat-a": NOW + 300})
        up(NOW + 300 + 3700 + 3601, {"feat-a": NOW + 300})
        self.assertEqual(sent, [1], "대기 인정 1시간 뒤엔 새로 시작한 시한으로 다시 감시")

    def test_worker_alert_waits_for_worker_list(self):
        wd.set_deadline("worker:ctx_1", "fix", 5, now=NOW)
        ok = lambda *a: True  # noqa: E731
        self.assertEqual(ip.deadline_alerts(NOW + 600, {}, set(), ok, None), 0, "목록을 못 읽으면 미룸")
        self.assertEqual(ip.deadline_alerts(NOW + 600, {}, set(), ok, set()), 0, "끝난 작업자는 알리지 않음")
        self.assertEqual(ip.deadline_alerts(NOW + 600, {}, set(), ok, {"ctx_1"}), 1)

    def test_extend_during_send_is_not_marked(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)

        def send(r, *a):
            wd.set_deadline("feat-a", "coord", 30, now=NOW + 1200)
            return True

        self.assertEqual(ip.deadline_alerts(NOW + 1200, {}, {"feat-a"}, send), 0)
        self.assertNotIn("alerted", wd.rows()[0], "늘린 새 시한은 다시 넘기면 알림")

    def test_alert_text_fits_warn_limit(self):
        calls = []

        class P:
            returncode = 0

        board = "- 지금 단계: " + "가" * 300 + "\n- 남은 카드: 9"
        self.assertTrue(ip.deadline_alert({"name": "feat-a", "kind": "coord"}, "구현 시한", board, run=lambda c, **k: calls.append(c) or P()))
        text = calls[0][calls[0].index("--text") + 1]
        self.assertLessEqual(len(text.splitlines()), 3)
        self.assertLessEqual(len(text), 400)

    def test_alert_wraps_paths_and_stops_on_reject(self):
        import hub_report

        text = ip._code("docs/plan.html 상점 / 우편함")
        self.assertEqual(text, "`docs/plan.html 상점 / 우편함`")

        class P:
            returncode, stderr = 2, "거부"

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(ip.deadline_alert({"name": "worker:ctx_1", "show": "작업자 x"}, "시한", "", run=lambda c, **k: P()), "본문 거부는 되풀이하지 않음")
        calls = []

        class Ok:
            returncode, stderr = 0, ""

        r = wd.set_deadline("worker:ctx_9", "fix", now=NOW, hub="feat-shop", show="작업자 docs/plan.html 상점 / 우편함")
        ip.deadline_alert(r, "구현 시한 60분 넘김(마감 10:00)", "- 지금 단계: 3 구현 hubs/x.py", run=lambda c, **k: calls.append(c) or Ok())
        body = calls[0][calls[0].index("--text") + 1]
        self.assertEqual(calls[0][calls[0].index("--hub") + 1], "feat-shop", "작업자 알림은 띄운 허브 흐름으로")
        hub_report.make_report("feat-shop", "없음", "warn", body, [])
        cmd = body.splitlines()[-1].split("`")[1].split()
        self.assertEqual(wd.main(cmd[1:-1] + ["5"]), 0, "알림의 늘리기 명령이 그대로 실행됨")
        self.assertEqual([(x["min"], x.get("hub"), x.get("show")) for x in wd.rows() if x["name"] == "worker:ctx_9"],
                         [(5, "feat-shop", "작업자 docs/plan.html 상점 / 우편함")], "늘려도 소속·표시 이름 유지")

    def test_prune_closed_hub_and_stale_worker(self):
        wd.set_deadline("feat-open", "coord", 10, now=NOW)
        wd.set_deadline("feat-gone", "coord", 10, now=NOW)
        wd.set_deadline("worker:1-1", "fix", 15, now=NOW, show="작업자 같은 일")
        wd.set_deadline("worker:2-2", "fix", 15, now=NOW, show="작업자 같은 일")
        self.assertEqual([r.name for r in ip.overdue_rows(NOW + 3600, {"feat-open"})], ["feat-open", "작업자 같은 일", "작업자 같은 일"])
        self.assertEqual(sorted(wd.prune(NOW + 3600, {"feat-open"})), ["feat-gone"])
        self.assertEqual(sorted(wd.prune(NOW + (wd.STALE_H + 1) * 3600, {"feat-open"})), ["worker:1-1", "worker:2-2"])
        self.assertEqual([r["name"] for r in wd.rows()], ["feat-open"])

    def test_keep_does_not_reset_running_deadline(self):
        wd.set_deadline("feat-a", "coord", 180, now=NOW)
        self.assertEqual(wd.set_deadline("feat-a", "coord", now=NOW + 600, keep=True)["min"], 180)
        self.assertEqual(wd.rows()[0]["start"], NOW)

    def test_ended_worker_pruned_by_dispatch(self):
        wd.set_deadline("worker:ctx_live", "fix", now=NOW)
        wd.set_deadline("worker:ctx_done", "fix", now=NOW)
        self.assertEqual(wd.prune(NOW + 60, None, set()), [], "조회 뒤 막 생긴 줄은 목록에 없어도 둠")
        self.assertEqual(wd.prune(NOW + 180, None, {"ctx_live"}), ["worker:ctx_done"], "짧은 시한 작업자도 넘기기 전에 정리")
        self.assertEqual(wd.prune(NOW + 1800, None, None), [], "목록을 못 읽으면 마감 전 작업자는 둠")
        self.assertEqual(wd.prune(NOW + 10 * 3600, None, {"ctx_live"}), [], "살아 있다고 확인된 작업자는 오래돼도 둠")
        self.assertEqual(wd.prune(NOW + 10 * 3600, None, None), ["worker:ctx_live"], "목록을 못 읽으면 마감 + 6시간 뒤 정리")

    def test_restage_restarts_coord_deadline(self):
        wd.set_deadline("feat-a", "coord", 60, now=NOW)
        self.assertEqual(wd.restage({"feat-a": "stage:understand"}, NOW + 600), [])
        wd.mark_alerted("feat-a", NOW + 3700)
        self.assertEqual(wd.restage({"feat-a": "stage:build"}, NOW + 3800), ["feat-a"])
        r = wd.rows()[0]
        self.assertEqual((r["start"], r["stage"], "alerted" in r), (NOW + 3800, "stage:build", False))
        wd.set_deadline("feat-a", "coord", 10, now=NOW + 7500)
        wd.restage({"feat-a": "stage:verify"}, NOW + 8000)
        self.assertEqual(wd.rows()[0]["min"], 60, "늘린 분은 그 단계만, 다음 단계는 기본 분")
        self.assertEqual(wd.main(["set", "--name", "feat-a", "--kind", "coord", "--min", "120", "--base"]), 0)
        wd.restage({"feat-a": "stage:build"}, NOW + 9000)
        self.assertEqual(wd.rows()[0]["min"], 120, "--base 는 이후 단계도")

    def test_upkeep_keeps_intake_hub_and_alerts_after_prune(self):
        wd.set_deadline("feat-intake", "coord", 10, now=NOW)
        wd.set_deadline("worker:ctx_done", "fix", now=NOW)
        sent = []
        res = ip.deadline_upkeep(NOW + 3600, {}, lambda now: {"feat-intake": "stage:intake"}, lambda: set(), lambda *a: sent.append(a[0]["name"]) or True)
        self.assertEqual((res["gone"], sent), (["worker:ctx_done"], []), "끝난 작업자는 지우고, 접수(사용자 차례) 단계는 알리지 않음")
        self.assertEqual(ip.overdue_rows(NOW + 3600, {"feat-intake"}), [], "사용자 차례 단계는 빨강도 아님")
        ip.deadline_upkeep(NOW + 3700, {}, lambda now: {"feat-intake": "stage:build"}, lambda: set(), lambda *a: sent.append(a[0]["name"]) or True)
        ip.deadline_upkeep(NOW + 3700 + 3601, {}, lambda now: {"feat-intake": "stage:build"}, lambda: set(), lambda *a: sent.append(a[0]["name"]) or True)
        self.assertEqual(sent, ["feat-intake"], "진행 단계로 넘어가 시한을 넘기면 알림")

    def test_hub_row_key_merges_with_other_hub_rows(self):
        wd.set_deadline("feat-a", "coord", 10, now=NOW)
        wd.set_deadline("worker:ctx_1", "fix", now=NOW, show="작업자 x")
        self.assertEqual(sorted(r.key for r in ip.overdue_rows(NOW + 3600)), ["feat-a", "work:worker:ctx_1"])

    def test_decision_expiry_ignores_work_rows(self):
        wd.set_deadline("feat-a", "fix", now=NOW - 3600)
        with orca_item._locked(orca_item.DEADLINES) as dl:
            dl["42"] = {"did": "D-1", "default": 1, "label": "가", "due": NOW - 1}
        self.assertEqual([k for k, _ in orca_item.due(NOW)], ["42"])

    def test_show_drops_broken_bytes(self):
        broken = "작업자 " + "가".encode()[:2].decode("utf-8", "surrogateescape")
        self.assertEqual(wd.set_deadline("worker:ctx_1", "fix", now=NOW, show=broken)["show"], "작업자 ")

    def test_cli_rejects_negative_minutes(self):
        self.assertEqual(wd.main(["set", "--name", "a", "--kind", "fix", "--min", "-1"]), 2)


if __name__ == "__main__":
    unittest.main()
