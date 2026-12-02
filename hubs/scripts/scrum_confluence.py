#!/usr/bin/env python3
"""스크럼 회의록(Confluence `YYYY-MM-DD 스크럼 회의`)의 본인 칸만 초안으로 바꿈. scrum_post.py 가 Slack 발송 뒤 호출.
- 그날 페이지가 없으면 전날 페이지 양식(사람 칸 머리글·구분선)을 빈 칸으로 복사해 새로 만듦. 전날 페이지도 없으면 기본 칸 목록
- 있으면 `<h1>본인</h1>` 부터 다음 `<h1>`·`<hr>` 전까지만 교체. 다른 칸은 원문 그대로 둠
- 본인 칸에 사람이 쓴 내용(지난번 자동 기록과 다른 글)이 있으면 건너뜀. force 일 때만 덮어씀
- 버전 충돌(409)·같은 제목 생성 경합은 다시 읽고 재시도
- 화면·영상 자료: 티켓이 맞는 주제마다 최대 MEDIA_PER_TOPIC 개를 페이지 첨부로 올리고 그 주제 하위 불릿 끝에 넣음
  (이미지는 본문에 그림, 영상은 재생 칸). 올리기는 MCP createConfluenceAttachment 가 주는 이 페이지 전용 단기 권한으로
  로컬에서 보냄(저장된 토큰 없음). 자료 실패는 글 기록을 막지 않음
접근: 초안 작성과 같은 claude CLI 의 Atlassian MCP. 단계마다 claude -p 를 따로 띄워 그 단계 도구만 허용
  (읽기: 검색·조회, 생성: createConfluenceContent 만, 수정: updateConfluenceContent 만). 본문 계산은 이 모듈의 순수 함수가 함
"""
import hashlib
import html
import json
import re

DEFAULT_SECTIONS = ("윤정오", "강찬형", "윤선아", "신수진", "김수빈")  # 전날 페이지가 없을 때 쓰는 기본 칸
EXTRA_SECTION = "기타 논의사항"  # 구분선 아래 칸
EMPTY_BODY = "<ul><li><p /></li></ul><p />"
H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S)
END_RE = re.compile(r"<h1\b|<hr\b")
TAG_RE = re.compile(r"<[^>]+>")
RETRIES = 3
TICKET_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
MEDIA_PER_TOPIC = 2
MEDIA_LIMIT = {"image": 20 * 1024 * 1024, "video": 50 * 1024 * 1024}  # 종류별 크기 상한(바이트)
MEDIA_WIDTH = {"image": 60, "video": 80}  # 본문 폭(%)


class ConfluenceError(Exception):
    pass


# ---- 순수 함수 ----

def title_of(date):
    return "%s 스크럼 회의" % date.isoformat()


def plain(storage):
    """태그를 걷어 낸 글자만. 빈 칸 판정·자동 기록 비교용"""
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", storage))).strip()


def digest(storage):
    return hashlib.sha256(plain(storage).encode("utf-8")).hexdigest()[:16]


def inline(text):
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: '<a href="%s">%s</a>' % (m.group(2).replace('"', "&quot;"), m.group(1)), t)


def md_items(draft, name):
    """초안 마크다운 → [(최상위 본문, [하위 본문])]"""
    items = []
    for ln in draft.splitlines():
        if not ln.strip() or ln.strip() == "# %s" % name:
            continue
        m = re.match(r"^( *)[-*]\s+(.*)$", ln)
        if not m:
            continue
        if m.group(1) and items:
            items[-1][1].append(m.group(2))
        else:
            items.append((m.group(2), []))
    return items


def media_node(m):
    """올린 자료 한 개 → 목록 칸 안에 넣을 media-single. m: {kind,name,id,collection}"""
    return ('<figure data-type="media-single" data-layout="center" data-width="%d" data-width-type="percentage">'
            '<div data-type="media" data-media-type="file" data-id="%s" data-collection="%s" data-alt="%s"></div></figure>'
            % (MEDIA_WIDTH.get(m["kind"], 60), html.escape(m["id"]), html.escape(m["collection"]), html.escape(m["name"])))


def md_to_storage(draft, name, media=None):
    """초안 마크다운(`# 이름` + 불릿 2단계) → 칸 본문 storage. 머리글은 빼고 목록만.
    media: {최상위 순번: [올린 자료]} — 그 주제 하위 목록 끝에 한 칸씩 붙임"""
    items = md_items(draft, name)
    if not items:
        return EMPTY_BODY
    out = []
    for i, (top, subs) in enumerate(items):
        lis = ["<li><p>%s</p></li>" % inline(s) for s in subs]
        if (media or {}).get(i):
            lis += ["<li>%s</li>" % media_node(m) for m in media[i]]  # 글자 없는 칸: 자동 기록 digest(글자 기준)가 자료로 바뀌지 않음
        sub = "<ul>%s</ul>" % "".join(lis) if lis else ""
        out.append("<li><p>%s</p>%s</li>" % (inline(top), sub))
    return "<ul>%s</ul><p />" % "".join(out)


