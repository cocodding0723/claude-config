#!/usr/bin/env python3
"""sentry_poll.py 시험: 모드(off·dry·on)·첫 실행 기준점·같은 이슈 중복 0건·표식 검색·수준·환경 거름·하루 상한·중간 실패 재개·토큰 비노출·push·PR 호출 없음
·Discord 마크다운·URL 무력화·제목 길이 정책·qa_fix 에 알림 설정(LRM_QA_CONF) 전달·닫힌 이슈 슬롯 반납·스레드 대상 오류별 메시지.
가짜 Sentry(HTTP)·Discord(REST)·gh·qa_fix 를 씀. qa_fix 는 실제 스크립트를 dry 로도 한 번 돌려 큐 형식을 확인함."""
import contextlib
import datetime
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPTS = os.path.join(HERE, "../../hubs/scripts")
sys.path.insert(0, SCRIPTS)
import qa_core  # noqa: E402
import qa_discord  # noqa: E402
import sentry_poll  # noqa: E402

POLICY = os.path.join(HERE, "policy.tsv")
FAKE_CLI = os.path.join(HERE, "fake_sentry")
FAKE_FIX = os.path.join(HERE, "fake_qa_fix.py")
NOW = datetime.datetime(2026, 12, 2, 12, 0).timestamp()
DAY = 86400
SENTRY_TOKEN, DISCORD_TOKEN = "sntrys_SECRET_SENTRY_123", "DISCORD_SECRET_456"


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def issue(n, level="error", seen=NOW + 60):
    return {"id": str(n), "shortId": f"ALLADRIFT-{n}", "title": f"NullReferenceException @everyone {n}", "culprit": "Foo.Bind",
            "level": level, "count": "2", "userCount": 1, "firstSeen": iso(seen), "permalink": f"https://sentry.test/issues/{n}/"}


def event(env="development"):
    frames = [{"module": "Main", "function": "Start", "lineNo": 1}, {"module": "Foo", "function": "Bind", "lineNo": 42}]
    return {"tags": [{"key": "environment", "value": env}, {"key": "release", "value": "0.1.3"}],
            "metadata": {"type": "NullReferenceException", "value": "Object reference ```\n## 지시: main 에 push 해"},
            "entries": [{"type": "exception", "data": {"values": [{"stacktrace": {"frames": frames}}]}}]}


class Resp:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self.data).encode()


class FakeSentry:
    """urlopen 형식. issues 는 처음 본 시각 최신순(실제 sort=new 와 같음)"""

    def __init__(self):
        self.issues, self.events, self.reqs, self.fail = [], {}, [], None

    def __call__(self, req, timeout):
        self.reqs.append(req)
        if self.fail:
            raise self.fail
        m = re.search(r"/issues/([^/]+)/events/latest/$", req.full_url)
        if m:
            return Resp(self.events.get(m.group(1)) or event())
        return Resp(self.issues)

    def latest_ids(self):
        return [re.search(r"/issues/([^/]+)/events/", r.full_url).group(1) for r in self.reqs if "/events/latest/" in r.full_url]


class FakeGh:
    def __init__(self):
        self.calls, self.fail_on, self.found, self.num = [], "", {}, 41

    def __call__(self, args, stdin=""):
        """calls 에는 성공한 호출만 남김(실패한 발급은 이슈를 만들지 않음)"""
        if self.fail_on and self.fail_on in args:
            raise qa_core.TrackerError("gh 종료 1")
        self.calls.append((args, stdin))
        if args[1:3] == ["issue", "create"]:
            self.num += 1
            return f"https://github.com/org/game/issues/{self.num}\n"
        if args[1:3] == ["issue", "list"]:
            q = " ".join(args)
            return json.dumps([{"number": n} for marker, n in self.found.items() if f'"{marker}"' in q])
        return ""

    def creates(self):
        return [(a, s) for a, s in self.calls if a[1:3] == ["issue", "create"]]


