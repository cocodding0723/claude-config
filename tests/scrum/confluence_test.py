#!/usr/bin/env python3
"""scrum_confluence 단위 시험. 가짜 MCP 실행으로 네트워크 없이 생성·교체·건너뜀·충돌 재시도를 확인"""
import datetime as dt
import json
import os
import re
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


class FakeMcp:
    """가짜 claude 실행. 도구 묶음으로 단계를 가르고 결과 줄을 돌려줌"""

    def __init__(self, pages, stale=0, auth_fail=False):
        self.pages = pages  # 제목 → 페이지
        self.stale = stale
        self.auth_fail = auth_fail
        self.calls = []  # (도구 묶음, 인자 또는 None)

    def __call__(self, prompt, tools):
        if self.auth_fail:
            return True, c.RESULT + json.dumps({"error": "auth"})
        if tools == c.READ_TOOLS:
            self.calls.append((tools, None))
            t = re.search(r'title = \\?"([^"\\]+)', prompt).group(1)
            return True, "읽음\n" + c.RESULT + json.dumps({"spaceId": "S1", "page": self.pages.get(t)}, ensure_ascii=False)
        if tools == c.ATTACH_TOOLS:
            pid = re.search(r'"contentId": "(\w+)"', prompt).group(1)
            self.calls.append((tools, pid))
            url = getattr(self, "grant_url", "https://basakansoft.atlassian.net/wiki/api/v2/content/%s/attachment-upload" % pid)
            return True, c.RESULT + json.dumps({"uploadUrl": url, "mediaToken": "tok"})
        args = json.loads(prompt.splitlines()[1])
        self.calls.append((tools, args))
        if tools == c.CREATE_TOOLS:
            self.pages[args["title"]] = {"id": "N", "title": args["title"], "parentId": args["parent"].get("parentContentId"),
                                         "body": args["body"]["value"], "token": "t1"}
            return True, c.RESULT + '{"status": "ok"}'
        if self.stale:
            self.stale -= 1
            return True, c.RESULT + '{"status": "stale"}'
        p = next(p for p in self.pages.values() if p["id"] == args["contentId"])
        assert args["snapshotToken"] == p["token"]
        p["body"], p["token"] = args["body"]["value"], p["token"] + "x"
        return True, c.RESULT + '{"status": "ok"}'

    def writes(self, tools):
        return [a for t, a in self.calls if t == tools]


def page(title, body, pid="P", parent="PARENT"):
    return {"id": pid, "title": title, "parentId": parent, "body": body, "token": "t0"}


def client(run):
    return c.Client("basakansoft.atlassian.net", run)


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
        h = FakeMcp({prev["title"]: prev})
        act, dig = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        self.assertEqual(act, "created")
        post = h.writes(c.CREATE_TOOLS)[0]
        self.assertEqual(post["parent"], {"spaceId": "S1", "parentContentId": "PARENT"})
        self.assertIn("매점 버튼", post["body"]["value"])
        self.assertNotIn("정오 작업", post["body"]["value"])  # 전날 남의 글은 복사 안 함
        self.assertTrue(dig)

    def test_update_only_mine(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeMcp({cur["title"]: cur})
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)[0], "updated")
        new = cur["body"]
        self.assertIn("정오 작업", new)
        self.assertIn("선아", new)
        self.assertIn("매점 버튼", new)

    def test_human_filled_skipped_unless_force(self):
        cur = page(c.title_of(DAY), page_body(mine="<ul><li><p>직접 씀</p></li></ul>"))
        h = FakeMcp({cur["title"]: cur})
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False), ("skip_filled", ""))
        self.assertFalse(h.writes(c.UPDATE_TOOLS))
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", True)[0], "updated")

    def test_own_previous_write_is_replaced(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeMcp({cur["title"]: cur})
        _, dig = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        act, _ = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT.replace("옮김", "옮김2"), dig, False)
        self.assertEqual(act, "updated")

    def test_conflict_retries(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeMcp({cur["title"]: cur}, stale=1)
        logs = []
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, logs.append)[0], "updated")
        self.assertEqual(len(h.writes(c.UPDATE_TOOLS)), 2)
        self.assertTrue(logs)

    def test_conflict_gives_up(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeMcp({cur["title"]: cur}, stale=9)
        with self.assertRaises(c.ConfluenceError):
            c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)

    def test_auth_error_message(self):
        with self.assertRaises(c.ConfluenceError) as e:
            c.write(client(FakeMcp({}, auth_fail=True)), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        self.assertIn("인증", str(e.exception))

    def test_write_steps_allow_only_their_tool(self):
        cur = page(c.title_of(DAY), page_body())
        h = FakeMcp({cur["title"]: cur})
        c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False)
        self.assertEqual({t for t, _ in h.calls}, {c.READ_TOOLS, c.UPDATE_TOOLS})
        self.assertEqual(c.UPDATE_TOOLS, ("mcp__atlassian__updateConfluenceContent",))
        self.assertEqual(c.CREATE_TOOLS, ("mcp__atlassian__createConfluenceContent",))

    def test_run_failure_is_error(self):
        with self.assertRaises(c.ConfluenceError):
            c.write(client(lambda p, t: (False, "exit_1")), "LRM", DAY, PREV, NAME, DRAFT, "", False)

    def test_missing_result_line_is_error(self):
        with self.assertRaises(c.ConfluenceError):
            c.write(client(lambda p, t: (True, "모름")), "LRM", DAY, PREV, NAME, DRAFT, "", False)


