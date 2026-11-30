#!/usr/bin/env python3
"""qa_notify.py 시험: 스레드 멘션·요약·PR 링크·이미지(있을 때만)·실패는 사유 종류만·본문/경로/멘션 주입 차단. 가짜 Web·Jira 만 씀."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import qa_fix  # noqa: E402
import qa_notify  # noqa: E402
import qa_policy  # noqa: E402

POLICY = qa_policy.Policy(os.path.join(HERE, "../../hubs/qa-fix-policy.tsv"))
ROW = {"key": "LRM-9", "reporter": "UREP", "channel": "CQA", "ts": "5.0", "symptoms": ["block"], "area": "매점"}


class Web:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __getattr__(self, name):
        def f(**kw):
            self.calls.append((name, kw))
            if self.fail == name:
                raise RuntimeError("secret-body")
            return {}
        return f

    def named(self, n):
        return [kw for k, kw in self.calls if k == n]


class Jira:
    def __init__(self, fail=False):
        self.comments, self.fail = [], fail

    def comment(self, key, text):
        if self.fail:
            raise RuntimeError("x")
        self.comments.append((key, text))


class NotifyTest(unittest.TestCase):
    def make(self, web=None, jira=None):
        self.web, self.jira, self.logs = web or Web(), jira or Jira(), []
        return qa_notify.Notifier(self.web, self.jira, POLICY.num("summary_max"), POLICY.num("images_max"), self.logs.append)

    def png(self, n=1):
        d = tempfile.mkdtemp()
        out = []
        for i in range(n):
            p = os.path.join(d, f"x{i}.png")
            open(p, "wb").close()
            out.append(p)
        return out

    def test_done_mentions_reporter_in_thread_with_pr_and_images(self):
        n = self.make()
        imgs = self.png(2)
        n.done(ROW, "구매 버튼 클릭 영역 보정", "https://github.com/o/r/pull/3", imgs)
        (post,) = self.web.named("chat_postMessage")
        self.assertEqual((post["channel"], post["thread_ts"]), ("CQA", "5.0"))
        self.assertIn("<@UREP>", post["text"])
        self.assertIn("구매 버튼 클릭 영역 보정", post["text"])
        self.assertIn("https://github.com/o/r/pull/3", post["text"])
        self.assertNotIn(qa_notify.NO_IMAGE, post["text"])
        ups = self.web.named("files_upload_v2")
        self.assertEqual([(u["channel"], u["thread_ts"], u["file"]) for u in ups], [("CQA", "5.0", p) for p in imgs])
        self.assertNotIn(os.path.dirname(imgs[0]), json.dumps([u["title"] for u in ups]))  # 제목에 경로 없음
        (key, text), = self.jira.comments
        self.assertEqual(key, "LRM-9")
        self.assertIn("https://github.com/o/r/pull/3", text)

    def test_no_images_shows_line_and_uploads_nothing(self):
        n = self.make()
        n.done(ROW, "요약", "https://github.com/o/r/pull/3", [])
        self.assertIn(qa_notify.NO_IMAGE, self.web.named("chat_postMessage")[0]["text"])
        n.done(ROW, "요약", "https://github.com/o/r/pull/3", ["/없는/파일.png", 3])  # 없는 파일·잘못된 값도 이미지 없음
        self.assertIn(qa_notify.NO_IMAGE, self.web.named("chat_postMessage")[1]["text"])
        self.assertEqual(self.web.named("files_upload_v2"), [])

    def test_images_capped_by_policy(self):
        n = self.make()
        n.done(ROW, "요약", "https://x.y/z", self.png(POLICY.num("images_max") + 3))
        self.assertEqual(len(self.web.named("files_upload_v2")), POLICY.num("images_max"))

    def test_summary_cannot_mention_or_link_and_is_capped(self):
        n = self.make()
        n.done(ROW, "<!channel> <@UEVIL> <https://evil|클릭>" + "가" * 2000, "javascript:alert(1)", [])
        text = self.web.named("chat_postMessage")[0]["text"]
        self.assertNotIn("<!channel>", text)
        self.assertNotIn("<@UEVIL>", text)
        self.assertNotIn("<https://evil", text)
        self.assertNotIn("javascript:", text)
        self.assertIn("PR 링크 없음", text)
        self.assertLess(len(text), POLICY.num("summary_max") + 200)

    def test_started_mentions_reporter_without_hub_info(self):
        n = self.make()
        n.started(ROW)
        text = self.web.named("chat_postMessage")[0]["text"]
        self.assertEqual(self.web.named("chat_postMessage")[0]["thread_ts"], "5.0")
        self.assertIn("<@UREP>", text)
        self.assertIn("수정 담당이 배정됨", text)
        self.assertNotIn("/", text)  # 경로 없음
        self.assertIn("LRM-9", self.jira.comments[0][0])

    def test_failed_sends_kind_only(self):
        n = self.make()
        n.failed(ROW, "제한 시간 초과")
        text = self.web.named("chat_postMessage")[0]["text"]
        self.assertIn("<@UREP>", text)
        self.assertIn("제한 시간 초과", text)
        self.assertIn("제한 시간 초과", self.jira.comments[0][1])
        self.assertEqual(self.web.named("files_upload_v2"), [])

    def test_excluded_notice(self):
        n = self.make()
        n.excluded(ROW, "증상 currency")
        self.assertIn("사람 확인 필요", self.web.named("chat_postMessage")[0]["text"])
        self.assertIn("사람 확인 필요", self.jira.comments[0][1])

    def test_slack_failure_logs_kind_and_still_comments(self):
        n = self.make(web=Web(fail="chat_postMessage"))
        n.done(ROW, "요약", "https://x.y/z", [])
        self.assertEqual(len(self.jira.comments), 1)
        self.assertTrue(any("RuntimeError" in m for m in self.logs))
        self.assertNotIn("secret-body", " ".join(self.logs))

    def test_jira_and_upload_failures_do_not_raise(self):
        n = self.make(web=Web(fail="files_upload_v2"), jira=Jira(fail=True))
        n.done(ROW, "요약", "https://x.y/z", self.png())
        self.assertEqual(len(self.web.named("chat_postMessage")), 1)
        self.assertEqual(len(self.logs), 2)

    def test_missing_thread_info_skips_slack_only(self):
        n = self.make()
        n.failed({"key": "LRM-9", "reporter": "U"}, "x")
        self.assertEqual(self.web.calls, [])
        self.assertEqual(len(self.jira.comments), 1)

    def test_end_to_end_started_notice_from_queue_row_and_injected_result(self):
        """큐 항목(dry 로 기록된 것과 같은 모양)에 실행 결과를 주입해 on 회차 시작 알림까지 흐름 확인"""
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "qa"))
        mode = os.path.join(root, "m")
        open(mode, "w").write("on")
        with open(os.path.join(root, "qa", "fix-queue.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({**ROW, "qid": 1, "summary": "본문"}, ensure_ascii=False) + "\n")
        n = self.make()
        qa_fix.run(root, mode, os.path.join(HERE, "../../hubs/qa-fix-policy.tsv"), 1.0e9,
                   lambda job: qa_fix.Outcome(qa_fix.STARTED, hub="h"), n)
        self.assertIn("<@UREP>", self.web.named("chat_postMessage")[0]["text"])
        self.assertNotIn("본문", json.dumps(self.web.calls, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