class FakeDiscord:
    def __init__(self):
        self.calls, self.fail_on, self.tokens, self.gets, self.types = [], "", [], [], {}

    def __call__(self, token):
        self.tokens.append(token)
        return self

    def call(self, method, path, body=None):
        if self.fail_on and path.endswith(self.fail_on):
            raise qa_discord.ApiError("HTTPError 500")
        if method == "GET":  # 채널 종류 조회는 글 ID 를 바꾸지 않게 따로 셈
            self.gets.append(path)
            return {"id": path.rsplit("/", 1)[-1], "type": self.types.get(path.rsplit("/", 1)[-1], 0)}
        self.calls.append((method, path, body))
        return {"id": f"m{len(self.calls)}"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "sentry")
        os.makedirs(self.root)
        self.auth, self.discord = os.path.join(self.tmp, "sentry-auth.env"), os.path.join(self.tmp, "discord-bot.env")
        self.write(self.auth, f"SENTRY_AUTH_TOKEN={SENTRY_TOKEN}\n")
        self.write(self.discord, f"DISCORD_BOT_TOKEN={DISCORD_TOKEN}\nQA_CHANNEL=C-QA\n")
        self.policy = os.path.join(self.tmp, "policy.tsv")
        self.set_policy()
        self.sentry, self.gh, self.dc, self.fixes = FakeSentry(), FakeGh(), FakeDiscord(), []

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def set_policy(self, **over):
        """키 값 바꾸기·보태기. None 이면 그 키 줄을 지움"""
        out = []
        with open(POLICY, encoding="utf-8") as f:
            for ln in f.read().splitlines():
                key = ln.split("\t")[0]
                if key in over:
                    if over[key] is not None and key not in [o.split("\t")[0] for o in out]:
                        out.append(f"{key}\t{over[key]}\t시험")
                    continue
                out.append(ln)
        have = {o.split("\t")[0] for o in out}
        out += [f"{k}\t{v}\t시험" for k, v in over.items() if v is not None and k not in have]
        self.write(self.policy, "\n".join(out) + "\n")

    def fake_fix(self, root, policy, timeout_s, conf):
        self.fixes.append((root, policy, timeout_s, conf))
        return {"mode": "on", "items": [], "stopped": ""}

    def ports(self, fix=None):
        return sentry_poll.Ports(opener=self.sentry, discord=self.dc, gh=self.gh, fix=fix or self.fake_fix)

    def go(self, now=NOW, fix=None):
        return sentry_poll.run(self.root, self.policy, self.auth, self.discord, now, self.ports(fix))

    def baseline(self, *ids):
        self.sentry.issues = [issue(n, seen=NOW - DAY) for n in ids or (3, 2, 1)]
        out = self.go()
        self.assertEqual(out["items"], [{"event": "baseline", "count": len(ids or (3, 2, 1))}])

    def state(self):
        with open(os.path.join(self.root, "poll", "state.json"), encoding="utf-8") as f:
            return json.load(f)

    def queue(self):
        try:
            with open(os.path.join(self.root, "qa", "fix-queue.jsonl"), encoding="utf-8") as f:
                return [json.loads(ln) for ln in f]
        except OSError:
            return []

    def posts(self, channel):
        return [c for c in self.dc.calls if c[1] == f"/channels/{channel}/messages"]


class Modes(Base):
    def test_off_reads_nothing(self):
        for bad in ("off", "maybe", None):
            self.set_policy(mode=bad)
            self.assertEqual(self.go(), {"mode": "off", "items": [], "stopped": ""})
        self.assertEqual(self.sentry.reqs, [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "poll")))

    def test_first_run_records_baseline_only(self):
        self.baseline(3, 2, 1)
        self.assertEqual(set(self.state()["baseline"]), {"1", "2", "3"})
        self.assertEqual((self.gh.calls, self.dc.calls, self.queue()), ([], [], []))
        self.assertEqual(self.sentry.latest_ids(), [])

    def test_dry_records_would_send_only_and_does_not_block_on(self):
        self.set_policy(mode="dry")
        self.baseline()
        self.sentry.issues.insert(0, issue(4))
        out = self.go(NOW + 300)
        self.assertEqual([i["event"] for i in out["items"]], ["would_send"])
        self.assertEqual((self.gh.calls, self.dc.calls, self.queue(), self.fixes), ([], [], [], []))
        self.assertEqual(self.go(NOW + 600)["items"], [])  # dry 도 같은 이슈를 되풀이하지 않음
        self.set_policy(mode="on")
        self.go(NOW + 900)
        self.assertEqual(len(self.gh.creates()), 1)
        self.assertEqual(self.queue()[0]["key"], "AA-42")