def place_media(draft, name, files):
    """주제별 자료 배치. (배치 {순번: [파일]}, 못 붙인 것 [(파일 이름, 사유)]).
    파일의 tickets 가 최상위 줄의 티켓과 겹치는 첫 주제에(없으면 하위 줄에서 겹치는 주제, 예: 그 밖에 반영됨),
    주제당 MEDIA_PER_TOPIC 개, 종류별 크기 상한 안에서"""
    items = md_items(draft, name)
    tops = [set(TICKET_RE.findall(top)) for top, _ in items]
    subs = [set(TICKET_RE.findall(" ".join(ss))) for _, ss in items]
    placed, left = {}, []
    for f in files:
        if not isinstance(f, dict) or not f.get("path") or f.get("kind") not in MEDIA_LIMIT:
            continue
        if f.get("size", 0) > MEDIA_LIMIT[f["kind"]]:
            left.append((f.get("name", ""), "크기 상한 초과"))
            continue
        want = set(f.get("tickets") or [])
        idx = [i for i, t in enumerate(tops) if t & want] or [i for i, t in enumerate(subs) if t & want]
        if not idx:
            left.append((f.get("name", ""), "맞는 주제 없음" if want else "티켓 없음"))
            continue
        free = [i for i in idx if len(placed.get(i, [])) < MEDIA_PER_TOPIC]
        if not free:
            left.append((f.get("name", ""), "주제당 %d개 상한" % MEDIA_PER_TOPIC))
            continue
        placed.setdefault(free[0], []).append(f)
    return placed, left


def media_ids(storage):
    return set(re.findall(r'data-id="([^"]+)"', storage))


def find_section(body, name):
    """(본문 시작, 본문 끝) — 머리글 바로 뒤부터 다음 h1·hr 전까지. 없으면 None"""
    for m in H1_RE.finditer(body):
        if plain(m.group(1)) == name:
            nxt = END_RE.search(body, m.end())
            return m.end(), nxt.start() if nxt else len(body)
    return None


def replace_section(body, name, storage):
    span = find_section(body, name)
    if span is None:
        raise ConfluenceError("페이지에 '%s' 칸 머리글이 없음 — 회의록 양식 확인" % name)
    return body[:span[0]] + storage + body[span[1]:]


def blank_template(prev_body):
    """전날 페이지에서 칸 머리글·구분선만 남기고 칸 내용을 비움. 없으면 기본 칸 목록"""
    if not prev_body or not H1_RE.search(prev_body):
        heads = "".join("<h1>%s</h1>%s" % (html.escape(n), EMPTY_BODY) for n in DEFAULT_SECTIONS)
        return heads + "<hr /><h1>%s</h1>%s" % (EXTRA_SECTION, EMPTY_BODY)
    out = []
    for m in H1_RE.finditer(prev_body):
        nxt = END_RE.search(prev_body, m.end())
        out.append("<h1>%s</h1>%s" % (html.escape(plain(m.group(1))), EMPTY_BODY))
        if nxt and prev_body.startswith("<hr", nxt.start()):
            out.append("<hr />")
    return "".join(out)


def human_filled(section, last_digest):
    """사람이 쓴 칸인가: 글자가 있고, 지난번 자동 기록과 다름"""
    return bool(plain(section)) and digest(section) != last_digest


# ---- MCP 접근 ----

RESULT = "@@result@@"  # claude 출력의 결과 줄 표시. 그 뒤 JSON 한 개
READ_TOOLS = ("mcp__atlassian__searchConfluence", "mcp__atlassian__getConfluenceContent")
CREATE_TOOLS = ("mcp__atlassian__createConfluenceContent",)
ATTACH_TOOLS = ("mcp__atlassian__executeWrite",)  # 안의 작업 이름은 createConfluenceAttachment 로 고정하고 응답 주소를 검사
UPDATE_TOOLS = ("mcp__atlassian__updateConfluenceContent",)
ST_OK, ST_STALE, ST_FAIL = 200, 409, 500  # write() 재시도 판정용 상태


def parse_result(out):
    """claude 출력의 마지막 결과 줄 JSON. 없거나 깨지면 None"""
    for ln in reversed((out or "").splitlines()):
        if ln.strip().startswith(RESULT):
            try:
                return json.loads(ln.strip()[len(RESULT):])
            except ValueError:
                return None
    return None


