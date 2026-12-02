#!/usr/bin/env python3
"""진행 목록: 진행 스냅샷(progress.json, progress_collect.py 가 90초마다 갱신)을 읽어 Slack 목록을 갱신하고 DM 을 보냄.

스냅샷이 없거나 10분 넘게 낡으면(패널 수집기 멈춤) 그 자리에서 수집해 씀(파일은 쓰지 않음). 장부(feedback-ledger.tsv)가 정본. 이 도구가 만든 행만 상태 파일에 기억해 고치고 완료 처리하며, 손으로 넣은 행은 건드리지 않음.
직전 전송 내용의 해시가 같으면 아무것도 보내지 않음. 목록 갱신·DM 중 하나라도 실패하면 해시를 저장하지 않아 다음 회차에 재시도함
(목록 갱신은 상태 파일 기준 차이만 보내 반복해도 안전, DM 은 성공한 내용의 해시를 따로 저장해 중복 전송 안 함).
행 정리: 끝난 대상(PR 병합·닫힘, 결정 카드 답, 장부 완료)의 행은 완료 체크, 같은 대상(PR·결정·장부 번호)의 행은 1개로 합쳐 나머지는 완료+보관(삭제 아님).
허브 칸은 근거로 바로잡음(PR=head 브랜치 작업 공간의 부모 허브, 결정=카드를 올린 허브, 근거 없으면 '미상'). 새 행은 급함 높은 순 → 종류 → 오래된 순으로 만들고 정렬 열이 있으면 같은 값을 채움(todo_facts·todo_sync).
PR 조회가 실패하면 'PR 조회 실패' 한 줄만 남기고 계속함. 수집기가 직전 PR 값을 유지하므로 PR 행을 완료 처리하지 않음.

환경: LRM_HUB_DIR 작업 폴더 · LRM_PROGRESS 스냅샷 경로(수집 환경 변수는 progress_collect.py 참고) · LRM_DIGEST_STATE 상태 파일
      LRM_DIGEST_NOTIFY DM 전송 스크립트
      LRM_DIGEST_LIST_ID·LRM_DIGEST_LIST_URL Slack 목록 · SLACK_BOT_TOKEN 목록 갱신용(환경 변수로만 받음)
      SLACK_API_BASE API 주소(기본 https://slack.com/api) · LRM_DIGEST_LOCAL_ONLY=1 이면 로컬 주소 외에는 요청 전에 실패(시험용)
종료 코드: 0 성공(변화 없음·PR 조회 실패 포함), 1 목록 갱신 또는 DM 실패(재시도 대상), 2 설정·입력 오류
"""
from __future__ import annotations
import sys

if sys.version_info < (3, 10):  # 하위 모듈이 3.10 문법(X | None)을 씀. launchd 가 시스템 python(3.9)을 잡으면 TypeError 로 조용히 실패하므로 원인·조치를 냄
    print(f"ERROR: Python 3.10 이상 필요(현재 {sys.version_info.major}.{sys.version_info.minor}). plist 의 LRM_PYTHON3·python 경로를 3.10 이상 절대 경로로 바꾸고 install.sh 를 다시 실행", file=sys.stderr)
    sys.exit(2)

import argparse
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import hub_report  # noqa: E402
import progress_collect as pc  # noqa: E402
import slack_list_create  # noqa: E402
import tls_ctx  # noqa: E402
import confirm_items  # noqa: E402
import todo_facts  # noqa: E402
import todo_items  # noqa: E402

HUB_DIR = os.path.expanduser(os.environ.get("LRM_HUB_DIR") or "~/.config/lrm-hubs")
DEFAULT_LIST_ID = "F0CH5KARYBB"
DEFAULT_LIST_URL = "https://w1709475506-et9433868.slack.com/lists/T06M7SZGSP9/F0CH5KARYBB"
DEFAULT_API = "https://slack.com/api"
# 옛 목록(칸 3개)의 열 ID. 새 목록은 봇 목록 상태 파일(bot-list.json)의 columns·options 를 씀
COL_TITLE, COL_DONE, COL_LINK = "Col0CHXNEMP1N", "Col0CH58810LR", "Col0CGN0B5WT1"
LEGACY_COLS = {"title": COL_TITLE, "done": COL_DONE, "link": COL_LINK}
ARCHIVE_AFTER_S = 6 * 3600  # 완료 표시 뒤 이만큼 지나면 보관 칸 체크(보기 필터로 숨김)
DONE_PREFIX = "done:"  # 상태 파일에서 완료 표시한 행의 키 접두사
API_TIMEOUT_S = 15
LIST_FATAL = ("list_not_found", "not_in_channel", "missing_scope", "invalid_auth", "token_revoked")  # 목록 접근 자체가 막힌 오류
GH_TIMEOUT_S = 30
NAMES_MAX = 3
WS_NAMES_MAX = 5
NAME_MAX = 30  # DM 줄에 넣는 항목 이름 길이
TITLE_MAX = 80

