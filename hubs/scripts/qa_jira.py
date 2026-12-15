"""Jira 어댑터: 이슈 조회·발급(REST v2, 기본 인증). 작업판 정리(board_sweep)가 씀.

토큰은 slack-bot.env 의 JIRA_EMAIL·JIRA_TOKEN 에서 받고 출력·기록하지 않음.
표준 라이브러리만 씀: launchd 의 python 에 requests 가 없을 수 있음.
"""
import base64
import datetime
import json
import mimetypes
import os
import ssl
import urllib.parse
import urllib.request
import uuid

TIMEOUT_S = 30
SYSTEM_CA = "/etc/ssl/cert.pem"


def _tls_context():
    """python.org 설치본은 인증서 목록이 비어 CERTIFICATE_VERIFY_FAILED. 기본 경로가 비면 macOS 시스템 목록 사용"""
    paths = ssl.get_default_verify_paths()
    if not (paths.cafile and os.path.exists(paths.cafile)) and os.path.exists(SYSTEM_CA):
        return ssl.create_default_context(cafile=SYSTEM_CA)
    return ssl.create_default_context()


def _open(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout, context=_tls_context())


# 작업 순위 맨 앞 라벨(work_rank.OVERRIDE_LABEL). 봇이 붙이면 자기 순위를 자기가 정하게 됨
OVERRIDE_LABEL = "우선"


class JiraError(Exception):
    pass


class Jira:
    def __init__(self, conf: dict, email: str, token: str, opener=_open) -> None:
        self.conf, self.opener = conf, opener
        self.auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode() if email and token else ""

    files = True

    @property
    def ready(self) -> bool:
        return bool(self.auth and self.conf.get("base"))

    def _call(self, path: str, data: bytes | None, ctype: str, extra: dict | None = None) -> dict:
        req = urllib.request.Request(self.conf["base"].rstrip("/") + path, data=data, method="POST" if data is not None else "GET")
        req.add_header("Authorization", self.auth)
        req.add_header("Content-Type", ctype)
        req.add_header("Accept", "application/json")
        for k, v in (extra or {}).items():
            req.add_header(k, v)
        try:
            with self.opener(req, timeout=TIMEOUT_S) as res:
                body = res.read()
        except Exception as err:  # HTTPError 본문에 요청 값이 섞일 수 있어 종류·코드만
            raise JiraError(f"{type(err).__name__} {getattr(err, 'code', '')}".strip()) from None
        return json.loads(body or b"{}")

    def create(self, title: str, description: str, priority: str, today: datetime.date | None = None, labels: list | None = None) -> str:
        c = self.conf
        due = (today or datetime.date.today()) + datetime.timedelta(days=int(c.get("due_days", 7)))
        fields = {"project": {"key": c["project"]}, "issuetype": {"name": c["issue_type"]},
                  "summary": title, "description": description, "priority": {"name": priority},
                  "duedate": due.isoformat()}
        if c.get("assignee"):
            fields["assignee"] = {"accountId": c["assignee"]}
        if c.get("parent"):
            fields["parent"] = {"key": c["parent"]}
        if OVERRIDE_LABEL in (labels or []):
            raise JiraError(f"'{OVERRIDE_LABEL}' 라벨은 사람만 붙임(작업 순위 맨 앞 지정) — 라벨에서 빼고 다시 발급")
        if labels:
            fields["labels"] = list(labels)
        out = self._call("/rest/api/2/issue", json.dumps({"fields": fields}).encode(), "application/json")
        key = out.get("key", "")
        if not key:
            raise JiraError("발급 응답에 키 없음")
        return key

    def attach(self, key: str, name: str, data: bytes) -> None:
        bnd = uuid.uuid4().hex
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        safe = name.replace('"', "_")
        body = (f'--{bnd}\r\nContent-Disposition: form-data; name="file"; filename="{safe}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{bnd}--\r\n".encode()
        self._call(f"/rest/api/2/issue/{key}/attachments", body, f"multipart/form-data; boundary={bnd}",
                   {"X-Atlassian-Token": "no-check"})

    def comment(self, key: str, text: str) -> None:
        self._call(f"/rest/api/2/issue/{key}/comment", json.dumps({"body": text}).encode(), "application/json")

    def search(self, jql: str, fields: str, expand: str = "", limit: int = 100) -> list:
        """JQL 검색 결과 이슈 목록(한 페이지). v2 /search 는 폐지돼 v3 /search/jql 사용"""
        query = urllib.parse.urlencode({k: v for k, v in (("jql", jql), ("fields", fields), ("expand", expand),
                                                          ("maxResults", str(limit))) if v})
        return self._call(f"/rest/api/3/search/jql?{query}", None, "application/json").get("issues") or []

    def transition(self, key: str, name: str) -> None:
        """이름으로 상태 전환. 전환 id 는 워크플로마다 달라 매번 조회함"""
        items = self._call(f"/rest/api/2/issue/{key}/transitions", None, "application/json").get("transitions") or []
        tid = next((t.get("id") for t in items if t.get("name") == name), None)
        if not tid:
            raise JiraError(f"전환 없음: {name}")
        self._call(f"/rest/api/2/issue/{key}/transitions", json.dumps({"transition": {"id": tid}}).encode(), "application/json")

    def read(self, key: str) -> str:
        """티켓 제목+본문. 수정 실행기가 제보 내용을 큐 대신 여기서 읽음(데이터로만 쓰는 값)"""
        f = self._call(f"/rest/api/2/issue/{key}?fields=summary,description", None, "application/json").get("fields") or {}
        return f"{f.get('summary') or ''}\n\n{f.get('description') or ''}".strip()

    def link(self, key: str) -> str:
        return f"{self.conf['base'].rstrip('/')}/browse/{key}"