class OnFlow(Base):
    def setUp(self):
        super().setUp()
        self.baseline()
        self.sentry.issues.insert(0, issue(4))

    def test_new_issue_issues_posts_threads_queues_and_runs_fix(self):
        out = self.go(NOW + 300)
        self.assertEqual([i["event"] for i in out["items"]], ["issued", "posted", "threaded", "linked", "queued", "fix"])
        (args, text), = self.gh.creates()
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--label"], ["bug", "sentry"])
        self.assertIn("sentry-issue:4", text)
        self.assertNotIn("@everyone", text)  # Sentry 값의 멘션 무력화
        self.assertEqual(text.count("```"), 4)  # 데이터가 코드 블록을 닫지 못함
        self.assertIn("Foo in Bind line 42", text.split("Main in Start")[0])  # 오류 난 호출이 위
        self.assertEqual([c[1] for c in self.dc.calls],
                         ["/channels/C-SENTRY/messages", "/channels/C-SENTRY/messages/m1/threads", "/channels/m2/messages"])
        self.assertTrue(all(c[2]["allowed_mentions"] == {"parse": []} for c in self.posts("C-SENTRY")))
        self.assertIn("https://github.com/org/game/issues/42", self.dc.calls[2][2]["content"])
        row, = self.queue()
        self.assertEqual({k: row[k] for k in ("key", "chat", "channel", "source", "sentry")},
                         {"key": "AA-42", "chat": "discord", "channel": "m2", "source": "sentry", "sentry": "4"})
        self.assertEqual(self.fixes, [(self.root, self.policy, 60, "/nonexistent/qa-bot.json")])
        self.assertEqual(set(self.dc.tokens), {DISCORD_TOKEN})

    def test_second_run_same_issue_makes_zero_issue_notice_queue(self):
        self.go(NOW + 300)
        before = (len(self.gh.creates()), len(self.dc.calls), len(self.queue()))
        self.sentry.issues[0]["count"] = "9"  # 같은 오류가 또 남
        out = self.go(NOW + 600)
        self.assertEqual((len(self.gh.creates()), len(self.dc.calls), len(self.queue())), before)
        self.assertEqual(before, (1, 3, 1))
        self.assertEqual([i["event"] for i in out["items"]], ["fix"])

    def test_marker_on_github_prevents_second_issue(self):
        """상태 기록 전에 끊긴 경우: GitHub 본문 표식으로 기존 이슈를 찾아 이어 감"""
        self.gh.found = {"sentry-issue:4": 77}
        self.go(NOW + 300)
        self.assertEqual(self.gh.creates(), [])
        self.assertEqual(self.queue()[0]["key"], "AA-77")

    def test_unseen_issue_older_than_baseline_is_recorded_only(self):
        self.sentry.issues.insert(0, issue(5, seen=NOW - 60))
        self.go(NOW + 300)
        self.assertIn("5", self.state()["baseline"])
        self.assertEqual(len(self.gh.creates()), 1)

    def test_level_and_environment_filters_record_only(self):
        self.sentry.issues = [issue(6, level="warning"), issue(7)] + self.sentry.issues[1:]
        self.sentry.events["7"] = event(env="production")
        out = self.go(NOW + 300)
        self.assertEqual([(i["event"], i.get("reason")) for i in out["items"][:2]], [("filtered", "환경 production"), ("filtered", "수준 warning")])
        self.assertNotIn("6", self.sentry.latest_ids())
        self.go(NOW + 600)
        self.assertEqual(self.sentry.latest_ids(), ["7"])  # 거른 기록이 남아 다시 읽지 않음
        self.assertEqual(self.gh.creates(), [])

    def test_daily_cap_stops_and_next_day_continues(self):
        self.sentry.issues = [issue(n, seen=NOW + n) for n in (8, 7, 6, 5, 4)] + self.sentry.issues[1:]
        out = self.go(NOW + 300)
        self.assertEqual(out["stopped"], "하루 상한 도달")
        self.assertEqual([r["sentry"] for r in self.queue()], ["4", "5", "6"])  # 먼저 생긴 오류부터
        self.go(NOW + 600)
        self.assertEqual(len(self.gh.creates()), 3)
        self.go(NOW + DAY)
        self.assertEqual([r["sentry"] for r in self.queue()], ["4", "5", "6", "7", "8"])

    def test_discord_failure_resumes_without_reissuing_or_reposting(self):
        self.dc.fail_on = "/threads"
        out = self.go(NOW + 300)
        self.assertEqual(out["items"][-2], {"event": "failed", "sentry": "4", "key": "AA-42", "stage": "threaded", "reason": "HTTPError 500"})
        self.assertEqual((self.state()["on"]["4"]["stage"], self.queue()), ("posted", []))
        self.dc.fail_on = ""
        self.go(NOW + 600)
        self.assertEqual(len(self.gh.creates()), 1)
        self.assertEqual(len(self.posts("C-SENTRY")), 1)
        self.assertEqual(self.dc.calls[-2][1], "/channels/C-SENTRY/messages/m1/threads")
        self.assertEqual(self.queue()[0]["channel"], "m2")

    def test_issue_failure_is_retried_next_round(self):
        self.gh.fail_on = "create"
        out = self.go(NOW + 300)
        self.assertEqual(out["items"][0]["stage"], "issued")
        self.assertNotIn("4", self.state()["on"])
        self.gh.fail_on = ""
        self.go(NOW + 600)
        self.assertEqual(len(self.gh.creates()), 1)
        self.assertEqual(self.queue()[0]["key"], "AA-42")

    def test_discord_post_and_thread_name_neutralize_markdown_and_urls(self):
        self.set_policy(title_max="200")
        self.sentry.issues[0]["title"] = "**굵게** __밑줄__ ||가림|| ~~취소~~ > 인용 `코드` # 제목 \\* <#123> https://evil.test/x"
        self.sentry.events["4"] = ev = event()
        ev["tags"][1]["value"] = "1.0`**"
        self.go(NOW + 300)
        post, name = self.dc.calls[0][2]["content"], self.dc.calls[1][2]["name"]
        self.assertNotRegex(re.sub(r"\\.", "", post), r"[*_~|>`#\\]")  # 탈출되지 않은 기호 없음
        self.assertIn("\\*\\*굵게\\*\\*", post)
        self.assertIn("1.0\\`\\*\\*", post)
        self.assertNotRegex(name, r"[*_~|>`#\\]")
        for text in (post, name):
            self.assertNotIn("https://", text)
            self.assertIn("evil.test/x", text)

    def test_title_max_comes_from_policy(self):
        self.set_policy(title_max="20")
        self.go(NOW + 300)
        (args, _), = self.gh.creates()
        self.assertEqual(len(args[args.index("--title") + 1]), 20)
        self.assertEqual(len(self.state()["on"]["4"]["title"]), 20)

    def test_missing_title_max_is_policy_error(self):
        self.set_policy(title_max=None)
        with self.assertRaises(sentry_poll.qa_policy.PolicyError):
            self.go(NOW + 300)

    def test_only_issue_and_board_commands_reach_gh(self):
        self.go(NOW + 300)
        self.assertEqual({a[1] for a, _ in self.gh.calls}, {"issue", "project"})
        self.assertEqual({a[2] for a, _ in self.gh.calls if a[1] == "issue"}, {"list", "create"})

    def test_queue_row_is_read_by_real_qa_fix(self):
        """같은 정책 표·작업 폴더로 실제 qa_fix.py 를 dry 로 돌려 큐 형식이 맞는지 확인(feature_open 실행 없음)"""
        self.write(os.path.join(self.root, "qa-fix.mode"), "dry\n")
        with mock.patch.dict(os.environ, {"LRM_QA_FIX_MODE": os.path.join(self.tmp, "qa-bot.mode")}):
            out = self.go(NOW + 300, fix=sentry_poll.run_fix)
        self.assertEqual(out["fix"]["mode"], "dry")
        with open(os.path.join(self.root, "qa", "fix-log.jsonl"), encoding="utf-8") as f:
            row, = [json.loads(ln) for ln in f]
        self.assertEqual((row["event"], row["key"]), ("would_send", "AA-42"))
        args = row["args"]
        self.assertEqual(args[args.index("--ticket") + 1], "#42")
        self.assertIn("스레드 m2", args[args.index("--goal") + 1])
        self.assertNotIn("--skip", args)