class Client:
    """Atlassian MCP 경유 회의록 접근. run(prompt, tools) → (성공 여부, 출력). 시험에서 run 을 바꿔 끼움"""

    def __init__(self, site, run):
        self.site = site
        self.run = run

    def _ask(self, prompt, tools):
        ok, out = self.run(prompt, tools)
        if not ok:
            raise ConfluenceError("Atlassian MCP 실행 실패(%s) — 대화형 claude 에서 /mcp → atlassian 인증 확인" % (out or "")[:80])
        res = parse_result(out)
        if not isinstance(res, dict):
            raise ConfluenceError("Atlassian MCP 응답에 결과 줄 없음 — 로그 확인")
        if res.get("error") == "auth":
            raise ConfluenceError("Atlassian MCP 인증 거부 — 대화형 claude 에서 /mcp → atlassian 재인증")
        return res

    def page(self, space_key, title):
        """{'spaceId', 'page'}. page 는 {id,title,parentId,body,token} 또는 None"""
        prompt = (
            "Confluence 읽기만 한다(cloudId=%(site)s). 쓰기 금지.\n"
            "1. searchConfluence 로 CQL `space = \"%(space)s\" AND type = page AND title = \"%(title)s\"` 검색(expand=space,ancestors).\n"
            "2. 제목이 정확히 같은 페이지가 있으면 getConfluenceContent(content_id, detail=full, content_format=html, draft=true)"
            " 로 본문과 snapshot token 을 읽는다.\n"
            "3. 마지막 줄에 다음 한 줄만 출력: %(mark)s{\"spaceId\": \"<숫자 스페이스 id>\", \"page\": null 또는 "
            "{\"id\": \"..\", \"title\": \"..\", \"parentId\": \"<부모 id 또는 빈 값>\", \"body\": \"<html 본문 그대로>\", "
            "\"token\": \"<snapshot token>\"}}. 인증 실패면 %(mark)s{\"error\": \"auth\"}. 본문은 한 글자도 바꾸지 않는다."
        ) % {"site": self.site, "space": space_key, "title": title, "mark": RESULT}
        res = self._ask(prompt, READ_TOOLS)
        if not res.get("spaceId"):
            raise ConfluenceError("스페이스 %s 없음 — CONFLUENCE_SPACE 확인" % space_key)
        p = res.get("page")
        return res["spaceId"], (p if isinstance(p, dict) and p.get("id") else None)

    def create(self, space, title, parent, body):
        dest = {"spaceId": space}
        if parent:
            dest["parentContentId"] = parent
        return self._write(CREATE_TOOLS, "createConfluenceContent", {
            "cloudId": self.site, "contentType": "page", "title": title, "parent": dest,
            "body": {"format": "html", "value": body}})

    def update(self, page, body):
        return self._write(UPDATE_TOOLS, "updateConfluenceContent", {
            "cloudId": self.site, "contentId": page["id"], "snapshotToken": page.get("token", ""),
            "body": {"format": "html", "value": body}, "versionMessage": "스크럼 초안 자동 기록"})

    def attach_grant(self, page_id, path, size):
        """첨부 올리기 단기 권한 {uploadUrl, mediaToken}. 쓰기는 하지 않는 준비 단계"""
        prompt = (
            "executeWrite 를 정확히 1번 호출한다: name=createConfluenceAttachment, cloudId=%(site)s, inputs=%(inputs)s. "
            "다른 작업 이름·도구는 부르지 않고 uploadCommand 는 실행하지 않는다.\n"
            "마지막 줄에 결과 한 줄만 출력: %(mark)s{\"uploadUrl\": \"..\", \"mediaToken\": \"..\"}. "
            "인증 실패 %(mark)s{\"error\": \"auth\"}, 그 밖 %(mark)s{\"status\": \"fail\", \"why\": \"<짧게>\"}"
        ) % {"site": self.site, "mark": RESULT,
             "inputs": json.dumps({"contentId": page_id, "localFilePath": path, "fileSize": size}, ensure_ascii=False)}
        res = self._ask(prompt, ATTACH_TOOLS)
        want = "https://%s/wiki/api/v2/content/%s/attachment-upload" % (self.site, page_id)
        if res.get("uploadUrl") != want or not res.get("mediaToken"):
            raise ConfluenceError("첨부 권한 응답이 이 페이지 것이 아님(%s)" % str(res.get("why") or res.get("uploadUrl"))[:80])
        return res

    def _write(self, tools, name, args):
        prompt = (
            "%(name)s 를 정확히 1번 호출한다. 인자는 아래 JSON 그대로(값·본문을 고치거나 다른 도구를 부르지 않음).\n%(args)s\n"
            "마지막 줄에 결과 한 줄만 출력: 성공 %(mark)s{\"status\": \"ok\"}, snapshot 이 낡았거나 같은 제목이 이미 있음 "
            "%(mark)s{\"status\": \"stale\"}, 인증 실패 %(mark)s{\"error\": \"auth\"}, 그 밖 %(mark)s{\"status\": \"fail\", \"why\": \"<짧게>\"}"
        ) % {"name": name, "args": json.dumps(args, ensure_ascii=False), "mark": RESULT}
        res = self._ask(prompt, tools)
        return {"ok": ST_OK, "stale": ST_STALE}.get(res.get("status"), ST_FAIL), res


