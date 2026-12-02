#!/usr/bin/env python3
"""스크럼 회의록(Confluence `YYYY-MM-DD 스크럼 회의`)의 본인 칸만 초안으로 바꿈. scrum_post.py 가 Slack 발송 뒤 호출.
- 그날 페이지가 없으면 전날 페이지 양식(사람 칸 머리글·구분선)을 빈 칸으로 복사해 새로 만듦. 전날 페이지도 없으면 기본 칸 목록
- 있으면 `<h1>본인</h1>` 부터 다음 `<h1>`·`<hr>` 전까지만 교체. 다른 칸은 원문 그대로 둠
- 본인 칸에 사람이 쓴 내용(지난번 자동 기록과 다른 글)이 있으면 건너뜀. force 일 때만 덮어씀
- 버전 충돌(409)·같은 제목 생성 경합은 다시 읽고 재시도
인증: Atlassian API 토큰(기본 인증). 토큰은 환경 변수 LRM_CONFLUENCE_TOKEN 또는 macOS 키체인 항목에서 실행 때만 읽음
"""
import base64
import hashlib
import html
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_SECTIONS = ("윤정오", "강찬형", "윤선아", "신수진", "김수빈")  # 전날 페이지가 없을 때 쓰는 기본 칸
EXTRA_SECTION = "기타 논의사항"  # 구분선 아래 칸
EMPTY_BODY = "<ul><li><p /></li></ul><p />"
H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S)
END_RE = re.compile(r"<h1\b|<hr\b")
TAG_RE = re.compile(r"<[^>]+>")
RETRIES = 3
TIMEOUT = 30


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


def md_to_storage(draft, name):
    """초안 마크다운(`# 이름` + 불릿 2단계) → 칸 본문 storage. 머리글은 빼고 목록만"""
    items = []  # [(본문, [하위 본문])]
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
    if not items:
        return EMPTY_BODY
    out = []
    for top, subs in items:
        sub = "<ul>%s</ul>" % "".join("<li><p>%s</p></li>" % inline(s) for s in subs) if subs else ""
        out.append("<li><p>%s</p>%s</li>" % (inline(top), sub))
    return "<ul>%s</ul><p />" % "".join(out)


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


# ---- API ----

class Client:
    """Confluence REST v2. http 를 바꿔 끼우면 시험에서 네트워크 없이 돌림"""

    def __init__(self, base, email, token, http=None):
        self.base = base.rstrip("/")
        self.auth = "Basic " + base64.b64encode(("%s:%s" % (email, token)).encode()).decode()
        self.http = http or self._urllib

    def _urllib(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": self.auth, "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, {"error": e.read()[:300].decode("utf-8", "replace")}
        except (urllib.error.URLError, OSError) as e:
            raise ConfluenceError("Confluence 연결 실패: %s — 네트워크 확인" % e.__class__.__name__)

    def call(self, method, path, body=None, ok=(200,)):
        st, data = self.http(method, path, body)
        if st not in ok:
            if st in (401, 403):
                raise ConfluenceError("Confluence 인증 거부(%d) — CONFLUENCE_EMAIL·API 토큰 확인" % st)
            raise ConfluenceError("Confluence %s %s 실패(%d)" % (method, path.split("?")[0], st))
        return st, data

    def space_id(self, key):
        _, d = self.call("GET", "/wiki/api/v2/spaces?keys=%s" % urllib.parse.quote(key))
        if not d.get("results"):
            raise ConfluenceError("스페이스 %s 없음 — CONFLUENCE_SPACE 확인" % key)
        return d["results"][0]["id"]

    def page(self, space, title):
        """제목이 같은 현재 페이지(storage 본문·버전 포함). 없으면 None"""
        q = urllib.parse.urlencode({"space-id": space, "title": title, "body-format": "storage", "status": "current"})
        _, d = self.call("GET", "/wiki/api/v2/pages?" + q)
        res = d.get("results") or []
        if not res:
            return None
        p = res[0]
        if "body" not in p or "version" not in p:
            _, p = self.call("GET", "/wiki/api/v2/pages/%s?body-format=storage" % p["id"])
        return p

    def create(self, space, title, parent, body):
        data = {"spaceId": space, "status": "current", "title": title,
                "body": {"representation": "storage", "value": body}}
        if parent:
            data["parentId"] = parent
        st, d = self.http("POST", "/wiki/api/v2/pages", data)
        return st, d

    def update(self, page, body):
        data = {"id": page["id"], "status": "current", "title": page["title"],
                "body": {"representation": "storage", "value": body},
                "version": {"number": page["version"]["number"] + 1, "message": "스크럼 초안 자동 기록"}}
        return self.http("PUT", "/wiki/api/v2/pages/%s" % page["id"], data)


def storage_of(page):
    return ((page or {}).get("body") or {}).get("storage", {}).get("value", "")


def plan(client, space_key, date, prev_date, name, draft, last_digest, force):
    """(동작, 새 본문, 페이지 또는 None, 상위 id, 스페이스 id). 동작: create|update|skip_filled|same"""
    space = client.space_id(space_key)
    cur = client.page(space, title_of(date))
    mine = md_to_storage(draft, name)
    if cur is None:
        prev = client.page(space, title_of(prev_date))
        body = replace_section(blank_template(storage_of(prev)), name, mine)
        return "create", body, None, (prev or {}).get("parentId"), space
    body = storage_of(cur)
    span = find_section(body, name)
    if span is None:
        raise ConfluenceError("'%s' 페이지에 '%s' 칸이 없음 — 회의록 양식 확인" % (title_of(date), name))
    section = body[span[0]:span[1]]
    if not force and human_filled(section, last_digest):
        return "skip_filled", body, cur, None, space
    if plain(section) == plain(mine):
        return "same", body, cur, None, space
    return "update", body[:span[0]] + mine + body[span[1]:], cur, None, space


def write(client, space_key, date, prev_date, name, draft, last_digest, force, log=lambda m: None):
    """칸 기록. 반환 (결과, 기록한 칸 digest 또는 ''). 결과: created|updated|skip_filled|same"""
    mine_digest = digest(md_to_storage(draft, name))
    for attempt in range(1, RETRIES + 1):
        act, body, page, parent, space = plan(client, space_key, date, prev_date, name, draft, last_digest, force)
        if act in ("skip_filled", "same"):
            return act, mine_digest if act == "same" else ""
        if act == "create":
            st, _ = client.create(space, title_of(date), parent, body)
            if st in (200, 201):
                return "created", mine_digest
        else:
            st, _ = client.update(page, body)
            if st == 200:
                return "updated", mine_digest
        if st in (400, 409) and attempt < RETRIES:  # 409 버전 충돌, 400 같은 제목 동시 생성
            log("Confluence 충돌(%d) — 다시 읽고 재시도 %d/%d" % (st, attempt, RETRIES - 1))
            continue
        raise ConfluenceError("Confluence %s 실패(%d)" % ("생성" if act == "create" else "수정", st))
    raise ConfluenceError("Confluence 재시도 초과")


def keychain_token(service, account):
    """macOS 키체인 일반 암호. 없으면 빈 문자열(값은 로그에 남기지 않음)"""
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", service, "-a", account, "-w"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""
