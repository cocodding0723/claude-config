#!/usr/bin/env python3
"""sentry_api.py 시험: 요청 주소(조직 이슈 API·미해결·처음 본 순)·응답 요약(스택 위쪽부터·환경·버전)·오류에 주소·토큰 비노출.
전송은 가짜 urlopen(token)과 가짜 sentry CLI 실행 파일(fake_sentry, cli). 네트워크 없음."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import sentry_api  # noqa: E402

TOKEN = "sntrys_SECRET_API_789"
FAKE_CLI = os.path.join(HERE, "fake_sentry")


class Resp:
    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.raw


def opener(data, seen):
    def fn(req, timeout):
        seen.append(req)
        if isinstance(data, Exception):
            raise data
        return Resp(data if isinstance(data, bytes) else json.dumps(data).encode())
    return fn


def client(data, seen):
    return sentry_api.Sentry(sentry_api.Http("https://sentry.test/", TOKEN, opener=opener(data, seen)), "vittgen", "alladrift", 100)


class Api(unittest.TestCase):
    def test_issue_list_uses_org_endpoint_unresolved_newest_first(self):
        seen = []
        rows = client([{"id": "9", "shortId": "ALLADRIFT-9", "level": "fatal", "count": "3", "userCount": 2}, {"title": "id 없음"}], seen).issues()
        url = urllib.parse.urlparse(seen[0].full_url)
        self.assertEqual(url.path, "/api/0/organizations/vittgen/issues/")
        self.assertEqual(urllib.parse.parse_qs(url.query),
                         {"project": ["alladrift"], "query": ["is:unresolved"], "sort": ["new"], "limit": ["100"]})
        self.assertEqual(seen[0].get_header("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual([(i.id, i.short_id, i.level, i.users) for i in rows], [("9", "ALLADRIFT-9", "fatal", 2)])

    def test_latest_event_summary(self):
        frames = [{"filename": "a.cs", "function": "Outer", "lineNo": 1}, {"module": "Mid", "function": "Call"},
                  {"module": "Foo", "function": "Bind", "lineNo": 42}]
        data = {"tags": [{"key": "environment", "value": "development"}], "release": {"version": "0.1.3"},
                "metadata": {"type": "NullReferenceException", "value": "Object reference"},
                "entries": [{"type": "breadcrumbs"}, {"type": "exception", "data": {"values": [
                    {"stacktrace": {"frames": [{"module": "Inner"}]}}, {"stacktrace": {"frames": frames}}]}}]}
        seen = []
        ev = client(data, seen).latest("9", 2)
        self.assertTrue(seen[0].full_url.endswith("/api/0/organizations/vittgen/issues/9/events/latest/"))
        self.assertEqual((ev.environment, ev.release, ev.error), ("development", "0.1.3", "NullReferenceException: Object reference"))
        self.assertEqual(ev.frames, ["Foo in Bind line 42", "Mid in Call"])

    def test_event_without_exception_or_tags(self):
        ev = client({"environment": "dev", "release": None}, []).latest("1", 3)
        self.assertEqual((ev.environment, ev.release, ev.error, ev.frames), ("dev", "", "", []))

    def test_errors_carry_kind_and_code_only(self):
        http = urllib.error.HTTPError(f"https://sentry.test/?t={TOKEN}", 401, f"bad {TOKEN}", {}, io.BytesIO(b""))
        self.addCleanup(http.close)
        for data, want in ((http, "HTTPError 401"), (RuntimeError(TOKEN), "RuntimeError"), (b"<html>", "응답 해석 실패"),
                           ({"not": "list"}, "응답 형식 오류")):
            with self.assertRaises(sentry_api.SentryError) as cm:
                client(data, []).issues()
            self.assertEqual(str(cm.exception), want)

    def test_http_base_rejected(self):
        with self.assertRaises(sentry_api.SentryError):
            sentry_api.Http("http://sentry.test", TOKEN)


class Cli(unittest.TestCase):
    """가짜 sentry 실행 파일을 실제로 실행함. 응답·종료 코드는 FAKE_SENTRY_DIR 의 파일로 정함"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        patch = mock.patch.dict(os.environ, {"FAKE_SENTRY_DIR": self.dir})
        patch.start()
        self.addCleanup(patch.stop)
        self.sentry = sentry_api.Sentry(sentry_api.Cli(FAKE_CLI), "vittgen", "alladrift", 100)

    def put(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def calls(self):
        with open(os.path.join(self.dir, "calls"), encoding="utf-8") as f:
            return f.read().splitlines()

    def test_issue_list_and_latest_event_use_api_paths(self):
        self.put("issues.json", json.dumps([{"id": "9", "shortId": "ALLADRIFT-9", "level": "error"}]))
        self.put("event.json", json.dumps({"tags": [{"key": "environment", "value": "development"}]}))
        self.assertEqual([i.short_id for i in self.sentry.issues()], ["ALLADRIFT-9"])
        self.assertEqual(self.sentry.latest("9", 3).environment, "development")
        listing, latest = self.calls()
        self.assertTrue(listing.startswith("api organizations/vittgen/issues/?"))
        self.assertIn("query=is%3Aunresolved", listing)
        self.assertEqual(latest, "api organizations/vittgen/issues/9/events/latest/")

    def test_failures_carry_exit_code_or_kind_only(self):
        self.put("exit", "60")
        with self.assertRaises(sentry_api.SentryError) as cm:
            self.sentry.issues()
        self.assertEqual(str(cm.exception), "sentry 종료 60")  # stderr(비밀 문구 포함)는 싣지 않음
        os.remove(os.path.join(self.dir, "exit"))
        self.put("issues.json", "not json")
        with self.assertRaises(sentry_api.SentryError) as cm:
            self.sentry.issues()
        self.assertEqual(str(cm.exception), "응답 해석 실패")
        with self.assertRaises(sentry_api.SentryError) as cm:
            sentry_api.Sentry(sentry_api.Cli(os.path.join(self.dir, "없음")), "o", "p", 1).issues()
        self.assertEqual(str(cm.exception), "FileNotFoundError")


if __name__ == "__main__":
    unittest.main()