def storage_of(page):
    return (page or {}).get("body") or ""


def plan(client, space_key, date, prev_date, name, draft, last_digest, force, media=None):
    """(동작, 새 본문, 페이지 또는 None, 상위 id, 스페이스 id). 동작: create|update|skip_filled|same"""
    space, cur = client.page(space_key, title_of(date))
    mine = md_to_storage(draft, name, media)
    if cur is None:
        _, prev = client.page(space_key, title_of(prev_date))
        body = replace_section(blank_template(storage_of(prev)), name, mine)
        return "create", body, None, (prev or {}).get("parentId"), space
    body = storage_of(cur)
    span = find_section(body, name)
    if span is None:
        raise ConfluenceError("'%s' 페이지에 '%s' 칸이 없음 — 회의록 양식 확인" % (title_of(date), name))
    section = body[span[0]:span[1]]
    if not force and human_filled(section, last_digest):
        return "skip_filled", body, cur, None, space
    if plain(section) == plain(mine) and media_ids(mine) <= media_ids(section):
        return "same", body, cur, None, space
    return "update", body[:span[0]] + mine + body[span[1]:], cur, None, space


def upload_media(client, page_id, placed, upload, log=lambda m: None):
    """배치된 자료를 페이지 첨부로 올림. {순번: [{kind,name,id,collection}]}. 한 파일 실패는 그 파일만 뺌"""
    out = {}
    for i, files in placed.items():
        for f in files:
            try:
                grant = client.attach_grant(page_id, f["path"], f.get("size") or 1)
                mid = upload(grant["uploadUrl"], grant["mediaToken"], f["path"])
            except (ConfluenceError, OSError, ValueError) as e:
                log("자료 올리기 실패 %s — %s" % (f.get("name"), str(e)[:80]))
                continue
            out.setdefault(i, []).append({"kind": f["kind"], "name": f["name"], "id": mid, "collection": "contentId-%s" % page_id})
    return out


def write(client, space_key, date, prev_date, name, draft, last_digest, force, log=lambda m: None, files=(), upload=None):
    """칸 기록. 반환 (결과, 기록한 칸 digest 또는 ''). 결과: created|updated|skip_filled|same
    files·upload 가 있으면 페이지가 생긴 뒤 자료를 올려 해당 주제 아래에 넣음(새 페이지는 글로 만든 뒤 한 번 더 교체)"""
    mine_digest = digest(md_to_storage(draft, name))
    placed, _ = place_media(draft, name, files) if upload else ({}, [])
    media, created = None, False
    for attempt in range(1, RETRIES + 2):
        act, body, page, parent, space = plan(client, space_key, date, prev_date, name, draft,
                                              mine_digest if created else last_digest, force or created, media)
        if act == "skip_filled":
            return act, ""
        if placed and media is None and page is not None:
            media = upload_media(client, page["id"], placed, upload, log)
            if media:
                continue  # 자료를 넣은 본문으로 다시 계산
        if act == "same":
            return ("created" if created else "same"), mine_digest
        if act == "create":
            st, res = client.create(space, title_of(date), parent, body)
            if st == ST_OK and placed:
                created = True
                continue
        else:
            st, res = client.update(page, body)
        if st == ST_OK:
            return ("created" if act == "create" or created else "updated"), mine_digest
        if st == ST_STALE and attempt < RETRIES:  # 낡은 snapshot·같은 제목 동시 생성 → 다시 읽음
            log("Confluence 충돌 — 다시 읽고 재시도 %d/%d" % (attempt, RETRIES - 1))
            continue
        raise ConfluenceError("Confluence %s 실패(%s)" % ("생성" if act == "create" else "수정", str(res.get("why") or res.get("status"))[:80]))
    raise ConfluenceError("Confluence 재시도 초과")
