#!/usr/bin/env python3
"""scrum_confluence 단위 시험. 가짜 http 로 네트워크 없이 생성·교체·건너뜀·충돌 재시도를 확인"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../hubs/scripts"))
import scrum_confluence as c  # noqa: E402

NAME = "강찬형"
DAY, PREV = dt.date(2026, 12, 3), dt.date(2026, 12, 2)
DRAFT = "# 강찬형\n\n- **매점 버튼을 옮김** ([LRM-1](https://x/browse/LRM-1?a=1&b=2))\n    - `시트` 칸 <확인>\n- **막힌 것**: 없음\n"


def page_body(mine="<ul><li><p></p></li></ul><p></p>", other="<ul><li><p>정오 작업</p></li></ul>"):
    return ('<h1 data-local-id="a">윤정오</h1>%s<h1>강찬형</h1>%s<h1>윤선아</h1><ul><li><p>선아</p></li></ul>'
            '<hr /><h1>기타 논의사항</h1><ul><li><p /></li></ul>' % (other, mine))


class FakeHttp:
    def __init__(self, pages, conflicts=0):
        self.pages = pages  # 제목 → 페이지
        self.conflicts = conflicts
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith("/wiki/api/v2/spaces"):
            return 200, {"results": [{"id": "S1"}]}
        if method == "GET" and path.startswith("/wiki/api/v2/pages?"):
            from urllib.parse import parse_qs, urlparse
            t = parse_qs(urlparse(path).query)["title"][0]
            return 200, {"results": [self.pages[t]] if t in self.pages else []}
        if method == "POST":
            self.pages[body["title"]] = {"id": "N", "title": body["title"], "version": {"number": 1},
                                         "body": {"storage": {"value": body["body"]["value"]}}}
            return 200, {"id": "N"}
        if method == "PUT":
            if self.conflicts:
                self.conflicts -= 1
                return 409, {}
            p = next(p for p in self.pages.values() if p["id"] == body["id"])
            assert body["version"]["number"] == p["version"]["number"] + 1
            p["version"] = {"number": body["version"]["number"]}
            p["body"] = {"storage": {"value": body["body"]["value"]}}
            return 200, {}
        return 404, {}


def page(title, body, pid="P", parent="PARENT", ver=3):
    return {"id": pid, "title": title, "parentId": parent, "version": {"number": ver}, "body": {"storage": {"value": body}}}


def client(http):
    return c.Client("https://x", "e", "t", http=http)


class Pure(unittest.TestCase):
    def test_md_to_storage_escapes_and_nests(self):
        s = c.md_to_storage(DRAFT, NAME)
        self.assertIn("<strong>매점 버튼을 옮김</strong>", s)
        self.assertIn('<a href="https://x/browse/LRM-1?a=1&amp;b=2">LRM-1</a>', s)
        self.assertIn("<code>시트</code> 칸 &lt;확인&gt;", s)
        self.assertIn("</p><ul><li><p>", s)
        self.assertNotIn("<h1>", s)

    def test_replace_keeps_other_sections(self):
        body = page_body()
        out = c.replace_section(body, NAME, "<p>새</p>")
        self.assertEqual(out.replace("<p>새</p>", "<ul><li><p></p></li></ul><p></p>"), body)

    def test_blank_template_from_prev(self):
        t = c.blank_template(page_body(mine="<ul><li><p>어제 글</p></li></ul>"))
        self.assertEqual(c.plain(t), "윤정오 강찬형 윤선아 기타 논의사항")
        self.assertIn("<hr />", t)

    def test_blank_template_default(self):
        self.assertEqual(c.plain(c.blank_template("")), "윤정오 강찬형 윤선아 신수진 김수빈 기타 논의사항")

    def test_missing_section_raises(self):
        with self.assertRaises(c.ConfluenceError):
            c.replace_section("<h1>다른 사람</h1>", NAME, "x")


class Flow(unittest.TestCase):
    def test_create_from_prev(self):
        prev = page(c.title_of(PREV), page_body(mine="<ul><li><p>어제</p></li></ul>"))
        h = FakeHttp({prev["title"]: prev})
        act, dig = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        self.assertEqual(act, "created")
        post = [x for x in h.calls if x[0] == "POST"][0][2]
        self.assertEqual(post["parentId"], "PARENT")
        self.assertIn("매점 버튼", post["body"]["value"])
        self.assertNotIn("정오 작업", post["body"]["value"])  # 전날 남의 글은 복사 안 함
        self.assertTrue(dig)

    def test_update_only_mine(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeHttp({cur["title"]: cur})
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)[0], "updated")
        new = cur["body"]["storage"]["value"]
        self.assertIn("정오 작업", new)
        self.assertIn("선아", new)
        self.assertIn("매점 버튼", new)

    def test_human_filled_skipped_unless_force(self):
        cur = page(c.title_of(DAY), page_body(mine="<ul><li><p>직접 씀</p></li></ul>"))
        h = FakeHttp({cur["title"]: cur})
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False), ("skip_filled", ""))
        self.assertFalse([x for x in h.calls if x[0] == "PUT"])
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", True)[0], "updated")

    def test_own_previous_write_is_replaced(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeHttp({cur["title"]: cur})
        _, dig = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        act, _ = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT.replace("옮김", "옮김2"), dig, False)
        self.assertEqual(act, "updated")

    def test_conflict_retries(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeHttp({cur["title"]: cur}, conflicts=1)
        logs = []
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, logs.append)[0], "updated")
        self.assertEqual(len([x for x in h.calls if x[0] == "PUT"]), 2)
        self.assertTrue(logs)

    def test_conflict_gives_up(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeHttp({cur["title"]: cur}, conflicts=9)
        with self.assertRaises(c.ConfluenceError):
            c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)

    def test_auth_error_message(self):
        with self.assertRaises(c.ConfluenceError) as e:
            c.write(client(lambda *a: (401, {})), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        self.assertIn("인증", str(e.exception))


if __name__ == "__main__":
    unittest.main()