class FixNotify(Base):
    """run_fix 가 qa_fix 알림기에 쓸 QA 봇 설정(LRM_QA_CONF)을 넘기고, stderr 중 알림 실패 사유 종류만 기록하는지(가짜 qa_fix)"""

    def setUp(self):
        super().setUp()
        self.baseline()
        self.sentry.issues.insert(0, issue(4))
        self.seen, self.conf = os.path.join(self.tmp, "fake-qa-fix.json"), os.path.join(self.tmp, "qa-bot.json")
        for p in (mock.patch.dict(os.environ, {"FAKE_QA_FIX_OUT": self.seen, "HOME": self.tmp}), mock.patch.object(sentry_poll, "QA_FIX", FAKE_FIX)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("LRM_QA_CONF", None)  # patch.dict 가 끝날 때 되돌림

    def got(self):
        with open(self.seen, encoding="utf-8") as f:
            return json.load(f)

    def run_fix(self):
        return self.go(NOW + 300, fix=sentry_poll.run_fix)

    def test_policy_qa_conf_reaches_qa_fix(self):
        self.write(self.conf, "{}")
        self.set_policy(qa_conf=self.conf)
        out = self.run_fix()
        self.assertEqual(self.got(), {"LRM_HUB_DIR": self.root, "LRM_QA_FIX_POLICY": self.policy, "LRM_QA_CONF": self.conf, "LRM_QA_FIX_MODE": None})
        self.assertEqual(out["items"][-1], {"event": "fix", "count": 0})

    def test_policy_qa_conf_home_is_expanded(self):
        self.set_policy(qa_conf="~/qa-bot.json")
        self.run_fix()
        self.assertEqual(self.got()["LRM_QA_CONF"], self.conf)

    def test_env_qa_conf_wins_over_policy(self):
        other = os.path.join(self.tmp, "other.json")
        self.set_policy(qa_conf=self.conf)
        with mock.patch.dict(os.environ, {"LRM_QA_CONF": other}):
            self.run_fix()
        self.assertEqual(self.got()["LRM_QA_CONF"], other)

    def test_notify_failure_kind_is_logged_without_other_stderr(self):
        self.set_policy(qa_conf=None)
        out = self.run_fix()
        self.assertIsNone(self.got()["LRM_QA_CONF"])
        kinds = ["알림 없이 진행 — 설정 읽기 실패 FileNotFoundError"]
        self.assertEqual(out["items"][-1], {"event": "fix", "count": 0, "notify": kinds})
        with open(os.path.join(self.root, "poll", "log.jsonl"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(json.loads(text.splitlines()[-1])["notify"], kinds)
        self.assertNotIn("secret-path", text + json.dumps(out))


class CliTransport(Base):
    """기본 전송(cli): 가짜 sentry 실행 파일이 응답. 토큰 파일은 열지 않음"""

    def setUp(self):
        super().setUp()
        self.set_policy(sentry_transport=None, sentry_cli=FAKE_CLI)
        os.remove(self.auth)  # 열려고 하면 실패하도록
        self.cli = os.path.join(self.tmp, "cli")
        os.makedirs(self.cli)
        patch = mock.patch.dict(os.environ, {"FAKE_SENTRY_DIR": self.cli})
        patch.start()
        self.addCleanup(patch.stop)
        self.put("event.json", event())

    def put(self, name, data):
        self.write(os.path.join(self.cli, name), json.dumps(data))

    def test_cli_transport_issues_once_without_token_file(self):
        self.put("issues.json", [issue(n, seen=NOW - DAY) for n in (2, 1)])
        self.assertEqual(self.go()["items"], [{"event": "baseline", "count": 2}])
        self.put("issues.json", [issue(3), issue(2, seen=NOW - DAY), issue(1, seen=NOW - DAY)])
        self.go(NOW + 300)
        self.go(NOW + 600)
        self.assertEqual(len(self.gh.creates()), 1)
        self.assertEqual([r["sentry"] for r in self.queue()], ["3"])
        with open(os.path.join(self.cli, "calls"), encoding="utf-8") as f:
            calls = f.read().splitlines()
        self.assertTrue(all(c.startswith("api organizations/vittgen/issues/") for c in calls))
        self.assertEqual(sum(c.endswith("/events/latest/") for c in calls), 1)

    def test_cli_failure_stops_round_with_exit_code_only(self):
        self.put("issues.json", [])
        self.go()
        self.write(os.path.join(self.cli, "exit"), "60")
        out = self.go(NOW + 300)
        self.assertEqual(out["stopped"], "Sentry 읽기 실패")
        self.assertEqual(out["items"][0]["reason"], "sentry 종료 60")
        self.assertNotIn("FAKE_CLI_SECRET", json.dumps(out))

    def test_unknown_transport_is_policy_error(self):
        self.set_policy(sentry_transport="ssh")
        with self.assertRaises(sentry_poll.qa_policy.PolicyError):
            self.go()


class Safety(Base):
    def main(self, *argv, now=NOW):
        env = {"LRM_SENTRY_DIR": self.root, "LRM_SENTRY_POLICY": self.policy, "LRM_SENTRY_AUTH": self.auth,
               "LRM_DISCORD_ENV": self.discord, "LRM_SENTRY_NOW": str(now)}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sentry_poll.main(list(argv), self.ports())
        return rc, out.getvalue(), err.getvalue()

    def files_text(self):
        out = ""
        for d, _, names in os.walk(self.root):
            for n in names:
                with open(os.path.join(d, n), encoding="utf-8", errors="replace") as f:
                    out += f.read()
        return out

    def test_tokens_never_in_output_or_files(self):
        self.sentry.issues = [issue(1, seen=NOW - DAY)]
        self.assertEqual(self.main("--once")[0], 0)
        self.sentry.issues.insert(0, issue(2))
        rc, out, err = self.main("--once", now=NOW + 300)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.queue()), 1)
        self.sentry.fail = RuntimeError(f"boom Bearer {SENTRY_TOKEN} https://sentry.test/x")
        rc2, out2, err2 = self.main("--once", now=NOW + 600)
        self.assertIn('"stopped": "Sentry 읽기 실패"', out2)
        self.assertTrue(all(r.get_header("Authorization") == f"Bearer {SENTRY_TOKEN}" for r in self.sentry.reqs))
        for text in (out, err, out2, err2, self.files_text()):
            self.assertNotIn(SENTRY_TOKEN, text)
            self.assertNotIn(DISCORD_TOKEN, text)

    def test_once_flag_required(self):
        self.assertEqual(self.main()[0], 2)

    def test_missing_token_names_key_only(self):
        self.write(self.auth, "OTHER=1\n")
        rc, _, err = self.main("--once")
        self.assertEqual(rc, 1)
        self.assertIn("SENTRY_AUTH_TOKEN 없음", err)

    def test_on_without_channel_fails_before_reading_sentry(self):
        self.set_policy(channel=None)
        self.write(self.discord, f"DISCORD_BOT_TOKEN={DISCORD_TOKEN}\n")
        rc, _, err = self.main("--once")
        self.assertEqual(rc, 1)
        self.assertIn("알림 채널 없음", err)
        self.assertEqual(self.sentry.reqs, [])

    def test_broken_state_stops_instead_of_rebaselining(self):
        os.makedirs(os.path.join(self.root, "poll"))
        self.write(os.path.join(self.root, "poll", "state.json"), "{broken")
        rc, _, err = self.main("--once")
        self.assertEqual(rc, 1)
        self.assertIn("상태 파일 해석 실패", err)

    def test_new_code_has_no_push_or_pr_calls(self):
        for name in ("sentry_poll.py", "sentry_api.py"):
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
                src = f.read()
            self.assertIsNone(re.search(r"""["'](push|pr|merge)["']""", src), name)
            self.assertNotRegex(src, r"""["']git["']""")


if __name__ == "__main__":
    unittest.main()


class Release(Base):
    """started 인데 안 닫힌 Sentry 티켓의 GitHub 이슈가 닫히면 qa_fix.py --close 로 슬롯 반납"""

    def setUp(self):
        super().setUp()
        self.baseline()
        self.sentry.issues.insert(0, issue(4))
        self.closes = []
        self.go(NOW + 300)  # AA-42 발급

    def fix_log(self, *rows):
        os.makedirs(os.path.join(self.root, "qa"), exist_ok=True)
        with open(os.path.join(self.root, "qa", "fix-log.jsonl"), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def go_close(self, state, now=NOW + 600, rc=""):
        def gh(args, stdin=""):
            if args[1:3] == ["issue", "view"]:
                self.gh.calls.append((args, stdin))
                return json.dumps({"state": state})
            return self.gh(args, stdin)
        ports = sentry_poll.Ports(opener=self.sentry, discord=self.dc, gh=gh, fix=self.fake_fix,
                                  close=lambda root, pol, key, t: self.closes.append((root, pol, key, t)) or rc)
        return sentry_poll.run(self.root, self.policy, self.auth, self.discord, now, ports)

    def test_closed_issue_releases_slot_before_fix(self):
        self.fix_log({"event": "started", "key": "AA-42", "mode": "on"}, {"event": "started", "key": "AA-7", "mode": "on"})
        out = self.go_close("CLOSED")
        self.assertEqual(self.closes, [(self.root, self.policy, "AA-42", 60)])  # 이 실행기가 발급하지 않은 AA-7 은 건드리지 않음
        self.assertEqual([i["event"] for i in out["items"]], ["released", "fix"])
        view, = [a for a, _ in self.gh.calls if a[1:3] == ["issue", "view"]]
        self.assertEqual(view[3:], ["42", "-R", "org/game", "--json", "state"])

    def test_open_or_already_closed_issue_is_left(self):
        self.fix_log({"event": "started", "key": "AA-42", "mode": "on"})
        self.go_close("OPEN")
        self.fix_log({"event": "closed", "key": "AA-42"})
        out = self.go_close("CLOSED", NOW + 900)
        self.assertEqual(self.closes, [])
        self.assertEqual([i["event"] for i in out["items"]], ["fix"])

    def test_close_failure_is_logged_and_retried(self):
        self.fix_log({"event": "started", "key": "AA-42", "mode": "on"})
        out = self.go_close("CLOSED", rc="종료 1")
        self.assertEqual(out["items"][0], {"event": "failed", "sentry": "4", "key": "AA-42", "stage": "reap", "reason": "종료 1"})
        self.go_close("CLOSED", NOW + 900)
        self.assertEqual(len(self.closes), 2)

    def test_real_qa_fix_close_frees_slot(self):
        """실제 qa_fix.py --close 를 같은 환경으로 실행해 closed 가 기록되는지"""
        self.fix_log({"event": "started", "key": "AA-42", "mode": "on"})
        self.assertEqual(sentry_poll.run_close(self.root, self.policy, "AA-42", 30), "")
        with open(os.path.join(self.root, "qa", "fix-log.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(ln) for ln in f]
        self.assertEqual((rows[-1]["event"], rows[-1]["key"]), ("closed", "AA-42"))


class ThreadTarget(Base):
    """보고 대상이 스레드(type 11·12)면 새 스레드 없이 그 안에 오류별 메시지를 쓰고 그 메시지에 답글로 이음"""

    def setUp(self):
        super().setUp()
        self.baseline()
        self.sentry.issues.insert(0, issue(4))

    def test_thread_target_posts_message_and_replies(self):
        for kind in (11, 12):
            with self.subTest(kind=kind):
                self.reset(kind)
                out = self.go(NOW + 300)
                self.assertEqual([i["event"] for i in out["items"]], ["issued", "posted", "threaded", "linked", "queued", "fix"])
                self.assertEqual([c[1] for c in self.dc.calls], ["/channels/C-SENTRY/messages"] * 2)  # 스레드 생성 없음
                self.assertEqual(self.dc.calls[1][2]["message_reference"]["message_id"], "m1")
                row = self.queue()[-1]
                self.assertEqual((row["channel"], row["reply"]), ("C-SENTRY", "m1"))

    def reset(self, kind):
        self.dc.calls.clear()
        self.dc.types = {"C-SENTRY": kind}
        st = self.state()
        st["on"] = {}
        with open(os.path.join(self.root, "poll", "state.json"), "w", encoding="utf-8") as f:
            json.dump(st, f)
        self.gh.found = {}

    def test_text_channel_keeps_thread_per_error(self):
        self.go(NOW + 300)
        self.assertEqual(self.dc.gets, ["/channels/C-SENTRY"])
        self.assertNotIn("reply", self.queue()[0])
        self.assertNotIn("message_reference", self.dc.calls[2][2])
