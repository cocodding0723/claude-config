"""orca_item 시험: 가짜 orca 로 drain 이 실패한 줄을 건너뛰어 목록에 두고(2회면 오너 확인 항목), 닫힌 항목엔 새 항목을 붙이며, decide 는 needs-you 로 감.
FEATURE_BOT 이 있으면 feat-* 허브 보고만 feature 흐름으로 나뉘고, 켜고 끌 때 같은 보고를 두 번 옮기지 않음."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts")
FAKE = """#!/bin/sh
echo "$@" >> "$LOG"
case "$*" in *"$FAIL_ON"*) [ -n "$FAIL_ON" ] && { echo '{"ok":false,"error":{"message":"x"}}'; exit 1; } ;; esac
case "$*" in "bot item show"*) printf '{"ok":true,"result":{"item":{"uid":"it-1","status":"%s"}}}\n' "${SHOW_STATUS:-in-progress}"; exit 0 ;; esac
printf '{"ok":true,"result":{"item":{"uid":"%s","number":1}}}\n' "${NEW_UID:-it-1}"
"""


class DrainTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        p = lambda n: os.path.join(self.d.name, n)  # noqa: E731
        with open(p("orca"), "w") as f:
            f.write(FAKE)
        os.chmod(p("orca"), 0o755)
        self.env = {**os.environ, "LOG": p("log"), "LRM_HUB_DIR": self.d.name, "LRM_REPORT_OUTBOX": p("box.jsonl"),
                    "LRM_REPORT_SINK": "orca", "ORCA_BIN": p("orca"), "FAIL_ON": "",
                    "LRM_FEATURE_BOT": "", "LRM_APPROVAL_NOW": "12:05"}  # 이 컴퓨터 values.env 의 FEATURE_BOT 과 무관하게 꺼진 상태에서 시작
        self.p = p

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, *args], env=env or self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def report(self, text, kind="info", hub="ui-layer"):
        self.assertEqual(self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", hub, "--task", "T0012", "--kind", kind, "--text", text).returncode, 0)

    def item(self, *args, env=None):
        return self.cli(os.path.join(SCRIPTS, "orca_item.py"), *args, env=env)

    def log(self):
        with open(self.p("log")) as f:
            return f.read().splitlines()

    def sent(self, text):
        return sum(text in ln for ln in self.log() if ln.startswith("bot item comment"))

    def test_drain_moves_once_and_creates_item_once(self):
        self.assertEqual(self.item("pending").returncode, 1)
        self.report("첫 줄")
        self.report("둘째 줄")
        self.assertEqual(self.item("pending").returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 0건")
        self.assertEqual(self.item("pending").returncode, 1)
        log = self.log()
        self.assertEqual(sum(ln.startswith("bot item add") for ln in log), 1)
        self.assertEqual(sum(ln.startswith("bot item comment it-1") for ln in log), 2)

    def fails(self):
        with open(self.p("orca-drain-fail-main.json")) as f:
            return json.load(f)["lines"]

    def age_fails(self):
        d = self.fails()
        for v in d.values():
            v["at"] -= 3600  # 쉬는 시간 지남
        with open(self.p("orca-drain-fail-main.json"), "w") as f:
            json.dump({"lines": d}, f)

    def test_failure_skips_line_and_continues(self):
        """한 줄 실패로 큐 전체가 멈추지 않음: 실패 줄은 목록에 두고 다음 줄을 옮김"""
        self.report("첫 줄")
        self.report("둘째 줄")
        self.report("셋째 줄")
        r = self.item("drain", env={**self.env, "FAIL_ON": "둘째"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("실패", r.stdout)
        with open(self.p("orca-drain.json")) as f:
            self.assertEqual(json.load(f)["done"], 3)
        self.assertEqual(self.sent("셋째"), 1)
        self.assertEqual(list(self.fails()), ["1"])
        self.assertEqual(self.item("pending").returncode, 1)  # 쉬는 중
        self.age_fails()
        self.assertEqual(self.item("pending").returncode, 0)
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 1건")
        self.assertFalse(os.path.exists(self.p("orca-drain-fail-main.json")))

    def test_same_line_failing_twice_raises_one_owner_item(self):
        self.report("첫 줄")
        self.item("drain")
        self.report("막힌 줄")
        bad = {**self.env, "FAIL_ON": "막힌"}
        self.assertEqual(self.item("drain", env=bad).returncode, 1)
        self.age_fails()
        self.assertEqual(self.item("drain", env={**bad, "FAIL_ON": "comment it-1 --text [info] 막힌"}).returncode, 1)
        self.assertFalse(os.path.exists(self.p("orca-drain-fail-main.json")))  # 재시도 접음
        adds = [ln for ln in self.log() if ln.startswith("bot item add") and "[확인]" in ln]
        self.assertEqual(len(adds), 1)
        self.assertTrue(any(ln.startswith("bot item set it-1 --status needs-you") for ln in self.log()))
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 0건")

    def test_closed_target_item_gets_new_item(self):
        """주제 항목이 완료면 새 항목을 만들어 붙이고 주제 표를 바꿈"""
        self.report("첫 줄")
        self.item("drain")
        self.report("둘째 줄")
        closed = {**self.env, "FAIL_ON": "comment it-1", "SHOW_STATUS": "done", "NEW_UID": "it-2"}
        r = self.item("drain", env=closed)
        self.assertEqual(r.stdout.strip(), "옮김 1건", r.stdout)
        self.assertTrue(any(ln.startswith("bot item comment it-2 --text [info] 둘째") for ln in self.log()))
        with open(self.p("orca-items.json")) as f:
            self.assertIn("it-2", json.load(f).values())

    def test_open_target_failure_is_not_replaced(self):
        self.report("첫 줄")
        self.item("drain")
        self.report("둘째 줄")
        r = self.item("drain", env={**self.env, "FAIL_ON": "comment it-1", "NEW_UID": "it-2"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(sum(ln.startswith("bot item add") for ln in self.log()), 1)

    def ask_card(self, text, did, opts="1=승인 => 진행,2=거절 => 멈춤"):
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "ui-layer", "--task", "T0012", "--kind", "decide",
                     "--text", f"{text}\n배경: 시험용 작업 브랜치에서 승인 등급 확인 중\n용어: 없음", "--options", opts, "--recommend", "1", "--decision-id", did, "--reversible", "어려움", "--no-doc")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_owner_decision_deferred_outside_batch_window(self):
        """사장님 승인 건(병합)은 12:00·18:00 밖이면 질문(needs-you) 없이 결재 대기열에 쌓임"""
        off = {**self.env, "LRM_APPROVAL_NOW": "15:00"}
        self.ask_card("dev 로 병합할까", "D-MRG9")
        self.assertEqual(self.item("drain", env=off).returncode, 0)
        self.assertFalse(any("needs-you" in ln for ln in self.log()))
        with open(self.p("approval-queue.json")) as f:
            self.assertEqual([v["did"] for v in json.load(f).values()], ["D-MRG9"])

    def test_routine_decision_auto_approved_and_logged(self):
        """일상 승인(dev 받기)은 질문 없이 추천안 진행 + 사후 보고 기록"""
        self.ask_card("dev 받기 병합 진행할까", "D-SYNC1")
        self.assertEqual(self.item("drain").returncode, 0)
        self.assertFalse(any("needs-you" in ln for ln in self.log()))
        self.assertEqual(self.sent("[자동 진행] D-SYNC1"), 1)
        with open(self.p("approval-auto.jsonl")) as f:
            self.assertIn("D-SYNC1", f.read())

    def test_feature_bot_from_values_splits_feature_hub_reports(self):
        with open(self.p("values.env"), "w") as f:
            f.write("CHAT=slack\nFEATURE_BOT=개발봇\n")
        on = {k: v for k, v in self.env.items() if k != "LRM_FEATURE_BOT"}
        on["CLAUDE_CONFIG_VALUES"] = self.p("values.env")
        self.report("통합 몫")
        self.report("기능 몫", hub="feat-mail")
        self.assertEqual(self.item("drain", env=on).stdout.strip(), "옮김 1건")
        self.assertEqual(self.item("pending", "--stream", "feature", env=on).returncode, 0)
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 1건")
        self.assertEqual(self.item("pending", env=on).returncode, 1)
        self.assertEqual(self.item("pending", "--stream", "feature", env=on).returncode, 1)
        self.assertEqual((self.sent("통합 몫"), self.sent("기능 몫")), (1, 1))
        for name in ("orca-items.json", "orca-items-feature.json"):  # 같은 주제라도 봇마다 항목을 따로 만듦
            with open(self.p(name)) as f:
                self.assertIn("task:T0012", json.load(f))

    def test_off_feature_stream_moves_nothing(self):
        self.report("기능 몫", hub="feat-mail")
        self.assertEqual(self.item("pending", "--stream", "feature").returncode, 1)
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 1건")

    def test_switching_on_and_off_never_sends_twice(self):
        on = {**self.env, "LRM_FEATURE_BOT": "개발봇"}
        self.report("켜기 전", hub="feat-mail")
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 1건")
        self.report("켠 뒤", hub="feat-mail")
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 1건")
        self.assertEqual(self.item("drain", env=on).stdout.strip(), "옮김 0건")
        self.report("끈 뒤", hub="feat-mail")
        self.assertEqual(self.item("drain").stdout.strip(), "옮김 1건")
        self.assertEqual([self.sent(t) for t in ("켜기 전", "켠 뒤", "끈 뒤")], [1, 1, 1])

    def card_report(self, card, text, kind="info", env=None):
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "feat-mail", "--task", "없음", "--kind", kind, "--card", card, "--text", text, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_notices_never_create_items(self):
        """작업 공간 시작·기능 시작·끝 알림은 항목을 만들지 않고 기능 항목 댓글로만(12-07)"""
        on = {**self.env, "LRM_FEATURE_BOT": "개발봇"}
        self.card_report("lrm-1", "기능 시작: `우편함`", env=on)
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 1건")
        self.assertFalse(os.path.exists(self.p("log")))  # 기능 항목이 없으면 orca 를 부르지 않고 버림
        self.card_report("lrm-1", "설계 확정", env=on)  # 기능 항목 생김
        self.card_report("lrm-1.2", "작업 공간 시작: `gapbase` (브랜치 `feat/x`)", env=on)
        self.card_report("lrm-1.2", "끝. 이후 답은 기능 코디네이터가 받음", env=on)
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 3건")
        with open(self.p("orca-items-feature.json")) as f:
            self.assertEqual(list(json.load(f)), ["card:lrm-1"])
        self.assertEqual(sum(ln.startswith("bot item add") for ln in self.log()), 1)
        self.assertEqual((self.sent("[알림] 작업 공간 시작"), self.sent("[알림] 끝. 이후 답은")), (1, 1))

    def test_feature_end_closes_feature_and_child_items(self):
        on = {**self.env, "LRM_FEATURE_BOT": "개발봇"}
        with open(self.p("orca-items-feature.json"), "w") as f:
            json.dump({"card:lrm-1": "it-1", "card:lrm-1.2": "it-7", "card:lrm-10": "it-9"}, f)
        self.card_report("lrm-1", "기능 마무리: 남은 카드 0개·미머지 브랜치 0개", kind="done", env=on)
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 1건")
        done = [ln for ln in self.log() if ln.startswith("bot item done")]
        self.assertEqual(sorted(ln.split()[3] for ln in done), ["it-1", "it-7"])
        with open(self.p("orca-items-feature.json")) as f:
            self.assertEqual(json.load(f), {"card:lrm-10": "it-9"})

    def test_card_records_of_one_feature_share_feature_item(self):
        """board_mirror 보고(card=기능 카드, mirror_card=하위 카드)는 feature 흐름으로 기능 카드 항목 하나에 댓글로 쌓임"""
        on = {**self.env, "LRM_FEATURE_BOT": "개발봇"}
        for i, child in enumerate(("lrm-1.1", "lrm-1.2")):
            code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import hub_report as r; "
                    "rep = r.make_report('feat-mail', r.NO_TASK, 'info', sys.argv[2], [], card='lrm-1', strict=False); "
                    "rep.update(mirror_ids=['x'], mirror_card=sys.argv[3]); "
                    "r.add(r.outbox_path(), rep, time.time(), False, stage=True)")
            r = self.cli("-c", code, SCRIPTS, f"카드 기록 {i}", child, env=on)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.item("drain", env=on).stdout.strip(), "옮김 0건")
        self.assertEqual(self.item("drain", "--stream", "feature", env=on).stdout.strip(), "옮김 2건")
        with open(self.p("orca-items-feature.json")) as f:
            self.assertEqual(list(json.load(f)), ["card:lrm-1"])
        log = self.log()
        self.assertEqual(sum(ln.startswith("bot item add") for ln in log), 1)
        self.assertEqual(sum(ln.startswith("bot item comment it-1") for ln in log), 2)

    def test_plain_title_and_reference_description(self):
        """12-07 제목: '<기능 한글 이름>: <무슨 일>', 내부 기호는 설명 참고 칸으로"""
        on = {**self.env, "LRM_FEATURE_BOT": "개발봇"}
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "feat-rival-ingame", "--task", "없음", "--kind", "info",
                     "--card", "lrm-hbrz", "--text", "기능 시작: `라이벌 인게임` (통합 브랜치 `x`)", env=on)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "feat-rival-ingame", "--task", "없음", "--kind", "info",
                     "--card", "lrm-hbrz.23", "--text", "결과창 판정 조건 작업 시작 lrm-hbrz.23", env=on)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.item("drain", "--stream", "feature", env=on)
        adds = [ln for ln in self.log() if ln.startswith("bot item add")]
        self.assertTrue(adds[-1].startswith("bot item add --title 라이벌 인게임: 결과창 판정 조건 작업 시작 --status"), adds[-1])
        self.assertIn("- 허브: feat-rival-ingame", self.log())
        self.assertNotIn("lrm-hbrz", adds[-1].split("--description")[0])

    def test_approval_title_names_repo_and_pr(self):
        sys.path.insert(0, SCRIPTS)
        import orca_item
        rep = {"hub": "hook-approval", "topic": "approval:D-MRG104",
               "text": "PR #104 병합 승인\n배경: x\nPR: cocodding0723/claude-config#104 「Unity 자리 셈」 (open)"}
        self.assertEqual(orca_item.plain_title(rep, "PR #104 병합 승인"), "claude-config PR #104 병합 승인: Unity 자리 셈")

    def test_needs_you_options(self):
        r = self.item("needs-you", "it-1", "--ask", "어느 쪽?", "--option", "가 | 결과a", "--option", "나", "--recommended", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("set it-1 --status needs-you --ask 어느 쪽? --option 가 | 결과a --option 나 --recommended 1", "\n".join(self.log()))

    def decide(self, did, reversible, ws):
        args = ["add", "--hub", "ui-layer", "--task", "T0012", "--kind", "decide", "--text", "배치 순서 고르기\n배경: 목록 화면 개편 중, 두 배치 모두 가능해 하나로 정함\n용어: 없음",
                "--options", "1=가 => 가로 진행,2=나 => 나로 진행", "--recommend", "1", "--decision-id", did, "--no-doc", "--card", "lrm-9", "--ws", ws]
        if reversible:
            args += ["--reversible", reversible]
        return self.cli(os.path.join(SCRIPTS, "hub_report.py"), *args)

    def test_reversible_decision_gets_deadline_and_expires_to_default(self):
        ws = self.p("ws")
        os.makedirs(ws)
        self.assertEqual(self.decide("D-DL1", "보통", ws).returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        ask = [ln for ln in self.log() if "--status needs-you" in ln][0]
        self.assertIn("답 없으면 1번", ask)
        self.assertEqual(self.item("pending").returncode, 1, "기한 전에는 할 일 없음")
        with open(self.p("orca-deadlines.json")) as f:
            dl = json.load(f)
        dl["it-1"]["due"] = 0  # 기한 지남
        with open(self.p("orca-deadlines.json"), "w") as f:
            json.dump(dl, f)
        self.assertEqual(self.item("pending").returncode, 0, "기한 지난 결정이 있으면 자동화가 깸")
        r = self.item("drain")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("기한 진행 1건", r.stdout)
        self.assertTrue(any("--status in-progress" in ln and "1번(가)으로 진행함" in ln for ln in self.log()))
        with open(os.path.join(ws, "decisions.tsv")) as f:
            rows = f.read().splitlines()
        self.assertIn("D-DL1 1번(가)", rows[-1])
        self.assertIn("기한 지나 기본안", rows[-1])
        self.assertEqual(self.item("pending").returncode, 1, "한 번만 처리")

    def test_merge_and_irreversible_decisions_have_no_deadline(self):
        ws = self.p("ws")
        os.makedirs(ws)
        self.assertEqual(self.decide("D-MRG1", None, ws).returncode, 0, "병합은 되돌리기 값 없이도 보냄")
        self.assertEqual(self.decide("D-DL2", "어려움", ws).returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        asks = [ln for ln in self.log() if "--status needs-you" in ln]
        self.assertEqual(len(asks), 2)
        self.assertFalse(any("기한" in ln for ln in asks))
        self.assertFalse(os.path.exists(self.p("orca-deadlines.json")))

    def test_blocking_decision_warns_once_after_wait(self):
        ws = self.p("ws")
        os.makedirs(ws)
        self.assertEqual(self.decide("D-MRG2", None, ws).returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        self.assertEqual(self.item("pending").returncode, 1, "경고 시각 전에는 할 일 없음")
        with open(self.p("orca-waits.json")) as f:
            wl = json.load(f)
        wl["it-1"]["due"] = 0
        with open(self.p("orca-waits.json"), "w") as f:
            json.dump(wl, f)
        self.assertEqual(self.item("pending").returncode, 0)
        self.assertEqual(self.item("drain").returncode, 0)
        warns = [ln for ln in self.log() if "[대기 경고] D-MRG2" in ln]
        self.assertEqual(len(warns), 1)
        self.assertFalse(any(ln.startswith("bot item set") and "--status in-progress" in ln for ln in self.log()), "기본안으로 진행하지 않음")
        self.assertEqual(self.item("pending").returncode, 1, "한 번만 경고")

    def test_decision_without_reversible_rejected(self):
        r = self.decide("D-DL3", None, self.d.name)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--reversible", r.stderr)

    def test_doc_attaches_images_and_links_originals(self):
        """문서 보고: 이미지·영상 썸네일은 --file 로 붙고, PDF 는 첨부 없이 원본 경로 줄로만 남음"""
        png, pdf, mp4 = self.p("before.png"), self.p("결과.pdf"), self.p("smoke.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=160x120", mp4], check=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=64x64", "-frames:v", "1", png], check=True)
        with open(pdf, "w") as f:
            f.write("x")
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "ui-layer", "--task", "T0012", "--kind", "doc",
                     "--text", "우편함 개편 문서\n받기 버튼이 한 곳으로 모임", "--file", png, "--file", pdf, "--file", mp4)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.item("drain").returncode, 0)
        line = "\n".join(self.log())  # 본문 개행으로 가짜 orca 기록이 여러 줄로 나뉨
        self.assertIn("before.png", line)
        self.assertIn("smoke-thumb.png", line)
        self.assertIn("원본: " + pdf, line)
        self.assertNotIn("--file " + pdf, line)

    def doc_with_deleted_original(self):
        """원본 작업 공간이 지워진 문서 보고 → (보고 id, 사본 경로)"""
        md = self.p("plan.md")
        with open(md, "w") as f:
            f.write("계획")
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "ui-layer", "--task", "T0012", "--kind", "doc",
                     "--text", "계획 문서", "--file", md)
        self.assertEqual(r.returncode, 0, r.stderr)
        os.remove(md)
        with open(self.p("box.jsonl")) as f:
            rep = json.loads(f.read().splitlines()[-1])
        return rep["id"], os.path.join(self.d.name, "outbox-files", rep["id"], "0", "plan.md")

    def test_deleted_original_falls_back_to_outbox_copy(self):
        _, copy = self.doc_with_deleted_original()
        self.assertTrue(os.path.isfile(copy))
        self.assertEqual(self.item("drain").returncode, 0)
        line = "\n".join(self.log())
        self.assertIn("원본: " + copy, line)
        self.assertNotIn(self.p("plan.md") + "\n", line + "\n")

    def test_missing_attachment_does_not_block_queue(self):
        rid, copy = self.doc_with_deleted_original()
        os.remove(copy)
        self.report("다음 보고")
        self.assertEqual(self.item("drain").returncode, 0)
        line = "\n".join(self.log())
        self.assertIn("첨부 없음: plan.md", line)
        self.assertNotIn("원본: ", line)
        self.assertEqual(self.sent("다음 보고"), 1)

    def test_doc_without_file_is_rejected(self):
        r = self.cli(os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "ui-layer", "--task", "T0012", "--kind", "doc", "--text", "문서")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