DOING, WAIT, BLOCK, BUCKETS, LABEL, ICON = pc.DOING, pc.WAIT, pc.BLOCK, pc.BUCKETS, pc.LABEL, pc.ICON
SNAP_MAX_AGE_S = 600  # 수집기가 이만큼 멈췄으면 스냅샷을 믿지 않고 직접 수집
PR_FAIL_NOTE = "PR 조회 실패"


class Fail(Exception):
    def __init__(self, msg, code=2, api_error=""):
        super().__init__(msg)
        self.code = code
        self.api_error = api_error  # Slack 응답의 error 값(예 list_not_found)


@dataclass
class Item:
    key: str
    bucket: str
    title: str
    link: str = ""
    ref: dict = None  # 원본 메시지 위치. 링크 해석 전 값
    quote: str = ""  # 원본 첫 줄(DM 에 보이는 항목만 조회)
    since: float = 0.0  # 생긴 시각(epoch). 목록 정렬용, 모르면 0
    row: object = None  # 사용자 할 일이면 todo_items.Row. 목록에는 row 가 있는 항목만 올림
    order: object = None  # 정렬 열 값(todo_items.order_value). 목록에 정렬 열이 있을 때만 채움

    def wants_link(self):
        """원본 메시지가 있어야 하는 항목(장부·허브·결정). PR 은 제목에 번호가 있어 제외"""
        return self.key.startswith(("ledger:", "hub:", "decision:"))

    def list_title(self):
        """목록 행 제목: 내부 번호 없이 쉬운 말, 허브 이름은 앞에 짧게"""
        if self.key.startswith("ledger:"):
            return self.title.split(" ", 1)[1] if " " in self.title else self.title  # 앞의 장부 번호(F11 등) 제거
        if self.key.startswith("hub:"):
            return re.sub(r"^((?:\[[^\]]+\] )?[^:\s]+): ", r"\1 · ", self.title)
        if self.key.startswith("decision:"):
            return "결정 · " + (self.title[3:] if self.title.startswith("결정 ") else self.title)
        return self.title

    def line(self):
        return self.row.title if self.row else f"{ICON[self.bucket]} {self.list_title()}"

    def sig(self):
        """목록 행에 보이는 값 묶음. 바뀌면 행을 고침"""
        r = self.row
        return [self.line() if r else self.title, self.bucket, self.link] + ([r.kind, r.urgency, r.hub, r.answer] if r else []) + ([self.order] if self.order is not None else [])


@dataclass
class Conf:
    state: str = ""
    notify: str = ""
    list_id: str = ""
    list_url: str = ""
    api: str = ""
    token: str = ""
    local_only: bool = False
    cols: dict = None  # 열 key → Slack 열 ID
    options: dict = None  # 열 key → {선택 key: Slack 선택지 값}

    def __post_init__(self):
        env = os.environ.get
        self.state = self.state or env("LRM_DIGEST_STATE") or os.path.join(pc.HUB_DIR, "progress-digest.state.json")
        self.notify = self.notify or env("LRM_DIGEST_NOTIFY") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "slack_notify.sh")
        self.list_id = self.list_id or env("LRM_DIGEST_LIST_ID") or DEFAULT_LIST_ID
        self.list_url = self.list_url or env("LRM_DIGEST_LIST_URL") or DEFAULT_LIST_URL
        self.api = (self.api or env("SLACK_API_BASE") or DEFAULT_API).rstrip("/")
        self.token = self.token or env("SLACK_BOT_TOKEN") or ""
        self.local_only = self.local_only or env("LRM_DIGEST_LOCAL_ONLY") == "1"
        if self.cols is None:
            self.cols, self.options = list_columns(env("LRM_BOTLIST_STATE") or slack_list_create.DEFAULT_STATE, self.list_id)


one_line = pc.one_line


def list_columns(state_path, list_id):
    """봇 목록 상태 파일에서 list_id 의 (열 ID, 선택지 값). 기록이 없으면 옛 목록의 열 3개"""
    try:
        with open(os.path.expanduser(state_path), encoding="utf-8") as f:
            lists = (json.load(f) or {}).get("lists") or {}
    except (OSError, ValueError):
        return dict(LEGACY_COLS), {}
    rec = next((r for r in lists.values() if isinstance(r, dict) and r.get("id") == list_id), None)
    if not rec or not isinstance(rec.get("columns"), dict):
        return dict(LEGACY_COLS), {}
    return rec["columns"], rec.get("options") if isinstance(rec.get("options"), dict) else {}


