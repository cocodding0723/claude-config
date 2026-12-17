#!/usr/bin/env python3
"""작업 현황 문서 한 장(12-16 항목 780). 줄 목록 → 마크다운, 문서 갱신 인자.

새로 집계하지 않음. 줄은 item_progress.collect 가 기존 원료(progress.json·기능 현황판·coord_watch·work_rank·시한 표)에서 만듦.
문서 쓰기는 MCP(Claude Docs)라 봇 실행이 함: payload 가 update 인자를 내고, 봇이 그대로 넘김.
칸 순서(12-17 오너 지적 반영): 한눈에 3줄 → 빨강 → 오너가 할 일 → 누가 무엇을 하나 → 허브 막힘·대기 → 열린 PR → 흐름 그림 → 오늘 끝남 → 보관(정지 허브) → 참고(수집 실패).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime

SECTIONS = (
    ("red", "🔴 빨강 — 시한 넘김·무활동·순위 역전"),
    ("owner", "🙋 오너가 할 일"),
    ("agent", "🤖 누가 무엇을 하나"),
    ("hub", "🚧 지금 허브의 막힘·대기"),
    ("pr", "🔀 열린 PR"),
    ("done", "✅ 오늘 끝남"),
    ("archive", "🗄 보관 — 오래 멈춘 정지 허브"),
)
KEYS = tuple(k for k, _ in SECTIONS)
SECTION_MAX = 40  # 칸마다 보이는 줄 수. 넘치면 '외 N건'
NEXT = {  # 빨강 사유 → 다음 행동
    "유기": "코디네이터 창을 다시 열어 이어 가거나 기능을 닫음",
    "시한 넘김": "작업자 상태를 보고 막힌 곳을 풀거나 시한을 다시 잡음",
    "순위 역전": "낮은 순위 작업을 멈추고 높은 순위부터 이어 감",
    "순위 판정 어긋남": "사유 칸의 명령으로 스프린트 시작일을 맞춤",
}
OWNER_KINDS = ("결정", "병합 승인", "ready 승인", "답")
RISK = ("충돌", "CI 실패", "변경 요청", "AI 리뷰 실패")  # PR 위험 순서(앞이 더 급함)
FLOW = "flow"  # 흐름 그림 embed 블록 이름


@dataclass(frozen=True)
class Doc:
    """고정 문서 주소와 흐름 그림 위젯. 환경 변수로만 바꿈. diagram 이 비면 그림 칸 없이 참고에 한 줄"""
    project: str = "87e8deef-716f-4678-8f7d-b63f70c3b33d"
    node: str = "b724045a-82dd"
    link: str = "https://claude.ai/artifact/HnQ1njNmXW5G7nLmwJQapC"
    diagram: str = ""

    @classmethod
    def from_env(cls) -> "Doc":
        return cls(os.environ.get("LRM_STATUS_DOC_PROJECT") or cls.project,
                   os.environ.get("LRM_STATUS_DOC_NODE") or cls.node,
                   os.environ.get("LRM_STATUS_DOC_LINK") or cls.link,
                   os.environ.get("LRM_STATUS_DOC_DIAGRAM") or cls.diagram)


@dataclass
class Row:
    section: str
    name: str
    what: str = ""
    link: str = ""
    key: str = ""  # 같은 대상(허브·PR)을 한 줄로 합칠 때 씀
    tags: list = field(default_factory=list)
    of: str = ""  # 소속 대상(허브). 그 대상의 빨강 줄이 있으면 이 줄은 뺌
    since: float = 0.0  # 기다리기 시작한 시각(오너 할 일·PR 나이·마지막 활동)
    cols: dict = field(default_factory=dict)  # 표 칸(PR: draft·ci·ai·conflict·review·owner)


def merge(rows: list) -> list:
    """같은 key 는 앞 칸(빨강 우선) 한 줄로. 빨강끼리는 사유·본문을 모아 붙이고, 허브 막힘은 빨강 줄에 붙임.
    오너 할 일·작업자 줄은 빨강과 겹쳐도 따로 남김. 소속(of) 허브가 빨강이면 그 허브의 진행 줄만 뺌. 오늘 병합된 PR 은 열린 PR 표에서 뺌"""
    order = {k: i for i, k in enumerate(KEYS)}
    out, seen = [], {}
    merged_prs = {r.key for r in rows if r.section == "done" and r.key.startswith("pr:")}
    rows = [r for r in rows if r.section == "done" or r.key.removesuffix(":merge") not in merged_prs]
    for r in sorted(rows, key=lambda r: order.get(r.section, len(KEYS))):
        if r.of and r.section == "hub" and "진행" in r.tags and getattr(seen.get(r.of), "section", "") == "red":
            continue
        if r.key and r.key in seen:
            first = seen[r.key]
            if r.section == "red" and first.section == "red":
                first.tags += [t for t in r.tags if t not in first.tags]
                if r.what and r.what not in first.what:
                    first.what = f"{first.what} · {r.what}" if first.what else r.what
                continue
            if r.section == "hub" and first.section == "red" and r.what:
                first.what = f"{first.what} · 막힘: {r.what}" if first.what else f"막힘: {r.what}"
                continue
            if r.section in ("owner", "agent"):
                out.append(r)
            continue
        if r.key:
            seen[r.key] = r
        out.append(r)
    return out


def flat(text: str) -> str:
    return " ".join(str(text).split())


def cell(text: str) -> str:
    return flat(text).replace("|", "\\|") or "—"


def linked(r: Row) -> str:
    return f"[{cell(r.name)}]({r.link})" if r.link else cell(r.name)


def line(r: Row) -> str:
    tags = f" **{' · '.join(r.tags)}**" if r.tags else ""
    return f"- {linked(r)}{tags}" + (f" — {flat(r.what)}" if r.what else "")


def ago(at: float, now: float) -> str:
    """기다린 정도. 문서 해시가 2분마다 바뀌지 않게 시작 날짜·큰 구간만 씀"""
    if not at:
        return "모름"
    stamp = datetime.fromtimestamp(at)
    days = (datetime.fromtimestamp(now).date() - stamp.date()).days
    return f"{stamp:%m-%d}부터({days}일)" if days > 0 else f"오늘 {stamp:%H}시대부터"


def seen_ago(at: float, now: float) -> str:
    """마지막 활동. 30분·3시간 구간과 날짜"""
    if not at:
        return "모름"
    gap = now - at
    if gap < 1800:
        return "30분 안"
    if gap < 3 * 3600:
        return "3시간 안"
    return ago(at, now).replace("부터", "")


def table(head: tuple, body: list) -> list:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in body]


def capped(mine: list, fmt) -> tuple:
    return [fmt(r) for r in mine[:SECTION_MAX]], (len(mine) - SECTION_MAX if len(mine) > SECTION_MAX else 0)


def pr_risk(r: Row) -> list:
    c = r.cols
    return [w for w, hit in zip(RISK, (c.get("conflict") == "충돌", c.get("ci") == "실패", c.get("review") == "변경 요청", c.get("ai") == "실패")) if hit]


def pr_order(r: Row) -> tuple:
    risk = pr_risk(r)
    return (RISK.index(risk[0]) if risk else len(RISK), r.cols.get("draft") == "draft", r.since or 0)


def owner_kind(r: Row) -> str:
    return r.tags[0] if r.tags else OWNER_KINDS[-1]


def summary(by: dict, now: float) -> list:
    agents = by["agent"]
    coords = [r for r in agents if r.cols.get("who") == "코디네이터"]
    workers = [r for r in agents if r.cols.get("who") == "작업자" and r.cols.get("state") != "모름"]
    busy = sum(1 for r in workers if r.cols.get("state") == "작업 중")
    prs = by["pr"]
    risky = [r for r in prs if pr_risk(r)]
    blocks = [r for r in by["hub"] if "막힘" in r.tags]
    owner = by["owner"]
    kinds = " · ".join(f"{k} {n}" for k in OWNER_KINDS if (n := sum(owner_kind(r) == k for r in owner)))
    oldest = min((r for r in owner if r.since), key=lambda r: r.since, default=None)
    return [
        f"- **지금 도는 일**: 코디네이터 {len(coords)}개 · 작업자 {len(workers)}개(작업 중 {busy}) · 열린 PR {len(prs)}개(draft {sum(r.cols.get('draft') == 'draft' for r in prs)})",
        f"- **막힌 일**: 빨강 {len(by['red'])}건 · 허브 막힘 {len(blocks)}건 · 위험한 PR {len(risky)}건(충돌·CI 실패·변경 요청·AI 리뷰 실패)",
        f"- **오너가 할 일**: {len(owner)}건" + (f"({kinds})" if kinds else "")
        + (f" — 가장 오래 기다린 것: {flat(oldest.name)[:40]}, {ago(oldest.since, now)}" if oldest else ""),
    ]


def render(rows: list, stamp: str, notes: tuple = (), now: float = 0.0, diagram: bool = False) -> str:
    """rows → 문서 본문(제목 아래). stamp 는 갱신 시각 글. 해시는 stamp 를 뺀 본문으로. diagram 이면 흐름 그림 embed 자리를 둠"""
    rows = merge(rows)
    by = {k: [r for r in rows if r.section == k] for k in KEYS}
    by["pr"].sort(key=pr_order)
    by["owner"].sort(key=lambda r: (r.since or float("inf")))
    title = dict(SECTIONS)
    out = [f"갱신 {stamp} · 2분마다 자동. 손으로 고치면 다음 갱신 때 덮임", "", "## 한눈에", ""] + summary(by, now)

    def head(key, n=None):
        out.extend(["", f"## {title[key]} {len(by[key]) if n is None else n}", ""])
        return by[key]

    def more(left):
        if left:
            out.append(f"\n외 {left}건")

    red = head("red")
    if not red:
        out.append("없음")
    else:
        body, left = capped(red, lambda r: (linked(r), cell(" · ".join(r.tags)), cell(r.what), cell(" / ".join(NEXT.get(t, "") for t in r.tags if t in NEXT))))
        out += table(("무엇", "왜 빨강", "사유", "다음 행동"), body)
        more(left)
    owner = head("owner")
    if not owner:
        out.append("없음")
    else:
        body, left = capped(owner, lambda r: (owner_kind(r), linked(r), cell(r.what), ago(r.since, now)))
        out += table(("할 일", "무엇", "어디", "기다림"), body)
        more(left)
    idle = [r for r in by["agent"] if r.cols.get("who") == "작업자" and r.cols.get("state") == "모름"]
    agents = [r for r in by["agent"] if r not in idle]
    head("agent", len(agents))
    if not agents:
        out.append("없음")
    else:
        body, left = capped(agents, lambda r: (cell(r.cols.get("who", "")), linked(r), cell(r.what), seen_ago(r.since, now), cell(r.cols.get("state", ""))))
        out += table(("누구", "이름", "무엇", "마지막 활동", "상태"), body)
        more(left)
    if idle:
        out += ["", f"상태를 모르는 작업자 {len(idle)}개는 표에서 뺌(대부분 끝난 작업 공간, 정리 후보)."]
    hubs = head("hub")
    if not hubs:
        out.append("없음")
    else:
        body, left = capped(sorted(hubs, key=lambda r: ("진행" in r.tags, r.name)), line)
        out += body
        more(left)
    prs = head("pr")
    if not prs:
        out.append("없음")
    else:
        body, left = capped(prs, lambda r: (linked(r), cell(r.what), r.cols.get("draft", "—"), r.cols.get("ci", "—"), r.cols.get("ai", "—"),
                                            r.cols.get("conflict", "—"), ago(r.since, now).replace("부터", ""), cell(r.cols.get("owner", "")),
                                            cell(" · ".join(pr_risk(r)))))
        out += table(("PR", "제목", "상태", "CI", "AI 리뷰", "충돌", "나이", "담당", "위험"), body)
        more(left)
    if diagram:
        out += ["", "## 🗺 흐름", "", f"<?claude block {FLOW}?>", "",
                "봇이 일감을 코디네이터에 넘기고, 코디네이터가 작업자에게 나눠 PR 을 만들고, PR 은 CI·AI 리뷰를 거쳐 오너 병합 승인으로 끝남."]
    done = head("done")
    if not done:
        out.append("없음")
    else:
        body, left = capped(done, line)
        out += body
        more(left)
    arch = stopped(by["archive"])
    head("archive", len(arch))
    out += archive_lines(arch)
    out += ["", "## 참고", ""] + ([f"- {n}" for n in notes] or ["- 수집 실패 없음"])
    if not diagram:
        out.append("- 흐름 그림: 위젯 미설정(LRM_STATUS_DOC_DIAGRAM)")
    return "\n".join(out) + "\n"


ARCHIVE_DATE = re.compile(r"마지막 갱신 (\d\d-\d\d)")


def stopped(rows: list) -> list:
    """같은 정지 허브의 대기·막힘 두 줄은 하나로"""
    return list({flat(r.name).split(" — ")[0]: r for r in rows}.values())


def archive_lines(rows: list) -> list:
    """정지 허브는 개수·가장 오래된 것·사용자 답이 걸린 수만"""
    if not rows:
        return ["없음"]
    dated = sorted(((m.group(1), r) for r in rows if (m := ARCHIVE_DATE.search(r.name + r.what))), key=lambda x: x[0])
    waiting = sum(1 for r in rows if "사용자" in r.name + r.what)
    out = [f"정지 허브 {len(rows)}개. 세션 없이 낡아 지금 일에서 뺌. 사용자 답이 걸린 것 {waiting}개."]
    if dated:
        day, r = dated[0]
        out.append(f"가장 오래된 것: {flat(r.name)[:80]}")
    return out


def digest(text: str) -> str:
    body = text.split("\n", 1)[1] if "\n" in text else text  # 첫 줄(갱신 시각)은 빼고 비교
    return hashlib.sha1(body.encode()).hexdigest()[:12]


def top_ids(xml: str) -> tuple:
    """outline 읽기 결과(xml) → (rev, 제목 뒤 최상위 블록 전체 id 목록). 짧은 id(.90)는 바로 위 전체 id 의 앞부분을 붙임"""
    root = ET.fromstring(xml)
    prefix, full = "", {}
    for el in root.iter():
        bid = el.get("id")
        if not bid:
            continue
        if bid.startswith("."):
            bid = prefix + bid
        else:
            prefix = bid.split(".")[0]
        full[id(el)] = bid
    ids = [full[id(el)] for el in root if id(el) in full]
    return int(root.get("rev") or 0), ids[1:]


def payload(xml: str, text: str, doc: Doc) -> dict:
    """Claude Docs update 인자. 제목만 두고 나머지를 새 본문으로. ifRev 라 그사이 사람이 고쳤으면 거부되고 다음 회차에 다시"""
    rev, ids = top_ids(xml)
    source = {"from": {"kind": "inline", "content": text}, "as": "markdown"}
    if doc.diagram and f"<?claude block {FLOW}?>" in text:
        source["blocks"] = {FLOW: {"type": "embed", "ref": f"node/{doc.diagram}", "caption": "봇 → 코디네이터 → 작업자 → PR 흐름 · PUML"}}
    if not ids:
        op = {"op": "insert", "target": {"kind": "root"}, "side": "end", "source": source}
    else:
        op = {"op": "replace", "target": {"kind": "blocks", "ids": ids}, "ifRev": rev, "with": source}
    return {"ref": {"object": "node", "id": doc.node}, "engine": "prose",
            "container": {"kind": "project", "id": doc.project}, "payload": {"ops": [op]}}


def outline_args(doc: Doc) -> dict:
    """봇이 먼저 부르는 read 인자"""
    return {"ref": {"object": "node", "id": doc.node}, "engine": "prose",
            "container": {"kind": "project", "id": doc.project}, "payload": {"projection": "outline"}}


def xml_of(raw: str) -> str:
    """read 결과 전체(JSON) 또는 xml 만 → xml. JSON 의 rev 가 xml 머리에 없으면 붙임"""
    raw = raw.strip()
    if not raw.startswith("{"):
        m = re.search(r"<doc[\s\S]*</doc>", raw)
        return m.group(0) if m else raw
    d = json.loads(raw)
    body = d.get("data") or d
    xml, rev = body.get("xml") or "", body.get("rev") or d.get("rev")
    if rev and not re.match(r"<doc[^>]*\srev=", xml):
        xml = re.sub(r"^<doc", f"<doc rev='{int(rev)}'", xml, count=1)
    return xml
