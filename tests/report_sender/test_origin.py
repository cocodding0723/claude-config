"""출처 줄('📌 요청: …') 시험: 장부 원문·카드 지시 칸·스레드 첫 메시지만·결정 카드 위치. 가짜 전송·가짜 bd 만 씀."""
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import hub_report  # noqa: E402
import report_sender  # noqa: E402
import request_origin  # noqa: E402

FAKE = os.path.join(HERE, "fake_notify.py")
BD = os.path.join(HERE, "fake_bd.py")
PARENT = "1699999999.000001"
ASK = "[인게임] 텐션업 버튼·세로 곡선 게이지 4차 시안 (LRM-610) 15시 빌드 후 묶음"


class LineTest(unittest.TestCase):
    def test_line_quotes_first_40_chars_with_date_and_ticket(self):
        got = request_origin.line(request_origin.from_task({"id": "T0295", "text": ASK, "received_at": "2026-11-16T11:35:49+09:00"}))
        self.assertEqual(got, f'📌 요청: "{ASK[:40]}…" — 2026-11-16 · LRM-610')

    def test_short_text_without_ticket_has_no_ellipsis(self):
        self.assertEqual(request_origin.line({"text": "버튼 \"정렬\"\n고쳐", "at": ""}), "📌 요청: \"버튼 '정렬' 고쳐\"")

    def test_card_request_reads_directive_section_verbatim(self):
        desc = "## 지시(사용자 원문 + 뒤 지시)\n- 탭 항목을 리스트로 바꿔줘\n- 뒤: 정렬 유지\n## 완료 기준\n- 끝"
        self.assertEqual(request_origin.card_request(desc), "탭 항목을 리스트로 바꿔줘 뒤: 정렬 유지")
        self.assertEqual(request_origin.card_request("## 지시\n- <사용자 원문>\n"), "")

    def test_card_with_ticket_prefers_ledger_row(self):
        rows = [{"id": "T0295", "text": ASK, "received_at": "2026-11-16T11:35:49+09:00"}]
        got = request_origin.from_card({"external_ref": "jira-LRM-610", "description": ""}, rows)
        self.assertEqual(got["task"], "T0295")


class SenderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = self.p = lambda n: os.path.join(self.dir.name, n)  # noqa: E731
        self.conf = report_sender.Conf(outbox=p("box.jsonl"), state=p("state.json"), notify=FAKE, ledger=p("ledger.tsv"), sync_state=p("sync.json"),
                                       sent=p("sent.jsonl"), log=p("log.txt"), backoff_s=0, bd=BD, board=p("board"), channels=p("channels.json"))
        for k, v in (("FAKE_DIR", self.dir.name), ("LRM_TASKS", p("tasks.jsonl"))):
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)
        with open(p("sync.json"), "w") as f:
            json.dump({"ts": PARENT, "channel": "C1"}, f)
        with open(p("tasks.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"id": "T0295", "text": ASK, "received_at": "2026-11-16T11:35:49+09:00", "hub": "ui-layer", "state": "진행"}, ensure_ascii=False) + "\n")

    def add(self, task="T0295", kind="info", text="진행 보고", **kw):
        hub_report.add(self.conf.outbox, hub_report.make_report(kw.pop("hub", "ui-layer"), task, kind, text, [], **kw), time.time(), False)

    def bodies(self):
        with open(self.p("calls.jsonl"), encoding="utf-8") as f:
            return [json.loads(ln)["args"][-1] for ln in f if "--quote" not in ln and "보고 스레드" not in ln]

    def test_origin_on_first_message_of_thread_only(self):
        self.add(text="첫 보고")
        self.add(text="둘째 보고")
        report_sender.run(self.conf)
        first, second = self.bodies()
        self.assertTrue(first.startswith('📌 요청: "[인게임] 텐션업'), first)
        self.assertIn("LRM-610", first.splitlines()[0])
        self.assertNotIn("📌", second)

    def test_decide_card_keeps_title_first(self):
        self.add(kind="decide", text="알림 시각 정하기\n배경: 화면마다 달라 하나로 맞춤\n용어: 푸시 — 앱 밖 알림",
                 options="1=오전 9시 => 출근 전 알림,2=오전 10시 => 출근 뒤 알림", recommend="1", decision_id="D-ORG1", no_doc=True)
        report_sender.run(self.conf)
        body = self.bodies()[0].splitlines()
        self.assertIn("알림 시각 정하기", body[0])
        self.assertTrue(body[1].startswith("📌 요청:"), body)

    def test_card_directive_used_when_ledger_has_no_task(self):
        with open(self.p("cards.json"), "w", encoding="utf-8") as f:
            json.dump({"lrm-x1": {"title": "작업", "description": "## 지시\n- 버튼 정렬 맞춰줘\n"}}, f, ensure_ascii=False)
        self.add(task="없음", card="lrm-x1", text="시작")
        report_sender.run(self.conf)
        self.assertTrue(any(b.startswith('📌 요청: "버튼 정렬 맞춰줘"') for b in self.bodies()), self.bodies())

    def test_no_origin_line_when_nothing_found(self):
        self.add(task="없음", text="그냥 보고")
        report_sender.run(self.conf)
        self.assertNotIn("📌", "\n".join(self.bodies()))


if __name__ == "__main__":
    unittest.main()
