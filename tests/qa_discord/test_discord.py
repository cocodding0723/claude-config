#!/usr/bin/env python3
"""Discord QA 흐름 시험: /qa 제한·양식 검사·글+스레드+카드·검수 권한·발급(첨부 수집)·보완 요청·반려·수정 큐. 네트워크 없음."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_core  # noqa: E402
import qa_discord  # noqa: E402
import qa_discord_socket  # noqa: E402

CH, ME, TEAM, OUT, ROLE = "CQA", "UREV", "UTEAM", "UOUT", "RQA"
CONF = {"channel": CH, "guild": "G1", "team_role": ROLE, "severities": {"치명": "Highest", "높음": "High"}}


class Api:
    def __init__(self):
        self.calls, self.n = [], 100

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "POST" and path.endswith("/threads"):
            return {"id": "TH1"}
        if method == "POST":
            self.n += 1
            return {"id": str(self.n)}
        if method == "GET":
            return [{"id": "M9", "attachments": [{"filename": "a.png", "url": "https://cdn.discordapp.com/a.png", "size": 3}]}]
        return {}

    def fetch(self, url):
        return b"img"

    def send_file(self, channel, name, data, title):
        self.calls.append(("FILE", f"/channels/{channel}/messages", name))

    def posts(self, prefix):
        return [b for m, p, b in self.calls if m == "POST" and p.startswith(prefix)]


class Tracker:
    ready, files = True, True

    def __init__(self, fail=False):
        self.created, self.attached, self.comments, self.fail = [], [], [], fail

    def create(self, title, desc, prio):
        if self.fail:
            raise qa_core.TrackerError("gh 종료 1")
        self.created.append((title, desc, prio))
        return "AA-7"

    def attach(self, key, name, data):
        self.attached.append(name)

    def comment(self, key, text):
        self.comments.append((key, text))

    def link(self, key):
        return "https://github.com/o/r/issues/7"


def form(**over):
    v = {"title": "문이 안 열림", "build": "0.1.12 / 마차", "steps": "1. 마차 진입", "result": "열려야 함 / 안 열림", "severity": "높음"}
    v.update(over)
    return {"custom_id": "qa_form:0", "components": [{"type": 1, "components": [{"custom_id": k, "value": x}]} for k, x in v.items()]}


class DiscordQaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        pol = os.path.join(self.tmp, "policy.tsv")
        with open(pol, "w", encoding="utf-8") as f:
            f.write("exclude_area\t서버\t\n")
        self.api, self.tracker = Api(), Tracker()
        self.bot = qa_discord.DiscordQa(self.api, CONF, self.tracker, qa_core.Store(self.tmp), ME, lambda m: None, pol)

    def send(self, kind, data, user=TEAM, roles=(ROLE,), channel=CH):
        reply, after = self.bot.handle({"type": kind, "data": data, "channel_id": channel,
                                        "member": {"user": {"id": user}, "roles": list(roles)}})
        if after:
            after()
        return reply

    def submit(self, **over):
        return self.send(5, form(**over))

    def click(self, act, user=ME, qid=1):
        return self.send(3, {"custom_id": f"qa:{qid}:{act}"}, user=user)

    def status(self):
        return self.bot.store.get(1).get("status")

    def test_command_opens_five_field_form_only_in_channel_for_role(self):
        self.assertEqual(self.send(2, {"name": "qa"}, channel="X")["data"]["flags"], qa_discord.EPHEMERAL)
        self.assertEqual(self.send(2, {"name": "qa"}, roles=())["type"], qa_discord.MESSAGE)
        modal = self.send(2, {"name": "qa"})
        self.assertEqual(modal["type"], qa_discord.MODAL)
        self.assertEqual(len(modal["data"]["components"]), 5)

    def test_blank_required_field_rejected(self):
        self.assertIn("제목", self.submit(title="  ")["data"]["content"])
        self.assertEqual(self.bot.store.get(1), {})

    def test_submit_posts_message_thread_and_card(self):
        self.submit()
        self.assertEqual(self.status(), qa_core.WAIT)
        item = self.bot.store.get(1)
        self.assertEqual(item["thread"], "TH1")
        card = self.api.posts("/channels/TH1/messages")[0]
        self.assertEqual([b["custom_id"] for b in card["components"][0]["components"]], ["qa:1:issue", "qa:1:more", "qa:1:reject"])
        self.assertEqual(self.api.posts(f"/channels/{CH}/messages")[0]["allowed_mentions"], {"parse": []})

    def test_only_reviewer_can_review(self):
        self.submit()
        self.assertIn("검수자", self.click("issue", user=TEAM)["data"]["content"])
        self.assertEqual(self.status(), qa_core.WAIT)

    def test_issue_collects_thread_files_and_queues_fix(self):
        self.submit()
        self.assertEqual(self.click("issue")["type"], qa_discord.DEFER_UPDATE)
        self.assertEqual(self.status(), qa_core.DONE)
        title, desc, prio = self.tracker.created[0]
        self.assertEqual(prio, "High")
        self.assertIn("https://discord.com/channels/G1/TH1/M9", desc)
        self.assertEqual(self.tracker.attached, ["a.png"])
        with open(self.bot.store.queue, encoding="utf-8") as f:
            row = json.loads(f.readline())
        self.assertEqual((row["key"], row["chat"], row["channel"]), ("AA-7", "discord", "TH1"))
        self.assertEqual(self.click("issue"), {"type": qa_discord.DEFER_UPDATE})  # 두 번째 클릭은 상태가 달라 무시
        self.assertEqual(len(self.tracker.created), 1)

    def test_tracker_failure_returns_to_wait(self):
        self.bot.tracker = Tracker(fail=True)
        self.submit()
        self.click("issue")
        self.assertEqual(self.status(), qa_core.WAIT)

    def test_excluded_area_comments_instead_of_queue(self):
        self.submit(build="0.1.12 / 서버")
        self.click("issue")
        self.assertFalse(os.path.exists(self.bot.store.queue))
        self.assertIn("사람 확인", self.tracker.comments[0][1])

    def test_more_then_reporter_rewrites(self):
        self.submit()
        modal = self.click("more")
        self.assertEqual(modal["data"]["custom_id"], "qa_reason:1:more")
        self.send(5, {"custom_id": "qa_reason:1:more", "components": [{"components": [{"custom_id": "reason", "value": "영상 필요"}]}]}, user=ME)
        self.assertEqual(self.status(), qa_core.MORE)
        self.assertEqual(self.click("edit", user=OUT)["type"], qa_discord.MESSAGE)
        again = self.click("edit", user=TEAM)
        self.assertRegex(again["data"]["custom_id"], r"^qa_form:1:")  # 같은 제보를 다시 여는지만 봄
        data = form(title="문 안 열림(영상 첨부)")
        data["custom_id"] = again["data"]["custom_id"]
        self.send(5, data)
        self.assertEqual(self.status(), qa_core.WAIT)
        self.assertEqual(self.bot.store.get(1)["report"]["title"], "문 안 열림(영상 첨부)")

    def test_form_has_four_labels_and_file_upload(self):
        modal = self.send(2, {"name": "qa"})["data"]
        kinds = [c["component"]["type"] for c in modal["components"]]
        self.assertEqual(kinds, [4, 4, 4, 4, 19])
        self.assertFalse(modal["components"][4]["component"]["required"])

    def test_severity_option_reaches_report(self):
        modal = self.send(2, {"name": "qa", "options": [{"name": "심각도", "value": "치명"}]})["data"]
        data = form()
        del data["components"][-1]  # 옛 심각도 칸 없이 명령 옵션으로만
        data["custom_id"] = modal["custom_id"]
        self.send(5, data)
        self.assertEqual(self.bot.store.get(1)["report"]["severity"], "치명")
        self.assertEqual(self.bot.priority(self.bot.store.get(1)["report"]), "Highest")

    def test_attached_files_reposted_and_big_one_noted(self):
        data = {"custom_id": "qa_form:0:2", "components": [
            {"type": 18, "component": {"type": 4, "custom_id": k, "value": v}}
            for k, v in (("title", "문"), ("build", "0.1.12"), ("steps", "1"), ("result", "x"))] + [
            {"type": 18, "component": {"type": 19, "custom_id": "files", "values": ["A1", "A2"]}}],
            "resolved": {"attachments": {
                "A1": {"filename": "a.mp4", "url": "https://cdn.discordapp.com/a.mp4", "size": 5},
                "A2": {"filename": "big.mov", "url": "https://cdn.discordapp.com/b.mov", "size": qa_discord.UPLOAD_MAX_BYTES + 1}}}}
        self.assertIn("첨부 2개", self.send(5, data)["data"]["content"])
        self.assertEqual([b for m, p, b in self.api.calls if m == "FILE"], ["a.mp4"])
        notes = [b["content"] for b in self.api.posts("/channels/TH1/messages") if "용량 초과" in b.get("content", "")]
        self.assertTrue(notes and "big.mov" in notes[0])

    def test_reject_closes_card_buttons(self):
        self.submit()
        self.send(5, {"custom_id": "qa_reason:1:reject", "components": [{"components": [{"custom_id": "reason", "value": "중복"}]}]}, user=ME)
        self.assertEqual(self.status(), qa_core.REJECT)
        patch = [b for m, p, b in self.api.calls if m == "PATCH" and "components" in (b or {})]
        self.assertEqual(patch[-1]["components"], [])

    def test_receiver_survives_handler_error(self):
        class Boom:
            def handle(self, it):
                raise RuntimeError("x")
        qa_discord_socket.dispatch(Boom(), self.api, {"id": "1", "token": "t"})

    def test_load_off_without_channel(self):
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "qa-bot.json"), "w") as f:
            json.dump({"tracker": "github", "github": {"repo": "o/r"}}, f)
        self.assertIsNone(qa_discord.load(root, {}, self.api, lambda m: None))
        self.assertIsNotNone(qa_discord.load(root, {"QA_CHANNEL": "C"}, self.api, lambda m: None))

    def test_fetch_rejects_non_cdn(self):
        with self.assertRaises(qa_discord.ApiError):
            qa_discord.Rest("t").fetch("https://evil.example/a.png")


if __name__ == "__main__":
    unittest.main()