def load_items(use_pr):
    """스냅샷 → (항목, 알림, 허브별 하위 작업 공간 수). 없거나 낡으면 직접 수집(파일 쓰기 없음)"""
    note = []
    try:
        snap = pc.load_snapshot(pc.snapshot_path())
    except pc.SourceError as e:
        snap, note = None, [str(e)]
    if snap is None or time.time() - snap.get("updatedAt", 0) > SNAP_MAX_AGE_S:
        note.append("스냅샷 없음·낡음 — 직접 수집")
        snap = pc.refresh(write=False, use_pr=use_pr)
    items = [Item(i["key"], i["bucket"], i["title"], i.get("link", ""), i.get("ref") if isinstance(i.get("ref"), dict) else None, since=i["since"] if isinstance(i.get("since"), (int, float)) else 0.0) for i in snap["items"]]
    groups = snap.get("groups") if isinstance(snap.get("groups"), dict) else {}
    return items, note + list(snap.get("notes", [])), groups


# ---------- 요약 ----------

def digest_hash(items, groups=None):
    """전송 여부 판단용 해시. 하위 작업 공간은 경고 대상(10개 초과) 허브만 넣어 수가 오르내려도 DM 이 가지 않게 함"""
    warn = sorted(k for k, g in (groups or {}).items() if isinstance(g, dict) and g.get("warn"))
    # 항목 내용만 해시에 넣음. 링크·인용은 일시 실패로 오르내리므로 넣으면 복구 때 같은 DM 이 다시 감(링크는 목록 행에 조용히 보강)
    body = json.dumps([sorted([i.key, i.bucket, i.title] for i in items), warn], ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


QUOTE_MAX = 40


def clean_quote(text):
    """원본 첫 줄 → DM 인용. 링크 문법·서식 문자 제거, 길이 제한. 비밀·로컬 경로가 있으면 빈 값"""
    t = " ".join(str(text or "").split("\n", 1)[0].split())
    t = "".join(c for c in t if c not in "<>|*`\"")
    if hub_report.has_secret(t) or hub_report.local_paths(t):
        return ""
    return one_line(t, QUOTE_MAX)


def card_name(i):
    """'이름 · "원본 첫 줄" <링크|원본>'. 원본이 필요한 항목에 링크가 없으면 '링크 없음'. 링크 문법을 깨는 문자(<>|)는 이름에서 뺌"""
    out = one_line(i.title, NAME_MAX).translate(str.maketrans("", "", "<>|"))
    if i.quote:
        out += f' · "{i.quote}"'
    if not i.wants_link():
        return out
    if i.link:
        return f"{out} <{i.link}|원본>"
    return f"{out} · 카드 링크 없음 ⚠️" if i.key.startswith("decision:") else f"{out} · 링크 없음"


def name_lines(items, limit=NAMES_MAX):
    """항목마다 '- 이름' 한 줄. limit 초과분은 '- 외 n건' 한 줄"""
    out = [f"- {card_name(i)}" for i in items[:limit]]
    extra = len(items) - limit
    return out + ([f"- 외 {extra}건"] if extra > 0 else [])


def ws_lines(groups):
    """허브별 '- 이름 하위 n개(활동 m)' 한 줄씩, 10개 넘으면 ⚠️. 하위가 없는 허브는 생략"""
    rows = [(k, g) for k, g in sorted(groups.items()) if isinstance(g, dict) and g.get("children")]
    out = [f"- {k} 하위 {g['children']}개(활동 {g.get('active', 0)})" + (" ⚠️" if g.get("warn") else "") for k, g in rows[:WS_NAMES_MAX]]
    extra = len(rows) - WS_NAMES_MAX
    return out + ([f"- 외 {extra}곳"] if extra > 0 else [])


def act_state(items):
    """하루 1회 판정용 상태: 사용자 조치가 필요한 항목(대기·막힘) 집합. 다른 칸 개수만 바뀐 갱신은 같은 상태로 봄"""
    keys = sorted(f"{i.bucket}:{i.key}" for i in items if i.bucket in (WAIT, BLOCK))
    return hashlib.sha1("|".join(keys).encode("utf-8")).hexdigest()[:12]


def dm_text(items, list_url, groups=None):
    """첫 줄은 제목(양식 A), 개수·항목은 한 줄에 하나씩 '- ' 로 이음"""
    by = {b: [i for i in items if i.bucket == b] for b, _, _ in BUCKETS}
    lines = ["진행 목록", ""] + [f"- {LABEL[b]} {len(by[b])}" for b, _, _ in BUCKETS] + [f"<{list_url}|목록 열기>"]
    for b in (WAIT, BLOCK):
        if by[b]:
            lines += ["", f"{ICON[b]} {LABEL[b]}"] + name_lines(by[b])
    ws = ws_lines(groups or {})
    if ws:
        lines += ["", "🗂️ 허브 하위 작업 공간"] + ws
    return "\n".join(lines)


def render(items, notes):
    out = []
    for b, name, icon in BUCKETS:
        group = [i for i in items if i.bucket == b]
        out.append(f"{icon} {name} {len(group)}")
        out += [f"  - {i.title}" for i in group]
    out += [f"※ {n}" for n in notes]
    return "\n".join(out)


# ---------- 상태 파일 ----------

def sync_list_id(state, list_id):
    """상태의 행 매핑은 기록한 목록의 행 ID 라 목록이 바뀌면 쓸 수 없음. 목록 ID 가 다르거나(옛 상태는 기록 없음) 행이 있는데 ID 가 없으면 행 매핑·해시를 비우고 새로 시작. 비웠으면 True"""
    reset = bool(state["items"]) and state.get("list_id") != list_id
    if reset:
        state["items"], state["hash"] = {}, ""
    state["list_id"] = list_id
    return reset


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        return {"hash": "", "dm_hash": "", "items": {}, "links": {}}
    except (OSError, ValueError) as e:
        raise Fail(f"상태 파일 읽기 실패({e}) — {path} 확인. 지우면 처음부터 다시 만들며 목록에 같은 행이 한 번 더 생길 수 있음")
    if not isinstance(st, dict) or not isinstance(st.get("items", {}), dict):
        raise Fail(f"상태 파일 형식 오류 — {path} 확인")
    st.setdefault("hash", "")
    st.setdefault("dm_hash", "")
    st.setdefault("items", {})
    if not isinstance(st.get("links"), dict):
        st["links"] = {}
    return st


def save_state(path, st):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".digest-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ---------- Slack ----------

def check_api_base(conf):
    """시험 중 실제 Slack 으로 요청이 새지 않게 로컬 주소만 허용"""
    if not conf.local_only:
        return
    host = urllib.parse.urlparse(conf.api).hostname or ""
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise Fail(f"LRM_DIGEST_LOCAL_ONLY=1 인데 API 주소가 로컬이 아님({conf.api}) — SLACK_API_BASE 를 127.0.0.1 로 지정")


def rich(text):
    return [{"type": "rich_text", "elements": [{"type": "rich_text_section", "elements": [{"type": "text", "text": text}]}]}]


def rich_link(url, label):
    """누르면 열리는 링크 칸 값(rich_text 의 link 요소). 맨 주소 글자는 목록 칸에서 눌리지 않음"""
    return [{"type": "rich_text", "elements": [{"type": "rich_text_section", "elements": [{"type": "link", "url": url, "text": label}]}]}]


def link_label(item):
    return "결정 카드 열기" if item.key.startswith("decision:") else "메시지 열기"


def api(conf, method, body):
    check_api_base(conf)
    if not conf.token:
        raise Fail("SLACK_BOT_TOKEN 없음 — slack-bot.env 를 읽은 환경에서 실행하거나 --no-list 사용", 2)
    req = urllib.request.Request(
        f"{conf.api}/{method}", data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + conf.token, "Content-Type": "application/json; charset=utf-8"})
    opener = urllib.request.build_opener(  # 환경 프록시로 우회 금지
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=tls_ctx.ssl_context()))
    try:
        with opener.open(req, timeout=API_TIMEOUT_S) as r:
            data = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Fail(f"{method} 호출 실패({one_line(str(e), 50)})", 1)
    if not data.get("ok"):
        raise Fail(f"{method} 오류({data.get('error', '알 수 없음')})", 1, data.get("error", ""))
    return data


