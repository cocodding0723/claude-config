#!/usr/bin/env python3
"""봇 항목의 사용자 답을 그 기능 코디네이터에 전달하고, 기능 코디네이터의 전체 터미널 id 를 찾는다.

기능 보고 항목은 설명 참고 칸에 '허브: feat-<기능>' 을 남긴다(12-07, 제목은 쉬운 말). 옛 항목은 제목 머리 '[feat-<기능>]'.
찾는 순서: --hub → 제목 머리 → --item 의 설명 참고 칸(orca bot item show).
전송은 card_actions.deliver 를 그대로 씀(후보 선택·재조회·막힘 판정을 여기서 다시 만들지 않음).
짧은 터미널 id 는 다른 터미널과 겹칠 수 있어 'term_' 로 시작하는 전체 id 만 씀.

사용:
  item_answer.py send --title '<항목 제목>' --text '<사용자 답 원문>' [--item <항목 번호>] [--decision D-…] [--dry-run] [--json]
  item_answer.py send --hub feat-mailbox --text '<원문>' …          제목 대신 허브를 직접 줌
  item_answer.py terminal --hub feat-mailbox [--output '<create_hub.sh 출력>']   전체 터미널 id 한 줄(없으면 빈 줄, 종료 1)
예:   item_answer.py send --title '[feat-mailbox] 보상 표 — 결정 필요' --item 241 --decision D-0031 --text '2번으로'
--item 이 있고 item_relay 가 같은 답을 이미 보냈으면 보내지 않고 종료 0(--force 로만 다시 보냄).
종료 코드: 0 전달(또는 찾음), 1 전달 실패·불명·막힘·못 찾음, 2 인자 오류(허브를 알 수 없음 포함)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

HUB_RE = re.compile(r"^\s*\[(feat-[A-Za-z0-9._-]+)\]")
REF_RE = re.compile(r"^[-\s]*허브:\s*(feat-[A-Za-z0-9._-]+)\s*$", re.M)  # orca_item.reference 의 참고 칸
TERM_RE = re.compile(r"\bterminal=(term_[A-Za-z0-9_-]+)")
LINE = "사용자 답(봇 항목{item}{did}): {text}"


def hub_of(title: str) -> str:
    """항목 제목 머리의 기능 허브. 기능 보고 항목이 아니면 빈 문자열"""
    m = HUB_RE.match(title or "")
    return m.group(1) if m else ""


def hub_in(description: str) -> str:
    """항목 설명 참고 칸의 기능 허브. 없으면 빈 문자열"""
    m = REF_RE.search(description or "")
    return m.group(1) if m else ""


def item_description(item: str) -> str:
    """항목 설명(orca bot item show). 못 읽으면 빈 문자열"""
    import subprocess
    try:
        out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), "bot", "item", "show", str(item), "--json"],
                             capture_output=True, text=True, timeout=30)
        res = json.loads(out.stdout or "{}").get("result") or {}
        return str((res.get("item") or {}).get("description") or "")
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def message(text: str, item: str = "", did: str = "") -> str:
    """코디네이터에 보낼 한 줄. 원문은 고치지 않고 줄바꿈만 공백으로"""
    return LINE.format(item=f" #{item}" if item else "", did=f", 결정 {did}" if did else "",
                       text=" ".join(text.split()))


def terminal_from_output(out: str) -> str:
    """create_hub.sh 출력의 'terminal=term_…' 전체 id"""
    m = TERM_RE.search(out or "")
    return m.group(1) if m else ""


def terminal_of(hub: str, out: str = "", find=None) -> str:
    """기능 코디네이터의 전체 터미널 id. 출력에 없으면(이미 떠 있던 코디네이터) 살아 있는 코디네이터 중 최근 출력 순 첫째"""
    tid = terminal_from_output(out)
    if tid:
        return tid
    if find is None:
        import card_actions
        find = lambda: card_actions.hub_terminals(hub, writable_only=True)  # noqa: E731
    terms = find() or []
    terms = sorted((t for t in terms if str(t.get("handle", "")).startswith("term_")),
                   key=lambda t: t.get("lastOutputAt") or 0, reverse=True)
    return terms[0]["handle"] if terms else ""


def send(hub: str, text: str, item: str = "", did: str = "", deliver=None, dry: bool = False) -> dict:
    line = message(text, item, did)
    if dry:
        return {"status": "dry_run", "hub": hub, "message": line}
    if deliver is None:
        import card_actions
        deliver = card_actions.deliver
    res = deliver(hub, line)
    status, tried, codes, found = res[0], res[1], list(res[2]), res[3]
    return {"status": status, "hub": hub, "message": line, "tried": tried, "codes": codes, "found": found}


def main(argv=None, deliver=None, find=None, describe=None) -> int:
    p = argparse.ArgumentParser(prog="item_answer.py", description="봇 항목의 사용자 답을 기능 코디네이터에 전달")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--title", default="", help="항목 제목('[feat-<기능>] …')")
    s.add_argument("--hub", default="", help="제목 대신 허브 이름(feat-<기능>)")
    s.add_argument("--text", required=True, help="사용자 답 원문")
    s.add_argument("--item", default="")
    s.add_argument("--decision", default="")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--force", action="store_true", help="relay 가 이미 자동 전달한 답도 다시 보냄")
    t = sub.add_parser("terminal")
    t.add_argument("--hub", required=True)
    t.add_argument("--output", default="")
    a = p.parse_args(argv)
    if a.cmd == "terminal":
        tid = terminal_of(a.hub, a.output, find)
        print(tid)
        return 0 if tid else 1
    hub = a.hub or hub_of(a.title) or (hub_in((describe or item_description)(a.item)) if a.item else "")
    if not HUB_RE.match(f"[{hub}]") or not a.text.strip():
        print("오류: 기능 허브를 알 수 없음 — 항목 설명 참고 칸의 '허브: feat-<기능>'·제목 머리 '[feat-<기능>]' 이 없음. --hub 로 직접 지정", file=sys.stderr)
        return 2
    if a.item and not a.force:
        import item_relay

        if item_relay.relayed(a.item, a.text):  # 옛 규칙의 손 전달과 relay 자동 전달이 겹침(12-10 #453)
            print(f"이미 자동 전달됨: #{a.item} → {hub} (다시 보내려면 --force)")
            return 0
    r = send(hub, a.text, a.item, a.decision, deliver, a.dry_run)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
    elif r["status"] in ("sent", "dry_run"):
        print(f"{r['status']}: {hub} ← {r['message']}")
    else:
        print(f"{r['status']}: {hub} 전달 안 됨({','.join(r['codes']) or '후보 없음'}) — 코디네이터 창(coord-{hub}-hub)에 직접 답하도록 사용자에게 안내", file=sys.stderr)
    return 0 if r["status"] in ("sent", "dry_run") else 1


if __name__ == "__main__":
    sys.exit(main())
