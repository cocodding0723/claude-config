#!/usr/bin/env python3
"""보고 출처: 보고가 어떤 사용자 요청에서 나왔는지 찾고, Slack 첫 줄 '📌 요청: …' 을 만듦.

원문은 작업 장부(tasks.jsonl) text 그대로. AI 요약을 넣지 않음. 장부에 없으면 기능 카드 설명의 '## 지시' 칸(사용자 원문 칸).
접수(hub_report)·전송(report_sender) 양쪽이 이 모듈 한 곳을 씀. bd 호출은 하지 않음(카드 조회는 호출 쪽 몫).
환경: LRM_TASKS 장부 경로(기본 <LRM_HUB_DIR>/tasks.jsonl) · LRM_TASK 세션이 맡은 작업 번호(접수 자동 채우기 1순위)
"""
import json
import os
import re

HUB_DIR = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
HERE = os.path.dirname(os.path.realpath(__file__))
EXEMPT_NAME = "report_task_exempt.tsv"  # 설치본은 작업 폴더, 저장소는 hubs/ 에 있음(decide_tier 표와 같은 탐색)
TICKET_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]{1,9}-\d{1,6}(?!\d)")
JIRA_REF = "jira-"  # feature_open.sh 가 기능 카드 external_ref 에 붙이는 머리
ACTIVE = ("배정", "진행", "막힘")  # task_ledger.STATES 중 일이 살아 있는 상태
QUOTE_MAX = 40
DIRECTIVE_HEAD = re.compile(r"^#{1,6}\s*지시\b.*$", re.M)  # board_scope.DIRECTIVE_HEAD 와 같은 양식(카드 템플릿 card-task.md)


def tasks_path() -> str:
    return os.environ.get("LRM_TASKS") or os.path.join(os.environ.get("LRM_HUB_DIR") or HUB_DIR, "tasks.jsonl")


def load_tasks(path: str = "") -> "list | None":
    """장부 행 목록. 파일이 없으면 None(출처 검사를 할 수 없음과 빈 장부를 구분). 깨진 줄은 건너뜀"""
    path = path or tasks_path()
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.readlines()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    rows = []
    for ln in raw:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("text"), str):
            rows.append(d)
    return rows


def ticket_in(text: str) -> str:
    m = TICKET_RE.search(text or "")
    return m.group(0) if m else ""


def by_id(rows: list, task: str) -> "dict | None":
    return next((r for r in rows or [] if r["id"] == task), None)


def by_ticket(rows: list, ticket: str) -> "dict | None":
    """원문에 티켓 번호가 든 행. 여럿이면 가장 먼저 접수된 것(처음 요청)"""
    hits = [r for r in rows or [] if ticket and ticket in TICKET_RE.findall(r["text"])]
    return min(hits, key=lambda r: str(r.get("received_at") or "")) if hits else None


def active_task(rows: list, hub: str) -> str:
    """허브가 맡은 살아 있는 작업 번호. 여럿이면 가장 최근에 갱신된 것, 없으면 ''"""
    live = [r for r in rows or [] if r.get("hub") == hub and r.get("state") in ACTIVE]
    return max(live, key=lambda r: str(r.get("updated_at") or ""))["id"] if live else ""


def guess_task(hub: str, rows: "list | None" = None) -> str:
    """접수 때 --task 없음을 채울 작업 번호. LRM_TASK(세션 지정) → 허브의 살아 있는 작업 순. 장부에 없는 번호는 쓰지 않음"""
    rows = load_tasks() if rows is None else rows
    env = (os.environ.get("LRM_TASK") or "").strip()
    if env and by_id(rows, env):
        return env
    return active_task(rows, hub)


def card_request(desc: str) -> str:
    """카드 설명의 '## 지시' 칸 본문(사용자 원문 칸). 줄바꿈만 공백으로 합침. 비었거나 자리표시뿐이면 ''"""
    m = DIRECTIVE_HEAD.search(desc or "")
    if not m:
        return ""
    body = desc[m.end():]
    nxt = re.search(r"^#{1,6}\s", body, re.M)
    body = body[:nxt.start()] if nxt else body
    body = re.sub(r"<[^>\n]*>", "", body)
    lines = [re.sub(r"^[-*]\s*", "", ln).strip() for ln in body.splitlines()]
    text = " ".join(ln for ln in lines if ln)
    return text if re.search(r"[\w가-힣]", text) else ""


def card_ticket(card: dict) -> str:
    ref = str(card.get("external_ref") or "")
    if ref.startswith(JIRA_REF):
        return ref[len(JIRA_REF):]
    return ticket_in(str(card.get("title") or ""))


def from_task(row: dict) -> dict:
    return {"text": row["text"], "at": str(row.get("received_at") or ""), "ticket": ticket_in(row["text"]), "task": row["id"]}


def from_card(card: dict, rows: list) -> "dict | None":
    """기능 카드 → 출처. 티켓이 장부 원문에 있으면 장부 행이 우선(사용자 원문), 아니면 카드 '## 지시' 칸"""
    ticket = card_ticket(card)
    row = by_ticket(rows, ticket) if ticket else None
    if row:
        return from_task(row)
    text = card_request(str(card.get("description") or ""))
    if not text:
        return None
    return {"text": text, "at": str(card.get("created_at") or ""), "ticket": ticket, "task": ""}


def line(origin: dict) -> str:
    """'📌 요청: "<원문 앞 40자…>" — <접수일> · <티켓>'. 접수일·티켓은 있을 때만"""
    text = " ".join((origin.get("text") or "").split()).replace('"', "'")
    quote = text if len(text) <= QUOTE_MAX else text[:QUOTE_MAX] + "…"
    tail = [x for x in (str(origin.get("at") or "")[:10], origin.get("ticket") or "") if x]
    return f'📌 요청: "{quote}"' + (" — " + " · ".join(tail) if tail else "")


def exempt_hubs(path: str = "") -> set:
    """사람 요청 없이 도는 자동 보고 허브(작업 번호 검사 예외). 표: 한 줄 = '허브<TAB>설명', # 은 주석"""
    path = path or next((p for d in (os.environ.get("LRM_HUB_DIR") or HUB_DIR, os.path.join(HERE, ".."))
                         if os.path.isfile(p := os.path.join(d, EXEMPT_NAME))), "")
    try:
        with open(path, encoding="utf-8") as f:
            return {ln.split("\t")[0].strip() for ln in f if ln.strip() and not ln.startswith("#")}
    except OSError:
        return set()