def api_get(conf, method, params):
    """읽기 전용 Slack 조회(GET). 실패는 Fail(코드 1)"""
    check_api_base(conf)
    if not conf.token:
        raise Fail(f"{method} 조회 불가(SLACK_BOT_TOKEN 없음)", 1)
    req = urllib.request.Request(f"{conf.api}/{method}?" + urllib.parse.urlencode(params), headers={"Authorization": "Bearer " + conf.token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=tls_ctx.ssl_context()))
    try:
        with opener.open(req, timeout=API_TIMEOUT_S) as r:
            data = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Fail(f"{method} 호출 실패({one_line(str(e), 50)})", 1)
    if not data.get("ok"):
        raise Fail(f"{method} 오류({data.get('error', '알 수 없음')})", 1, data.get("error", ""))
    return data


LINK_TTL_S = 24 * 3600  # 링크·인용 캐시 수명


class Links:
    """항목의 원본 메시지 → chat.getPermalink 정식 주소·첫 줄 인용. 손수 만든 주소로 대체하지 않음(조회 실패면 링크 없음 + 경고).
    성공한 조회는 cache(상태 파일의 links 칸)에 LINK_TTL_S 동안 남겨 회차마다 전수 재조회하지 않음. 실패는 캐시하지 않아 다음 회차에 그 항목만 다시 시도.
    offline=True 면 Slack 을 부르지 않고 캐시만 씀(--dry-run)"""

    def __init__(self, conf, cache=None, now=None, warn=None, offline=False):
        self.conf, self.warn, self.offline = conf, warn or (lambda m: print(m, file=sys.stderr)), offline
        self.cache = cache if cache is not None else {}
        self.now = time.time() if now is None else now
        self.failed = set()  # 이번 회차에 이미 실패한 조회(같은 회차 반복 호출 방지)

    def _get(self, key):
        e = self.cache.get(key)
        if isinstance(e, dict) and isinstance(e.get("at"), (int, float)) and self.now - e["at"] < LINK_TTL_S and "v" in e:
            return e["v"]
        return None

    def _put(self, key, value):
        self.cache[key] = {"v": value, "at": self.now}
        return value

    def prune(self):
        """만료·모양 이상 항목 제거"""
        for k in [k for k, e in self.cache.items() if self._get(k) is None]:
            del self.cache[k]

    def _call(self, method, params):
        """API 호출. 실패·오프라인이면 None(실패는 경고, 같은 회차에 같은 호출 반복 안 함)"""
        if self.offline:
            return None
        sig = (method, tuple(sorted(params.items())))
        if sig in self.failed:
            return None
        try:
            return api_get(self.conf, method, params)
        except Fail as e:
            self.failed.add(sig)
            self.warn(f"{method} 조회 실패({e})")
            return None

    def locate(self, ref):
        """ref → [channel, ts, thread_ts] 또는 None. 파일 ref 는 files.info 의 공유 위치"""
        if ref.get("kind") != "file":
            return [ref["channel"], ref["ts"], ""] if ref.get("channel") and ref.get("ts") else None
        key = "loc:" + str(ref.get("file"))
        hit = self._get(key)
        if hit:
            return hit
        d = self._call("files.info", {"file": ref["file"]})
        f = (d or {}).get("file") or {}
        shares = {**(f.get("shares") or {}).get("public", {}), **(f.get("shares") or {}).get("private", {})}
        ch, rows = next(iter(shares.items()), (None, None))
        row = (rows or [{}])[0]
        return self._put(key, [ch, row["ts"], row.get("thread_ts", "")]) if ch and row.get("ts") else None

    def link(self, ref):
        loc = self.locate(ref) if ref else None
        if not loc:
            return ""
        key = f"link:{loc[0]}:{loc[1]}"
        hit = self._get(key)
        if hit:
            return hit
        d = self._call("chat.getPermalink", {"channel": loc[0], "message_ts": loc[1]})
        url = (d or {}).get("permalink") or ""
        return self._put(key, url) if url else ""

    def quote(self, ref):
        loc = self.locate(ref) if ref else None
        if not loc:
            return ""
        key = f"quote:{loc[0]}:{loc[1]}"
        hit = self._get(key)
        if hit is not None:
            return hit
        params = {"channel": loc[0], "oldest": loc[1], "latest": loc[1], "inclusive": "true", "limit": 1}
        if loc[2]:
            d = self._call("conversations.replies", {**params, "ts": loc[2]})
            msg = next((m for m in (d or {}).get("messages") or [] if m.get("ts") == loc[1]), {}) if d else None
        else:
            d = self._call("conversations.history", params)
            msg = ((d or {}).get("messages") or [{}])[0] if d else None
        return self._put(key, clean_quote(msg.get("text"))) if msg is not None else ""  # 실패면 인용만 생략하고 캐시하지 않음


