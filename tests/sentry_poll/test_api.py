#!/usr/bin/env python3
"""sentry_api.py 시험: 요청 주소(조직 이슈 API·미해결·처음 본 순)·응답 요약(스택 위쪽부터·환경·버전)·오류에 주소·토큰 비노출. 네트워크 없음."""
import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../hubs/scripts"))
import sentry_api  # noqa: E402

TOKEN = "sntrys_SECRET_API_789"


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


def client(data, seen, **kw):
    return sentry_api.Sentry("https://sentry.test/", "vittgen", "alladrift", TOKEN, 100, opener=opener(data, seen), **kw)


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
            sentry_api.Sentry("http://sentry.test", "o", "p", TOKEN, 1)


if __name__ == "__main__":
    unittest.main()
