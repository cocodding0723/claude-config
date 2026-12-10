#!/usr/bin/env python3
"""Orca 봇 넘기기: 요청마다 새 대화방(--chat new). --reuse 면 허브 대화방 1개를 이어 씀.
왜(12-09): 서로 다른 요청이 한 대화방에 쌓이면 봇이 호출마다 앞 요청 문맥을 다시 읽음(접수가 한 방에 모두 쌓였음).

대화방 찾기 순서: 상태 파일(bot-chats.json)의 id 가 봇 대화방 목록에 살아 있으면 그것 → 제목이 '[허브 <허브>]' 로 시작하는 열린 대화방
→ 없으면 new(제목은 --subject 로 정해지므로 머리에 '[허브 <허브>]' 를 붙임). new 로 보낸 뒤 목록에서 제목으로 id 를 찾아 기록함.
목록 조회가 실패하면 상태 파일 값을 그대로 씀(없으면 new).

사용:
  bot_chat.py get  --hub 허브 [--bot 통합]                     대화방 id 또는 'new' 출력
  bot_chat.py send --hub 허브 --subject 제목 --body 본문 [--bot 통합] [--type handoff|question] [--reuse] [--dry-run]
예:   bot_chat.py send --hub feat-mail --subject 'CI 대기' --body $'범위: PR 1366 CI\n완료 기준: 통과·실패 원인 한 줄 보고'
환경: LRM_HUB_DIR 상태 폴더(기본 ~/.config/lrm-hubs) · LRM_ORCA orca 실행 파일
종료 코드: 0 성공, 1 orca 호출 실패, 2 인자 오류
"""
import argparse
import contextlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import main_terminal as mt  # noqa: E402

HUB_DIR = os.path.expanduser(os.environ.get("LRM_HUB_DIR") or "~/.config/lrm-hubs")
STATE_NAME = "bot-chats.json"
DEFAULT_BOT = "통합"  # 접수·코디네이터 관리 봇(12-02 Ops → 통합 이름 변경)
NEW = "new"
LIST_S, SEND_S = 20, 30


def title_head(hub: str) -> str:
    return f"[허브 {hub}]"


def state_path(hub_dir: str = "") -> str:
    return os.path.join(hub_dir or HUB_DIR, STATE_NAME)


def load(path: str) -> dict:
    with contextlib.suppress(OSError, ValueError):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    return {}


def save(path: str, d: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".bot-chats-", dir=os.path.dirname(os.path.abspath(path)))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def chats(run, bot: str) -> "list | None":
    """열린 대화방 목록. 조회 실패는 None"""
    rc, d = run(["bot", "chats", "--bot", bot, "--json"], LIST_S)
    if rc != 0 or not isinstance(d, dict):
        return None
    rows = (d.get("result") or {}).get("chats")
    return [c for c in rows if isinstance(c, dict) and not c.get("closed")] if isinstance(rows, list) else None


def find(rows: list, hub: str) -> str:
    head = title_head(hub)
    hit = [c for c in rows if str(c.get("title", "")).startswith(head)]
    hit.sort(key=lambda c: c.get("lastActivityAt") or 0, reverse=True)
    return hit[0]["id"] if hit else ""


def resolve(run, hub: str, bot: str = DEFAULT_BOT, path: str = "") -> str:
    """허브의 대화방 id. 없으면 'new'"""
    path = path or state_path()
    known = load(path).get(bot, {}).get(hub, "")
    rows = chats(run, bot)
    if rows is None:
        return known or NEW
    if known and any(c.get("id") == known for c in rows):
        return known
    return find(rows, hub) or NEW


def remember(path: str, bot: str, hub: str, chat: str) -> None:
    d = load(path)
    d.setdefault(bot, {})[hub] = chat
    save(path, d)


def send(run, hub: str, subject: str, body: str, bot: str = DEFAULT_BOT, kind: str = "handoff", path: str = "", dry: bool = False,
         reuse: bool = False) -> tuple:
    """(종료 코드, 대화방 id|'new'). 새 대화방이면 보낸 뒤 제목으로 id 를 찾아 기록(--reuse·watch-pr --runs-in 용)"""
    path = path or state_path()
    chat = resolve(run, hub, bot, path) if reuse else NEW
    head = title_head(hub)
    subj = subject if subject.startswith(head) else f"{head} {subject}"
    args = ["orchestration", "send", "--to", f"bot:{bot}", "--chat", chat, "--type", kind, "--subject", subj, "--body", body, "--json"]
    if dry:
        print("[dry-run] orca " + " ".join(args[:8]) + f" --subject {subj!r}")
        return 0, chat
    rc, _ = run(args, SEND_S)
    if rc != 0:
        return 1, chat
    if chat == NEW:
        rows = chats(run, bot) or []
        chat = find(rows, hub) or NEW
    if chat != NEW:
        remember(path, bot, hub, chat)
    return 0, chat


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="bot_chat.py", description="Orca 봇에 요청마다 새 대화방으로 넘김")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    s = sub.add_parser("send")
    for a in (g, s):
        a.add_argument("--hub", required=True)
        a.add_argument("--bot", default=DEFAULT_BOT)
    s.add_argument("--subject", required=True)
    s.add_argument("--body", required=True, help="범위·완료 기준 포함")
    s.add_argument("--type", default="handoff", choices=("handoff", "question"))
    s.add_argument("--reuse", action="store_true", help="같은 일의 후속만: 허브 대화방에 이어 붙임")
    s.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    orca = mt.find_orca()
    run = lambda a, t: mt.run_orca(orca, a, t)  # noqa: E731
    if args.cmd == "get":
        print(resolve(run, args.hub, args.bot))
        return 0
    rc, chat = send(run, args.hub, args.subject, args.body, args.bot, args.type, dry=args.dry_run, reuse=args.reuse)
    print(chat if rc == 0 else f"오류: 봇 전송 실패 — orca bot list 로 {args.bot} 확인")
    return rc


if __name__ == "__main__":
    sys.exit(main())
