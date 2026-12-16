#!/usr/bin/env python3
"""작업 현황 문서 한 장(12-16 항목 780). 줄 목록 → 마크다운, 문서 갱신 인자.

새로 집계하지 않음. 줄은 item_progress.collect 가 기존 원료(progress.json·기능 현황판·coord_watch·work_rank·시한 표)에서 만듦.
문서 쓰기는 MCP(Claude Docs)라 봇 실행이 함: payload 가 update 인자를 내고, 봇이 그대로 넘김.
칸 순서는 오너 결정(12-16): 빨강(시한 넘김·순위 역전·유기) → 오너 결정 → 진행 → 대기 → 막힘 → 오늘 끝남.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

SECTIONS = (
    ("red", "🔴 빨강 — 시한 넘김·순위 역전·유기"),
    ("decide", "🟡 오너 결정"),
    ("doing", "🟢 진행"),
    ("wait", "⏳ 대기"),
    ("block", "🚧 막힘"),
    ("done", "✅ 오늘 끝남"),
)
KEYS = tuple(k for k, _ in SECTIONS)
SECTION_MAX = 40  # 칸마다 보이는 줄 수. 넘치면 '외 N건'


@dataclass(frozen=True)
class Doc:
    """고정 문서 주소. 환경 변수로만 바꿈"""
    project: str = "87e8deef-716f-4678-8f7d-b63f70c3b33d"
    node: str = "b724045a-82dd"
    link: str = "https://claude.ai/artifact/HnQ1njNmXW5G7nLmwJQapC"

    @classmethod
    def from_env(cls) -> "Doc":
        return cls(os.environ.get("LRM_STATUS_DOC_PROJECT") or cls.project,
                   os.environ.get("LRM_STATUS_DOC_NODE") or cls.node,
                   os.environ.get("LRM_STATUS_DOC_LINK") or cls.link)


@dataclass
class Row:
    section: str
    name: str
    what: str = ""
    link: str = ""
    key: str = ""  # 같은 대상(허브·PR)을 한 줄로 합칠 때 씀
    tags: list = field(default_factory=list)
    of: str = ""  # 소속 대상(허브). 그 대상의 빨강 줄이 있으면 이 줄은 뺌


def merge(rows: list) -> list:
    """같은 key 는 앞 칸(빨강 우선) 한 줄로. 빨강끼리는 사유·본문을 모아 붙임. 오너 결정 줄은 빨강과 겹쳐도 따로 남김.
    소속(of) 허브가 빨강이면 그 허브의 진행 줄만 뺌(대기·막힘 이유는 남김)"""
    order = {k: i for i, k in enumerate(KEYS)}
    out, seen = [], {}
    merged_prs = {r.key for r in rows if r.section == "done" and r.key.startswith("pr:")}
    rows = [r for r in rows if r.section == "done" or r.key not in merged_prs]  # 병합된 PR 은 캐시된 진행 줄보다 '오늘 끝남' 우선
    for r in sorted(rows, key=lambda r: order.get(r.section, len(KEYS))):
        if r.of and r.section == "doing" and getattr(seen.get(r.of), "section", "") == "red":
            continue
        if r.key and r.key in seen:
            first = seen[r.key]
            if r.section == "red" and first.section == "red":
                first.tags += [t for t in r.tags if t not in first.tags]
                if r.what and r.what not in first.what:
                    first.what = f"{first.what} · {r.what}" if first.what else r.what
                continue
            if r.section == "block" and first.section == "red" and r.what:
                first.what = f"{first.what} · 막힘: {r.what}" if first.what else f"막힘: {r.what}"
                continue
            if r.section != "decide":
                continue
            out.append(r)
            continue
        if r.key:
            seen[r.key] = r
        out.append(r)
    return out


def flat(text: str) -> str:
    return " ".join(text.split())


def line(r: Row) -> str:
    name = f"[{flat(r.name)}]({r.link})" if r.link else flat(r.name)
    tags = f" **{' · '.join(r.tags)}**" if r.tags else ""
    return f"- {name}{tags}" + (f" — {flat(r.what)}" if r.what else "")


def render(rows: list, stamp: str, notes: tuple = ()) -> str:
    """rows → 문서 본문(제목 아래). stamp 는 갱신 시각 글. 해시는 stamp 를 뺀 본문으로"""
    rows = merge(rows)
    counts = {k: sum(r.section == k for r in rows) for k in KEYS}
    out = [f"갱신 {stamp} · 2분마다 자동. 손으로 고치면 다음 갱신 때 덮임", "",
           " · ".join(f"{title.split(' — ')[0]} {counts[k]}" for k, title in SECTIONS)]
    out += [f"- {n}" for n in notes]
    for key, title in SECTIONS:
        mine = [r for r in rows if r.section == key]
        out += ["", f"## {title}", ""]
        if not mine:
            out.append("없음")
            continue
        out += [line(r) for r in mine[:SECTION_MAX]]
        if len(mine) > SECTION_MAX:
            out.append(f"- 외 {len(mine) - SECTION_MAX}건")
    return "\n".join(out) + "\n"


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
    if not ids:
        op = {"op": "insert", "target": {"kind": "root"}, "side": "end",
              "source": {"from": {"kind": "inline", "content": text}, "as": "markdown"}}
    else:
        op = {"op": "replace", "target": {"kind": "blocks", "ids": ids}, "ifRev": rev,
              "with": {"from": {"kind": "inline", "content": text}, "as": "markdown"}}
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
