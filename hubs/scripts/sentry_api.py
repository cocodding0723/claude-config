"""Sentry 읽기 어댑터: 프로젝트의 미해결 이슈 목록과 이슈별 최신 이벤트 요약. 쓰기 호출 없음.

조직 이슈 API(GET /api/0/organizations/<org>/issues/?project=…)를 씀. 프로젝트 이슈 API 는 폐기 방향이라 쓰지 않음.
전송 두 가지: Cli(인증된 sentry CLI 의 `sentry api`, 기본) · Http(호출자가 넘긴 토큰). Cli 는 CLI 자체 인증을 써 이 모듈이 토큰을 보지 않음.
실패는 SentryError(종류·HTTP 코드·종료 코드만). 주소·응답 본문·토큰·CLI stderr 는 오류에 싣지 않음.
응답 값(제목·메시지·스택)은 게임 클라이언트가 보낸 데이터라 글로만 씀.
"""
from __future__ import annotations

import json
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

TIMEOUT_S = 30


class SentryError(Exception):
    pass


@dataclass
class Issue:
    id: str
    short_id: str
    title: str
    culprit: str
    level: str
    count: str
    users: int
    first_seen: str
    permalink: str

    @classmethod
    def parse(cls, d: dict) -> "Issue":
        return cls(str(d.get("id") or ""), str(d.get("shortId") or ""), str(d.get("title") or ""), str(d.get("culprit") or ""),
                   str(d.get("level") or ""), str(d.get("count") or ""), int(d.get("userCount") or 0),
                   str(d.get("firstSeen") or ""), str(d.get("permalink") or ""))


@dataclass
class Event:
    """최신 이벤트 요약. frames 는 위쪽(오류 난 호출)부터"""
    environment: str = ""
    release: str = ""
    error: str = ""
    frames: list = field(default_factory=list)

    @classmethod
    def parse(cls, d: dict, lines: int) -> "Event":
        tags = {t.get("key"): str(t.get("value") or "") for t in d.get("tags") or [] if isinstance(t, dict)}
        rel = d.get("release")
        release = str(rel.get("version") or "") if isinstance(rel, dict) else str(rel or "")
        meta = d.get("metadata") or {}
        error = ": ".join(v for v in (str(meta.get("type") or ""), str(meta.get("value") or "")) if v)
        return cls(tags.get("environment") or str(d.get("environment") or ""), tags.get("release") or release, error,
                   _frames(d.get("entries") or [], lines))


def _frames(entries: list, lines: int) -> list:
    """예외 항목의 마지막 값(실제로 던져진 예외) 스택. Sentry 는 바깥 호출→안쪽 순이라 뒤집음"""
    for e in entries:
        if isinstance(e, dict) and e.get("type") == "exception":
            values = (e.get("data") or {}).get("values") or []
            frames = ((values[-1] if values else {}).get("stacktrace") or {}).get("frames") or []
            out = []
            for f in reversed(frames):
                where = f.get("module") or f.get("filename") or "?"
                line = f" line {f['lineNo']}" if f.get("lineNo") else ""
                out.append(f"{where} in {f.get('function') or '?'}{line}")
            return out[:lines]
    return []


class Http:
    """토큰 전송. base: https 주소(예 https://sentry.io). opener: 시험용 주입점(urlopen 형식)"""

    def __init__(self, base: str, token: str, opener=None) -> None:
        if not base.startswith("https://"):
            raise SentryError("주소가 https 아님")
        self.base, self.token, self.opener = base.rstrip("/"), token, opener or _open

    def get(self, path: str):
        """path: /api/0/ 기준 상대 경로"""
        req = urllib.request.Request(f"{self.base}/api/0/{path}", method="GET")
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        try:
            with self.opener(req, timeout=TIMEOUT_S) as res:
                raw = res.read()
        except Exception as err:
            raise SentryError(f"{type(err).__name__} {getattr(err, 'code', '')}".strip()) from None
        return _parse(raw)


class Cli:
    """sentry CLI 전송(`sentry api <경로>`). path 는 실행 파일 절대 경로(launchd 의 짧은 PATH 대비)"""

    def __init__(self, path: str) -> None:
        self.path = path

    def get(self, path: str):
        try:  # stderr 에 요청 정보가 섞일 수 있어 버리고 종료 코드만 씀
            res = subprocess.run([self.path, "api", path], capture_output=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise SentryError(type(err).__name__) from None
        if res.returncode != 0:
            raise SentryError(f"sentry 종료 {res.returncode}")
        return _parse(res.stdout)


class Sentry:
    """transport: Http·Cli 처럼 get(경로)→JSON 을 가진 객체. org·project: 슬러그나 ID"""

    def __init__(self, transport, org: str, project: str, limit: int) -> None:
        self.transport, self.org, self.project, self.limit = transport, org, project, limit

    def issues(self) -> list:
        """미해결 이슈를 처음 본 시각 최신순으로 한 쪽(limit 개)"""
        q = urllib.parse.urlencode({"project": self.project, "query": "is:unresolved", "sort": "new", "limit": self.limit})
        data = self.transport.get(f"organizations/{_seg(self.org)}/issues/?{q}")
        if not isinstance(data, list):
            raise SentryError("응답 형식 오류")
        return [Issue.parse(d) for d in data if isinstance(d, dict) and d.get("id")]

    def latest(self, issue_id: str, lines: int) -> Event:
        data = self.transport.get(f"organizations/{_seg(self.org)}/issues/{_seg(issue_id)}/events/latest/")
        if not isinstance(data, dict):
            raise SentryError("응답 형식 오류")
        return Event.parse(data, lines)


def _parse(raw: bytes):
    try:
        return json.loads(raw or b"null")
    except ValueError:
        raise SentryError("응답 해석 실패") from None


def _seg(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _open(req, timeout):
    """launchd 처럼 인증서 경로가 빈 환경에서도 검증하도록 공용 SSL 문맥을 씀"""
    import tls_ctx
    return urllib.request.urlopen(req, timeout=timeout, context=tls_ctx.ssl_context())
