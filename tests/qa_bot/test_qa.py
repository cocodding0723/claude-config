#!/usr/bin/env python3
"""QA 봇(/qa) 시험: 가짜 Slack·Jira 로 열기 제한·창 검사·검수 흐름(발급·보완·반려)·권한을 확인. 네트워크 없음."""
import io
import json
import os
import sys
import threading
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_bot  # noqa: E402
import qa_form  # noqa: E402
import qa_jira  # noqa: E402
import qa_team  # noqa: E402

for _name in ("slack_sdk", "slack_sdk.socket_mode", "slack_sdk.socket_mode.response"):  # 수신기 import 용 가짜. 네트워크·SDK 없이 시험
    sys.modules.setdefault(_name, types.ModuleType(_name))
sys.modules["slack_sdk"].WebClient = object
sys.modules["slack_sdk"].socket_mode = sys.modules["slack_sdk.socket_mode"]
sys.modules["slack_sdk.socket_mode"].SocketModeClient = object
sys.modules["slack_sdk.socket_mode.response"].SocketModeResponse = lambda envelope_id, payload=None: ("ack", envelope_id, payload)
import qa_socket  # noqa: E402

CONF = json.load(open(os.path.join(HERE, "../../hubs/qa-bot.json"), encoding="utf-8"))
CONF.update(channel="CQA", version_cmd="echo 1.4.2 \\(312\\)",
            screens=[{"id": "main", "label": "메인"}, {"id": "etc", "label": "기타"}])  # 배포 설정은 화면 목록이 비어 있어 시험용 값 주입
ME, TEAM_U, OUT_U = "UME", "UTEAM", "UOUT"


class Web:
    def __init__(self):
        self.calls, self.n = [], 0

    def _ts(self):
        self.n += 1
        return f"{self.n}.0"

    def __getattr__(self, name):
        def f(**kw):
            self.calls.append((name, kw))
            if name == "chat_postMessage":
                return {"ts": self._ts()}
            if name == "usergroups_list":
                return {"usergroups": [{"id": "S1", "handle": "연키팀"}]}
            if name == "usergroups_users_list":
                return {"users": [ME, TEAM_U]}
            if name == "files_info":
                return {"file": {"permalink": "https://x/f", "name": "a.png", "size": 3, "url_private_download": "https://x/d"}}
            return {}
        return f

    def named(self, name):
        return [kw for n, kw in self.calls if n == name]


class FakeJira:
    ready = True

    def __init__(self, fail=False):
        self.created, self.fail, self.comments = [], fail, []

    def create(self, title, desc, prio):
        if self.fail:
            raise qa_jira.JiraError("HTTPError 401")
        self.created.append((title, desc, prio))
        return "LRM-900"

    def attach(self, key, name, data):
        pass

    def comment(self, key, text):
        self.comments.append((key, text))

    def link(self, key):
        return "https://j/browse/" + key


def values(**over):
    base = {"area": {"v": {"selected_option": {"value": "매점"}}},
            "symptoms": {"v": {"selected_options": [{"value": "block"}]}},
            "summary": {"v": {"value": "구매 버튼 반응 없음"}}, "steps": {"v": {"value": "1. 매점\n2. 구매"}},
            "rate": {"v": {"selected_option": {"value": "항상"}}}, "expected": {"v": {"value": "구매됨"}},
            "actual": {"v": {"value": "반응 없음"}}, "version": {"v": {"value": "1.4.2 (312)"}},
            "device": {"v": {"value": "S23"}}, "files": {"v": {"files": [{"id": "F1"}]}}}
    base.update(over)
    return base


class QaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.web, self.jira = Web(), FakeJira()
        self.bot = qa_bot.QaBot(self.web, CONF, qa_team.Team(self.web, "연키팀"), self.jira,
                                qa_bot.Store(self.tmp), ME, "tok-test", lambda m: None)
        self.bot.download = lambda ids: [("a.png", b"img")]

    def run_req(self, kind, payload):
        self.assertTrue(self.bot.claims(kind, payload))
        body, after = self.bot.handle(kind, payload)
        if after:
            after()
        return body

    def command(self, user=TEAM_U, ch="CQA"):
        return self.run_req("slash_commands", {"command": "/qa", "user_id": user, "channel_id": ch, "trigger_id": "T"})

    def submit(self, user=TEAM_U, qid=0, vals=None):
        return self.run_req("interactive", {"type": "view_submission", "user": {"id": user}, "view": {
            "callback_id": qa_form.CALLBACK, "private_metadata": json.dumps({"qid": qid}), "state": {"values": vals or values()}}})

    def click(self, bid, aid, user=ME):
        return self.run_req("interactive", {"type": "block_actions", "user": {"id": user}, "trigger_id": "T",
                                            "actions": [{"block_id": bid, "action_id": aid}]})

    def reason(self, qid, act, text, user=ME):
        return self.run_req("interactive", {"type": "view_submission", "user": {"id": user}, "view": {
            "callback_id": qa_bot.REASON_CB, "private_metadata": json.dumps({"qid": qid, "act": act}),
            "state": {"values": {"reason": {"v": {"value": text}}}}}})

    def status(self, qid=1):
        return self.bot.store.get(qid).get("status")

    def test_open_only_in_qa_channel_for_team(self):
        self.command(ch="COTHER")
        self.command(user=OUT_U)
        self.assertEqual(self.web.named("views_open"), [])
        self.assertEqual(len(self.web.named("chat_postEphemeral")), 2)
        self.command()
        view = self.web.named("views_open")[0]["view"]
        ver = next(b for b in view["blocks"] if b["block_id"] == "version")
        self.assertEqual(ver["element"]["initial_value"], "1.4.2 (312)")

    def test_tracker_without_files_gets_chat_links_in_body(self):
        self.jira.files = False
        self.bot.download = lambda ids: self.fail("파일 업로드 미지원 트래커에 내려받기 시도")
        self.command()
        self.submit()
        self.click("lrm_qa:1", "issue")
        self.assertEqual(self.status(), "발급")
        self.assertIn("https://x/f", self.jira.created[0][1])

    def test_blank_fields_rejected_inline(self):
        body = self.submit(vals=values(summary={"v": {"value": "  "}}, symptoms={"v": {"selected_options": []}}))
        self.assertEqual(body["response_action"], "errors")
        self.assertIn("summary", body["errors"])
        self.assertIn("symptoms", body["errors"])
        self.assertIsNone(self.bot.store.get(1).get("status"))

    def test_outsider_submit_ignored(self):
        self.submit(user=OUT_U)
        self.assertEqual(self.web.named("chat_postMessage"), [])

    def test_submit_then_issue(self):
        self.submit()
        self.assertEqual(self.status(), qa_bot.WAIT)
        posts = self.web.named("chat_postMessage")
        self.assertEqual([kw["channel"] for kw in posts], ["CQA", "CQA"])
        post, card = posts
        self.assertNotIn("thread_ts", post)
        self.assertEqual(card["thread_ts"], self.bot.store.get(1)["ts"])  # 카드는 제보 글 스레드
        self.assertIn(f"<@{ME}>", json.dumps(card["blocks"]))  # 검수자 멘션
        self.click("lrm_qa:1", "issue", user=TEAM_U)  # 제보자·팀원은 마무리 못 함
        self.assertEqual(self.jira.created, [])
        self.click("lrm_qa:1", "issue")
        self.assertEqual(self.status(), qa_bot.DONE)
        title, desc, prio = self.jira.created[0]
        self.assertEqual((title, prio), ("[매점] 구매 버튼 반응 없음", "High"))
        for h in ("h2. 재현 절차", "h2. 환경", "1.4.2 (312)", "a.png"):
            self.assertIn(h, desc)
        self.click("lrm_qa:1", "issue")  # 두 번 눌러도 한 번만
        self.assertEqual(len(self.jira.created), 1)
        self.assertTrue(any("LRM-900" in kw["text"] for kw in self.web.named("chat_postMessage")))

    # ---- 수정 큐 ----

    POLICY = os.path.join(HERE, "../../hubs/qa-fix-policy.tsv")

    def queue(self):
        try:
            with open(self.bot.store.queue, encoding="utf-8") as f:
                return [json.loads(ln) for ln in f.read().splitlines()]
        except OSError:
            return []

    def issue_with(self, **over):
        self.bot.policy_path = self.POLICY
        self.submit(vals=values(**over))
        self.click("lrm_qa:1", "issue")

    def test_issue_success_queues_one_line_without_body(self):
        self.issue_with(screen={"v": {"selected_option": {"value": "main"}}})
        (row,) = self.queue()
        self.assertEqual((row["key"], row["symptoms"], row["area"], row["screen"], row["reporter"], row["qid"], row["channel"]),
                         ("LRM-900", ["block"], "매점", "main", TEAM_U, 1, "CQA"))
        self.assertEqual(row["ts"], self.bot.store.get(1)["ts"])
        self.assertNotIn("구매 버튼", json.dumps(row, ensure_ascii=False))  # 제보 본문은 큐에 없음
        self.assertEqual(self.jira.comments, [])

    def test_issue_failure_queues_nothing(self):
        self.jira.fail = True
        self.issue_with()
        self.assertEqual(self.queue(), [])

    def test_excluded_symptom_or_area_gets_comment_only(self):
        self.issue_with(symptoms={"v": {"selected_options": [{"value": "block"}, {"value": "currency"}]}})
        self.assertEqual(self.queue(), [])
        (key, text), = self.jira.comments
        self.assertEqual(key, "LRM-900")
        self.assertIn("사람 확인 필요", text)
        self.assertIn("재화 오류", text)
        self.assertEqual(self.status(), qa_bot.DONE)

    def test_excluded_area_gets_comment_only(self):
        self.issue_with(area={"v": {"selected_option": {"value": "서버"}}})
        self.assertEqual(self.queue(), [])
        self.assertIn("영역 서버", self.jira.comments[0][1])

    def test_missing_policy_skips_queue_and_logs_once(self):
        logs = []
        self.bot.log = logs.append
        self.submit()
        self.click("lrm_qa:1", "issue")  # policy_path 는 임시 폴더의 없는 파일
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.jira.comments, [])
        self.assertEqual(self.status(), qa_bot.DONE)
        self.assertEqual(len([m for m in logs if "수정 큐 건너뜀" in m]), 1)

    def test_comment_failure_does_not_queue_or_break_issue(self):
        self.jira.comment = lambda k, t: (_ for _ in ()).throw(qa_jira.JiraError("HTTPError 500"))
        self.issue_with(area={"v": {"selected_option": {"value": "서버"}}})
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.status(), qa_bot.DONE)

    def test_no_card_without_report_post_ts(self):
        logs = []
        self.bot.log = logs.append
        orig = self.web.chat_postMessage
        self.web.chat_postMessage = lambda **kw: (_ for _ in ()).throw(ValueError("x"))
        try:
            self.submit()
        finally:
            self.web.chat_postMessage = orig
        self.assertEqual(self.bot.store.get(1)["card"], "")
        self.assertEqual(self.web.named("chat_postMessage"), [])
        self.assertTrue(any("검수 카드 생략" in m for m in logs))

    def test_issue_failure_returns_to_wait(self):
        self.bot.jira = FakeJira(fail=True)
        self.submit()
        self.click("lrm_qa:1", "issue")
        self.assertEqual(self.status(), qa_bot.WAIT)

    def test_more_then_reporter_resubmits(self):
        self.submit()
        self.click("lrm_qa:1", "more")
        self.reason(1, "more", "기기 정보 추가", user=TEAM_U)  # 검수자 아님 → 무시
        self.assertEqual(self.status(), qa_bot.WAIT)
        self.reason(1, "more", "기기 정보 추가")
        self.assertEqual(self.status(), qa_bot.MORE)
        n = len(self.web.named("views_open"))
        self.click("lrm_qa_edit:1", "edit", user=OUT_U)
        self.assertEqual(len(self.web.named("views_open")), n)
        self.click("lrm_qa_edit:1", "edit", user=TEAM_U)
        view = self.web.named("views_open")[-1]["view"]
        self.assertEqual(json.loads(view["private_metadata"])["qid"], 1)
        self.submit(qid=1, vals=values(files={"v": {"files": [{"id": "F2"}]}}))
        item = self.bot.store.get(1)
        self.assertEqual((item["status"], item["report"]["files"]), (qa_bot.WAIT, ["F1", "F2"]))
        self.assertEqual(self.bot.store.get(2), {})

    def test_screen_in_summary_card_and_jira(self):
        self.submit(vals=values(screen={"v": {"selected_option": {"value": "main"}}}))
        posts = self.web.named("chat_postMessage")
        for kw in posts:  # 채널 요약·검수 카드
            self.assertIn("발생 화면: 메인", json.dumps(kw["blocks"], ensure_ascii=False))
        self.click("lrm_qa:1", "issue")
        self.assertTrue(self.jira.created[0][1].startswith("발생 화면: 메인\n"))

    def test_no_screen_leaves_no_trace(self):
        self.submit()
        for kw in self.web.named("chat_postMessage"):
            self.assertNotIn("발생 화면", json.dumps(kw["blocks"], ensure_ascii=False))
        self.click("lrm_qa:1", "issue")
        self.assertNotIn("발생 화면", self.jira.created[0][1])
        self.assertTrue(self.jira.created[0][1].startswith("h2. 요약"))

    def test_screen_restored_on_resubmit(self):
        self.submit(vals=values(screen={"v": {"selected_option": {"value": "etc"}}}))
        self.click("lrm_qa:1", "more")
        self.reason(1, "more", "추가 확인")
        self.click("lrm_qa_edit:1", "edit", user=TEAM_U)
        view = self.web.named("views_open")[-1]["view"]
        block = next(b for b in view["blocks"] if b["block_id"] == "screen")
        self.assertEqual(block["element"]["initial_option"]["value"], "etc")

    def test_old_saved_report_without_screen(self):
        r = qa_form.Report.from_dict({"area": "매점", "summary": "x"})
        self.assertEqual(r.screen, "")
        v = qa_form.view(CONF, r, "{}")
        block = next(b for b in v["blocks"] if b["block_id"] == "screen")
        self.assertNotIn("initial_option", block["element"])

    def test_reject(self):
        self.submit()
        self.reason(1, "reject", "중복")
        self.assertEqual(self.status(), qa_bot.REJECT)
        self.click("lrm_qa:1", "issue")
        self.assertEqual(self.jira.created, [])