def resolve_links(items, links, dm_items=()):
    """모든 항목의 link 를 정식 주소로 채우고, DM 에 보이는 항목(dm_items)에만 인용을 채움.
    결정 대기에 카드 위치가 없으면 경고(DM 에는 '카드 링크 없음 ⚠️')"""
    for i in items:
        if not i.wants_link():
            continue
        if i.ref is None and i.key.startswith("decision:"):
            links.warn(f"결정 카드 위치(ts) 없음 — {i.key}: DM 에 '카드 링크 없음'으로 표시")
        i.link = links.link(i.ref)
        i.quote = ""
    for i in dm_items:
        if i.link:
            i.quote = links.quote(i.ref)


def dm_visible(items, limit=NAMES_MAX):
    """DM 에 이름이 나가는 항목(답 대기·막힘 각 limit 개)"""
    return [i for b in (WAIT, BLOCK) for i in [x for x in items if x.bucket == b][:limit]]


def plan_list(items, state, now=0.0, dups=()):
    """상태 파일 기준 차이 → [('create'|'update'|'done'|'dedupe'|'archive', item, record_id)]. 손으로 넣은 행은 상태에 없어 대상 아님.
    끝난 행은 상태의 done: 키로 옮겨 ARCHIVE_AFTER_S 뒤 보관 처리. dups 의 키(다른 행에 합쳐진 중복)는 바로 완료+보관"""
    ops, current = [], {i.key: i for i in items}
    for it in items:
        old = state["items"].get(it.key)
        if old is None:
            ops.append(("create", it, ""))
        elif (old.get("sig") or [old["title"], old["bucket"], old.get("link", "")]) != it.sig():  # sig 없는 옛 기록은 제목·종류·링크로 비교
            ops.append(("update", it, old["record"]))
    for key, old in state["items"].items():
        if key.startswith(DONE_PREFIX):
            if now and now - old.get("done_at", now) >= ARCHIVE_AFTER_S:
                ops.append(("archive", Item(key, old["bucket"], old["title"]), old["record"]))
        elif key not in current:
            ops.append(("dedupe" if key in dups else "done", Item(key, old["bucket"], old["title"]), old["record"]))
    # 새 행은 정렬 순서(급함 높은 것 → 종류 → 오래된 것)로 만듦. 목록 API 에 행 순서 변경이 없어 만든 순서가 기본 표시 순서
    order = {WAIT: 0, BLOCK: 1, DOING: 2}
    # 행 정보가 없는 항목(옛 호출)은 종류 대신 답 대기 → 막힘 → 진행 중 순
    rank = lambda it: todo_items.sort_key(it.row) if it.row else (0, order.get(it.bucket, 3), it.since or float("inf"), it.title)  # noqa: E731
    creates = sorted((o for o in ops if o[0] == "create"), key=lambda o: (rank(o[1]), o[1].key))
    return creates + [o for o in ops if o[0] != "create"]