MB = 1024 * 1024
FILES = [
    {"path": "/m/a.png", "name": "a.png", "kind": "image", "size": MB, "tickets": ["LRM-1"]},
    {"path": "/m/b.mp4", "name": "b.mp4", "kind": "video", "size": 10 * MB, "tickets": ["LRM-1"]},
    {"path": "/m/c.png", "name": "c.png", "kind": "image", "size": MB, "tickets": ["LRM-1"]},
    {"path": "/m/big.mp4", "name": "big.mp4", "kind": "video", "size": 51 * MB, "tickets": ["LRM-1"]},
    {"path": "/m/none.png", "name": "none.png", "kind": "image", "size": MB, "tickets": []},
    {"path": "/m/other.png", "name": "other.png", "kind": "image", "size": MB, "tickets": ["LRM-9"]},
]


class FakeUpload:
    def __init__(self, fail=()):
        self.fail, self.sent = fail, []

    def __call__(self, url, token, path):
        if path in self.fail:
            raise OSError("거절")
        self.sent.append((url, path))
        return "00000000-0000-0000-0000-%012d" % len(self.sent)


class Media(unittest.TestCase):
    def test_place_falls_back_to_sub_line(self):
        d = DRAFT + "- **그 밖에 반영됨**\n    - 탭 목록화 ([LRM-7](u))\n"
        f = dict(FILES[0], tickets=["LRM-7"])
        placed, _ = c.place_media(d, NAME, [f])
        self.assertEqual(list(placed), [2])

    def test_place_caps_and_reasons(self):
        placed, left = c.place_media(DRAFT, NAME, FILES)
        self.assertEqual([f["name"] for f in placed[0]], ["a.png", "b.mp4"])
        self.assertEqual(dict(left), {"c.png": "주제당 2개 상한", "big.mp4": "크기 상한 초과",
                                      "none.png": "티켓 없음", "other.png": "맞는 주제 없음"})

    def test_storage_puts_media_under_topic_without_text(self):
        m = {0: [{"kind": "image", "name": "a.png", "id": "ID1", "collection": "contentId-P"}]}
        s = c.md_to_storage(DRAFT, NAME, m)
        self.assertIn('data-id="ID1" data-collection="contentId-P"', s)
        self.assertLess(s.index("확인"), s.index("ID1"))
        self.assertLess(s.index("ID1"), s.index("막힌 것"))
        self.assertEqual(c.plain(s), c.plain(c.md_to_storage(DRAFT, NAME)))  # 자동 기록 판정은 글자만

    def test_update_uploads_then_writes_media(self):
        cur = page(c.title_of(DAY), page_body())
        h, up = FakeMcp({cur["title"]: cur}), FakeUpload()
        act, dig = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, files=FILES, upload=up)
        self.assertEqual(act, "updated")
        self.assertEqual([p for _, p in up.sent], ["/m/a.png", "/m/b.mp4"])
        self.assertEqual(len(h.writes(c.UPDATE_TOOLS)), 1)
        self.assertEqual(c.media_ids(cur["body"]), {"00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"})
        self.assertIn("정오 작업", cur["body"])
        # 다음 실행: 자기 기록으로 보고 같으면 그대로(사람 칸으로 오판 안 함)
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, dig, False)[0], "same")

    def test_create_then_adds_media(self):
        h, up = FakeMcp({}), FakeUpload()
        act, _ = c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, files=FILES, upload=up)
        self.assertEqual(act, "created")
        self.assertEqual(len(h.writes(c.CREATE_TOOLS)), 1)
        self.assertEqual(len(h.writes(c.UPDATE_TOOLS)), 1)
        self.assertEqual(len(c.media_ids(h.pages[c.title_of(DAY)]["body"])), 2)

    def test_human_filled_uploads_nothing(self):
        cur = page(c.title_of(DAY), page_body(mine="<ul><li><p>직접 씀</p></li></ul>"))
        h, up = FakeMcp({cur["title"]: cur}), FakeUpload()
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, files=FILES, upload=up)[0], "skip_filled")
        self.assertFalse(up.sent)
        self.assertFalse(h.writes(c.ATTACH_TOOLS))

    def test_upload_failure_keeps_text(self):
        cur = page(c.title_of(DAY), page_body())
        h, logs = FakeMcp({cur["title"]: cur}), []
        up = FakeUpload(fail=("/m/a.png", "/m/b.mp4"))
        self.assertEqual(c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, logs.append, FILES, up)[0], "updated")
        self.assertIn("매점 버튼", cur["body"])
        self.assertFalse(c.media_ids(cur["body"]))
        self.assertTrue(any("자료 올리기 실패" in m for m in logs))

    def test_grant_for_other_page_rejected(self):
        cur = page(c.title_of(DAY), page_body())
        h, up = FakeMcp({cur["title"]: cur}), FakeUpload()
        h.grant_url = "https://evil.example/upload"
        c.write(client(h), "LRM", DAY, PREV, NAME, DRAFT, "", False, files=FILES, upload=up)
        self.assertFalse(up.sent)

    def test_attach_step_allows_only_execute_write(self):
        self.assertEqual(c.ATTACH_TOOLS, ("mcp__atlassian__executeWrite",))


if __name__ == "__main__":
    unittest.main()