class PartsTest(unittest.TestCase):
    def test_team_cache_and_failure(self):
        t = [0.0]
        web = Web()
        team = qa_team.Team(web, "연키팀", 600, clock=lambda: t[0])
        self.assertTrue(team.allows(TEAM_U))
        self.assertFalse(team.allows(OUT_U))
        self.assertEqual(len(web.named("usergroups_list")), 1)
        self.assertFalse(qa_team.Team(object(), "연키팀").allows(TEAM_U))  # 조회 실패 = 거부

    def test_jira_fields(self):
        sent = []

        def opener(req, timeout):
            sent.append((req.full_url, json.loads(req.data)))
            return io.BytesIO(b'{"key":"LRM-1"}')
        j = qa_jira.Jira({"base": "https://b", "project": "LRM", "issue_type": "버그", "parent": "LRM-5",
                          "assignee": "A1", "due_days": 7}, "e", "t", opener=opener)
        import datetime
        self.assertEqual(j.create("t", "d", "High", today=datetime.date(2026, 11, 30)), "LRM-1")
        url, body = sent[0]
        f = body["fields"]
        self.assertEqual(url, "https://b/rest/api/2/issue")
        self.assertEqual((f["issuetype"]["name"], f["parent"]["key"], f["assignee"]["accountId"], f["duedate"]),
                         ("버그", "LRM-5", "A1", "2026-12-07"))
        self.assertFalse(qa_jira.Jira({"base": "b"}, "", "").ready)

    def test_jira_comment_and_read(self):
        seen = []

        def opener(req, timeout):
            seen.append((req.get_method(), req.full_url, req.data))
            return io.BytesIO(b'{"fields":{"summary":"S","description":"D"}}')
        j = qa_jira.Jira({"base": "https://b"}, "e", "t", opener=opener)
        j.comment("LRM-1", "확인 필요")
        self.assertEqual(seen[0][:2], ("POST", "https://b/rest/api/2/issue/LRM-1/comment"))
        self.assertEqual(json.loads(seen[0][2]), {"body": "확인 필요"})
        self.assertEqual(j.read("LRM-1"), "S\n\nD")
        self.assertEqual((seen[1][0], seen[1][2]), ("GET", None))

    def test_view_block_count(self):
        v = qa_form.view(CONF, qa_form.Report(), "{}")
        self.assertLessEqual(len(v["blocks"]), 100)
        self.assertEqual(v["callback_id"], qa_form.CALLBACK)

    def test_screen_dropdown_omitted_without_screens(self):
        for conf in ({k: x for k, x in CONF.items() if k != "screens"}, dict(CONF, screens=[])):
            ids = [b["block_id"] for b in qa_form.view(conf, qa_form.Report(), "{}")["blocks"]]
            self.assertNotIn("screen", ids)
        self.assertIn("screen", [b["block_id"] for b in qa_form.view(CONF, qa_form.Report(), "{}")["blocks"]])

    def test_screen_options_capped_at_slack_limit(self):
        many = dict(CONF, screens=[{"id": f"s{i}", "label": f"화면{i}"} for i in range(150)])
        v = qa_form.view(many, qa_form.Report(), "{}")
        block = next(b for b in v["blocks"] if b["block_id"] == "screen")
        self.assertEqual(len(block["element"]["options"]), 100)
        self.assertTrue(block["optional"])
        self.assertLessEqual(len(v["blocks"]), 100)