def row_fields(conf, it):
    """행 값 → {열 key: 값}. 목록에 없는 열은 뺌(옛 목록 호환)"""
    out = {"title": {"rich_text": rich(it.line())}}
    if it.link:
        out["link"] = {"rich_text": rich_link(it.link, link_label(it))}
    r = it.row
    if r:
        out["urgency"] = {"number": [r.urgency]}
        out["hub"] = {"rich_text": rich(r.hub)} if r.hub else None
        out["answer"] = {"rich_text": rich(r.answer)}
        out["order"] = {"number": [it.order]} if it.order is not None else None
        pick = (conf.options.get("kind") or {}).get(r.kind)
        out["kind"] = {"select": [pick]} if pick else None
    return {k: v for k, v in out.items() if v and k in conf.cols}


def apply_list(conf, ops, state, now=0.0):
    """차이를 보내고 성공한 것만 상태에 반영. 실패하면 나머지는 다음 회차로 넘김. 반환: 오류 목록"""
    errors = []
    mark = lambda rec, key, **v: {"row_id": rec, "column_id": conf.cols[key], **v}  # noqa: E731
    for op, it, rec in ops:
        try:
            if op == "create":
                fields = [{"column_id": conf.cols[k], **v} for k, v in row_fields(conf, it).items()]
                d = api(conf, "slackLists.items.create", {"list_id": conf.list_id, "initial_fields": fields})
                rid = (d.get("item") or {}).get("id") or d.get("id")
                if not rid:
                    raise Fail("slackLists.items.create 응답에 행 ID 없음", 1)
                state["items"][it.key] = {"record": rid, "title": it.title, "bucket": it.bucket, "link": it.link, "sig": it.sig()}
            elif op == "update":
                cells = [{"row_id": rec, "column_id": conf.cols[k], **v} for k, v in row_fields(conf, it).items()]
                api(conf, "slackLists.items.update", {"list_id": conf.list_id, "cells": cells})
                state["items"][it.key].update(title=it.title, bucket=it.bucket, link=it.link, sig=it.sig())
            elif op == "dedupe":  # 다른 행에 합쳐진 중복: 완료와 보관을 한 번에 체크(삭제 아님)
                cells = [mark(rec, "done", checkbox=True)] + ([mark(rec, "archive", checkbox=True)] if "archive" in conf.cols else [])
                api(conf, "slackLists.items.update", {"list_id": conf.list_id, "cells": cells})
                del state["items"][it.key]
            elif op == "done":
                api(conf, "slackLists.items.update", {"list_id": conf.list_id, "cells": [mark(rec, "done", checkbox=True)]})
                state["items"][DONE_PREFIX + rec] = {**state["items"].pop(it.key), "done_at": now or time.time()}
            else:  # archive
                if "archive" in conf.cols:
                    api(conf, "slackLists.items.update", {"list_id": conf.list_id, "cells": [mark(rec, "archive", checkbox=True)]})
                del state["items"][it.key]
        except Fail as e:
            if e.code == 2:
                raise  # 설정 오류는 나머지도 같으니 중단
            if e.api_error in LIST_FATAL:  # 목록 자체를 못 쓰는 오류는 행마다 반복하지 않고 이번 회차 목록 갱신을 건너뜀(DM 은 계속)
                errors.append(f"목록 갱신 건너뜀({e}) — 봇이 목록 {conf.list_id} 에 접근할 수 있게 해야 함")
                break
            errors.append(f"목록 {op} {it.key}: {e}")
    return errors


def send_dm(conf, text, state=""):
    if not os.path.exists(conf.notify):
        raise Fail(f"DM 전송 스크립트 없음({conf.notify}) — LRM_DIGEST_NOTIFY 확인", 2)
    cmd = [conf.notify, "--kind", "progress", "--title", "진행 목록", "--from", "progress_digest", *(["--state", state] if state else []), text]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail(f"DM 전송 실패({one_line(str(e), 50)})", 1)
    if p.returncode != 0:
        raise Fail(f"DM 전송 실패(종료 코드 {p.returncode}: {one_line(p.stderr, 60)})", 1)


# ---------- 행 정리 ----------

FACTS_KEEP_S = 30 * 24 * 3600  # 근거 캐시 보관 기간


def make_facts(items, state, now, use_pr):
    """근거 조회 객체. 상태 파일의 facts 칸을 캐시로 씀"""
    cache = state.setdefault("facts", {})
    for k in [k for k, v in cache.items() if not isinstance(v, dict) or now - v.get("at", 0) > FACTS_KEEP_S]:
        del cache[k]
    return todo_facts.make_facts([i.key for i in items], cache, now, use_pr)


ACTION_LABEL = {"create": "새 행", "update": "수정", "done": "완료 처리", "dedupe": "합침(완료·보관)", "archive": "보관"}


def describe_ops(ops, state, why):
    """계획된 목록 작업을 사람이 읽는 표 행으로: [{action, key, title, detail}]. 허브 칸이 바뀌는 수정은 '허브 수정'"""
    out = []
    for op, it, _ in ops:
        label, detail = ACTION_LABEL[op], why.get(it.key, ("", ""))[1]
        if op == "update":
            old = (state["items"].get(it.key) or {}).get("sig") or []
            if len(old) > 5 and it.row and old[5] != it.row.hub:
                label, detail = "허브 수정", f"{old[5] or '(빈 칸)'} → {it.row.hub}"
        elif op == "done" and not detail:
            detail = "수집 항목에서 사라짐"
        out.append({"action": label, "key": it.key, "title": it.line(), "detail": detail})
    return out


# ---------- 실행 ----------