class Client:
    def __init__(self, events):
        self.events = events

    def send_socket_mode_response(self, res):
        self.events.append(res)


class Req:
    def __init__(self, type, payload, eid="E1"):
        self.type, self.payload, self.envelope_id = type, payload, eid


class SocketTest(unittest.TestCase):
    """강QA 수신기: 위임·ack 순서·예외 생존·로그 비노출"""

    def setUp(self):
        self.events, self.logs = [], []
        self.bot_calls = []
        outer = self

        class Bot:
            def claims(self, kind, payload):
                return payload.get("claim", False)

            def handle(self, kind, payload):
                if payload.get("boom"):
                    raise RuntimeError("secret-LEAK UTEAM")
                if payload.get("errors"):
                    return {"response_action": "errors", "errors": {"summary": "x"}}, None
                return None, lambda: outer.events.append("after")

        self.rx = qa_socket.Receiver(Bot(), self.logs.append, spawn=lambda fn: fn())
        self.client = Client(self.events)

    def test_claimed_acks_then_runs_after(self):
        self.rx.on_request(self.client, Req("slash_commands", {"claim": True}))
        self.assertEqual(self.events, [("ack", "E1", None), "after"])

    def test_validation_errors_go_in_ack_body(self):
        self.rx.on_request(self.client, Req("interactive", {"claim": True, "errors": 1}))
        self.assertEqual(self.events[0][2]["response_action"], "errors")

    def test_unclaimed_acked_and_ignored(self):
        self.rx.on_request(self.client, Req("events_api", {}))
        self.assertEqual(self.events, [("ack", "E1", None)])

    def test_exception_survives_and_log_has_no_secret(self):
        self.rx.on_request(self.client, Req("slash_commands", {"claim": True, "boom": 1}))
        self.assertEqual(self.events, [("ack", "E1", None)])
        self.assertEqual(self.logs, ["QA 처리 실패 RuntimeError"])
        text = " ".join(self.logs)
        for leak in ("LEAK", "UTEAM", "secret"):
            self.assertNotIn(leak, text)

    def test_after_failure_logged_by_kind_only(self):
        out = []
        orig, qa_socket.log = qa_socket.log, out.append
        try:
            def bad():
                raise ValueError("token-LEAK")
            t = threading.Thread
            qa_socket.start_after(bad)
            for th in threading.enumerate():
                if th is not threading.current_thread() and th.daemon:
                    th.join(1)
        finally:
            qa_socket.log = orig
        self.assertEqual(out, ["QA 후속 실패 ValueError"])

    def test_load_uses_qa_token_and_reviewer(self):
        root = tempfile.mkdtemp()
        os.environ["LRM_QA_CONF"] = os.path.join(HERE, "../../hubs/qa-bot.json")
        try:
            bot = qa_bot.load(root, {"QA_CHANNEL": "CQA", "QA_BOT_TOKEN": "tok-qa", "SLACK_BOT_TOKEN": "tok-other",
                                     "SLACK_USER_ID": "UREV"}, Web(), lambda m: None)
        finally:
            del os.environ["LRM_QA_CONF"]
        self.assertEqual((bot.token, bot.reviewer), ("tok-qa", "UREV"))
        self.assertEqual(bot.conf["channel"], "CQA")
        self.assertNotIn("review_channel", bot.conf)

    def test_load_off_when_channel_env_missing_and_logs_no_id(self):
        os.environ["LRM_QA_CONF"] = os.path.join(HERE, "../../hubs/qa-bot.json")
        try:
            logs = []
            self.assertIsNone(qa_bot.load(tempfile.mkdtemp(), {"QA_CHANNEL": ""}, Web(), logs.append))
            self.assertEqual(len(logs), 1)
            self.assertIn("QA_CHANNEL", logs[0])
            self.assertNotIn("REVIEW", logs[0])
            logs = []
            self.assertIsNotNone(qa_bot.load(tempfile.mkdtemp(), {"QA_CHANNEL": "CSECRETQA"}, Web(), logs.append))
            self.assertEqual(logs, [])
        finally:
            del os.environ["LRM_QA_CONF"]

    def test_conf_file_has_no_channel_ids(self):
        conf = json.load(open(os.path.join(HERE, "../../hubs/qa-bot.json"), encoding="utf-8"))
        self.assertNotIn("channel", conf)
        self.assertNotIn("review_channel", conf)

    def test_manifests_have_no_empty_string_values(self):
        import re
        for name in ("qa-bot-manifest.yml", "slack-bot-manifest.yml"):  # Slack 매니페스트 검증이 빈 문자열 값을 거부함
            text = open(os.path.join(HERE, "../../hubs", name), encoding="utf-8").read()
            self.assertIsNone(re.search(r":\s*(\"\"|\'\')\s*$", text, re.M), name)
        self.assertNotIn("/qa", open(os.path.join(HERE, "../../hubs/slack-bot-manifest.yml"), encoding="utf-8").read())

    def test_env_loader_and_missing_tokens_exit(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "slack-bot.env"), "w") as f:
            f.write('# c\nexport QA_BOT_TOKEN="a"\nSLACK_USER_ID=U1\n')
        self.assertEqual(qa_socket.load_env(os.path.join(d, "slack-bot.env")), {"QA_BOT_TOKEN": "a", "SLACK_USER_ID": "U1"})
        old, qa_socket.DIR = qa_socket.DIR, d
        logs, olog = [], qa_socket.log
        qa_socket.log = logs.append
        try:
            self.assertEqual(qa_socket.main(), qa_socket.EXIT_CONFIG)
        finally:
            qa_socket.DIR, qa_socket.log = old, olog
        self.assertEqual(len(logs), 1)


if __name__ == "__main__":
    unittest.main()