def run(conf, a):
    state = load_state(conf.state)
    if sync_list_id(state, conf.list_id):
        print(f"목록이 바뀌어 행 매핑을 새로 시작함(새 목록 {conf.list_id})", file=sys.stderr)
    items, notes, groups = load_items(use_pr=not a.no_pr)
    now = time.time()
    seen = state.setdefault("seen", {})  # 허브 항목의 대기 시간 기준(처음 본 시각)
    same_title = []
    facts_before = json.dumps(state.get("facts"), sort_keys=True)
    facts = make_facts(items, state, now, not a.no_pr)
    # 확인 목록과 같은 선별(confirm_items): 끝난 대상·확인 기록으로 끝난 행·중복을 뺌. 문서 사이트·옆 패널과 항목 집합이 같음
    prefer = [k for k in state["items"] if not k.startswith(DONE_PREFIX)]
    kept, gone_rows = confirm_items.open_rows([(i.key, i.bucket, i.title, i.since) for i in items], now, seen, facts, confirm_items.Store(pc.HUB_DIR), prefer, same_title)
    dropped = {r.key: (kind, why) for r, kind, why in gone_rows}
    gone = set(dropped)  # 목록·DM 에서 뺄 항목: 끝난 대상과 합쳐진 중복(같은 제목 중복은 DM 에 그대로 셈)
    dropped.update({k: ("dup", "같은 제목의 행") for k in same_title})
    rows = {r.key: r for r in kept}
    items = [i for i in items if i.key not in gone]
    todo = [i for i in items if i.key in rows]
    with_order = "order" in conf.cols
    for i in todo:
        i.row = rows[i.key]
        i.order = todo_items.order_value(i.row) if with_order else None
        seen.setdefault(i.key, now)
    for k in [k for k in seen if k not in rows]:
        del seen[k]
    for msg in facts.errors:
        notes.append(msg)
    links = Links(conf, state["links"], offline=a.dry_run)
    shown = dm_visible(items)
    resolve_links(todo + [i for i in shown if i not in todo], links, shown)  # 링크 조회는 목록·DM 에 나가는 항목만
    links.prune()
    digest = digest_hash(items, groups)
    ops = plan_list(todo, state, now, {k for k, (kind, _) in dropped.items() if kind == "dup"})
    table = describe_ops(ops, state, dropped)
    text = dm_text(items, conf.list_url, groups)
    # 해시가 같아도 못 보낸 목록 작업이 남았으면 동기화(--no-list 로 건너뛴 행, 링크만 바뀐 행)
    changed = a.force or digest != state["hash"] or (bool(ops) and not a.no_list)
    result = {
        "counts": {b: sum(1 for i in items if i.bucket == b) for b, _, _ in BUCKETS},
        "items": [{"key": i.key, "bucket": i.bucket, "title": i.title} for i in items],
        "notes": notes, "groups": groups, "changed": changed, "dm": text,
        "list_ops": [{"op": op, "key": it.key, "title": it.line()} for op, it, _ in ops], "changes": table,
    }
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    elif not (a.quiet and not changed):
        print(render(items, notes))
        print("---")
        print("변화 없음 — 전송 안 함" if not changed else f"DM: {text}")
    if a.dry_run:
        if not a.json:
            print(f"(--dry-run) 목록 변경 {len(ops)}건" if ops else "(--dry-run) 목록 변경 없음")
            for c in table:
                print(f"  - {c['action']} · {c['title']} [{c['key']}]" + (f" — {c['detail']}" if c["detail"] else ""))
        return 0
    if not changed:
        if json.dumps(state.get("facts"), sort_keys=True) != facts_before:
            save_state(conf.state, state)  # 변화가 없어도 근거 캐시는 남겨 병합된 PR 을 다시 묻지 않음
        return 0

    errors = []
    if not a.no_list:
        try:
            errors += apply_list(conf, ops, state, now)
        finally:
            save_state(conf.state, state)  # 성공한 행은 실패가 있어도 기억해 중복 생성 방지
    if not a.no_dm and state["dm_hash"] != digest:
        try:
            send_dm(conf, text, act_state(items))
            state["dm_hash"] = digest
        except Fail as e:
            errors.append(str(e))
            if e.code == 2:
                save_state(conf.state, state)
                raise
    if not errors and not a.no_list and not a.no_dm:  # 일부 단계를 건너뛴 실행은 완료로 기록하지 않음
        state["hash"] = digest
    save_state(conf.state, state)
    for e in errors:
        print(e, file=sys.stderr)
    return 1 if errors else 0


def parser():
    p = argparse.ArgumentParser(
        prog="progress_digest.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="장부·허브 상태·내 PR 을 '진행 중 / 답 대기 / 막힘' 으로 묶어 Slack 목록을 갱신하고 DM 을 보냄. 변화가 없으면 아무것도 안 보냄.",
        epilog="환경:" + __doc__.split("환경:", 1)[1] + "\n예:\n  progress_digest.py --dry-run          전송 없이 결과만 출력\n  progress_digest.py --force            변화 없어도 다시 전송\n  progress_digest.py --no-pr --json     PR 조회 없이 JSON 출력\n")
    p.add_argument("--dry-run", action="store_true", help="수집·분류·계획만 출력. 전송·상태 파일 쓰기 없음")
    p.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력")
    p.add_argument("--force", action="store_true", help="직전 전송과 같아도 다시 보냄")
    p.add_argument("--quiet", action="store_true", help="변화 없으면 출력 없음(launchd 로그용)")
    p.add_argument("--no-pr", action="store_true", help="PR 조회 생략")
    p.add_argument("--no-list", action="store_true", help="Slack 목록 갱신 생략")
    p.add_argument("--no-dm", action="store_true", help="DM 생략")
    p.add_argument("--repo", action="append", default=[], help="PR 조회 저장소 owner/name (여러 번 가능)")
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    if a.repo:
        os.environ["LRM_DIGEST_REPOS"] = ",".join(a.repo)  # 직접 수집할 때 수집기가 읽음
    try:
        return run(Conf(), a)
    except Fail as e:
        print(f"오류: {e}", file=sys.stderr)
        return e.code


def _slack_on():  # Slack 발송 차단 스위치(lib/slack_off.sh 와 같은 규칙)
    d = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
    local = os.environ.get("SLACK_API_BASE", "").startswith(("http://127.0.0.1", "http://localhost"))  # 가짜 API(시험)는 실제 발송 아님
    local = local or os.environ.get("LRM_DIGEST_LOCAL_ONLY") == "1"  # 로컬 전용 모드는 원격 주소를 요청 전에 거부함
    return local or os.environ.get("LRM_SLACK") == "on" or os.path.exists(os.path.join(d, "slack-on"))


if __name__ == "__main__":
    if not _slack_on():
        print("ok skipped=slack-off")
        sys.exit(0)
    sys.exit(main())
