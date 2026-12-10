#!/usr/bin/env python3
"""기능 항목에 단 오너 답을 모델 없이 그 기능 코디네이터에 바로 전달함(개발짱짱짱 전달 단계 대체, 12-09).

항목 쓰기는 봇 채팅 안에서만 되지만 읽기(`orca bot item list/show`)는 어디서나 됨 → 자동화 precheck 가 이 스크립트만 돌림.
대상: 봇 항목 중 설명 참고 칸 '허브: feat-<기능>'(옛 항목은 제목 머리 '[feat-<기능>]')이 있는 열린 항목.
오너 댓글(actor.kind=owner, 선택지 답 포함)만 옮김. 봇·Orca 댓글은 옮기지 않음.
전송은 item_answer.send → card_actions.deliver: 허브 작업 공간(coord-<허브>-hub)의 살아 있는 코디네이터를 매번 다시 찾으므로 재시작으로 터미널 id 가 바뀌어도 닿음.
기억(<작업 폴더>/item-relay.json): 항목별 마지막 본 이벤트 번호·버전. 처음 실행은 기준만 잡고 옛 답은 보내지 않음.
전달 실패는 다음 회차에 다시 시도하고 FAIL_LIMIT 회면 접고 failed 에 남김(봇이 그것만 손으로 전달).

사용:
  item_relay.py run [--bot 개발짱짱짱] [--dry-run] [--json]   새 오너 답 전달(자동화 precheck: `item_relay.py run; exit 1`)
  item_relay.py status [--item N]                                 기억·실패 목록 출력(봇이 전달 여부 확인)
환경: ORCA_BIN orca 실행 파일 · LRM_HUB_DIR 작업 폴더 · LRM_ITEM_BOT 항목 봇 이름 재정의
종료 코드: 0 성공(보낼 것 없음 포함), 1 일부 전달 실패·orca 조회 실패, 2 인자 오류
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import item_answer  # noqa: E402
import item_asked  # noqa: E402

STATE = "item-relay.json"
SENT_KEEP = 300  # item_answer send 의 이중 전달 검사용 최근 전달 기록
FAIL_LIMIT = 3  # 같은 답이 이만큼 전달 실패하면 접고 봇 몫으로 남김
OPEN = ("needs_you", "in_progress", "waiting", "planned")
BOT_KEY = "ITEM_BOT"  # values.env 의 항목 봇 이름
BOT_DEFAULT = "개발짱짱짱"
TOPIC_RE = re.compile(r"^[-\s]*주제:\s*card:([A-Za-z0-9-]+)\s*$", re.M)


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))


def bot_name() -> str:
    import local_values

    return local_values.get(BOT_KEY, env="LRM_ITEM_BOT") or BOT_DEFAULT


def orca(*args) -> dict:
    """orca bot item … --json 결과. 실패는 RuntimeError(원인 + 조치)"""
    cmd = [os.environ.get("ORCA_BIN", "orca"), "bot", "item", *args, "--json"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        data = json.loads(out.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError) as err:
        raise RuntimeError(f"orca bot item {args[0]} 실패({type(err).__name__}) — Orca 앱 실행 확인")
    if not data.get("ok", out.returncode == 0):
        raise RuntimeError(f"orca bot item {args[0]} 오류 — {(data.get('error') or {}).get('message', '')[:200]}")
    return data.get("result", data)


def hub_of_item(item: dict) -> str:
    return item_answer.hub_in(str(item.get("description") or "")) or item_answer.hub_of(str(item.get("title") or ""))


def epic_of_item(item: dict) -> str:
    """참고 칸 '주제: card:<기능 카드>' 가 하위 카드(점 포함)가 아니면 그 기능 카드"""
    m = TOPIC_RE.search(str(item.get("description") or ""))
    return m.group(1) if m else ""


def feature_items(bot: str, lister=None) -> list:
    """열린 기능 항목 [{number, hub, version, title, description}]"""
    rows, cursor = [], None
    for _ in range(10):
        args = ["list", "--bot", bot, "--limit", "100"] + (["--cursor", cursor] if cursor else [])
        res = (lister or orca)(*args)
        rows += res.get("items") or []
        cursor = res.get("nextCursor")
        if not cursor:
            break
    out = []
    for it in rows:
        hub = hub_of_item(it)
        if hub and str(it.get("status")) in OPEN:
            out.append({"number": int(it["number"]), "hub": hub, "version": it.get("version"),
                        "title": it.get("title", ""), "description": it.get("description", "")})
    return out


def norm(text: str) -> str:
    return " ".join(str(text or "").split())


def relayed(item: str, text: str) -> bool:
    """이 항목의 같은 답을 relay 가 이미 전달했는지(기억 파일 읽기만)"""
    try:
        with open(os.path.join(hub_dir(), STATE), encoding="utf-8") as f:
            sent = json.load(f).get("sent") or []
    except (OSError, ValueError):
        return False
    want = norm(text)
    return any(x.get("item") == str(item) and x.get("text") == want for x in sent)


def ev_num(eid) -> int:
    m = re.match(r"e(\d+)$", str(eid or ""))
    return int(m.group(1)) if m else 0


def owner_answers(events: list, after: int) -> list:
    """after 보다 뒤의 오너 댓글 [(이벤트 번호, 원문, 답한 질문 첫 줄, 선택지 답 여부)]"""
    asked = {e.get("id"): str((e.get("data") or {}).get("question") or (e.get("data") or {}).get("text") or "")
             for e in events}
    out = []
    for e in events:
        n = ev_num(e.get("id"))
        data = e.get("data") or {}
        if n <= after or e.get("kind") != "commented" or (e.get("actor") or {}).get("kind") != "owner":
            continue
        text = str(data.get("text") or "").strip()
        if text:
            out.append((n, text, asked.get(data.get("answers"), "").split("\n", 1)[0][:80], bool(data.get("answers"))))
    return out


FREE_HEAD = "오너 댓글(대기 중인 질문의 답이 아님)"  # 완화 문구를 붙이지 않음: 진짜 지적을 가볍게 보게 됨


def relay_line(item: str, text: str, question: str, answered: bool) -> str:
    """선택지 답은 질문 첫 줄과 함께, 자유 댓글은 머리만 붙여 원문 그대로"""
    if not answered:
        return f"{FREE_HEAD}(봇 항목 #{item}): {' '.join(text.split())}"
    return item_answer.message(f"{text} (질문: {question})" if question else text, item)


def send(hub: str, line: str, deliver=None) -> dict:
    """한 줄 전송. 결과 모양은 item_answer.send 와 같음"""
    if deliver is None:
        import card_actions
        deliver = card_actions.deliver
    r = deliver(hub, line)
    return {"status": r[0], "message": line, "codes": list(r[2])}


@contextlib.contextmanager
def state(save: bool = True):
    os.makedirs(hub_dir(), exist_ok=True)
    path = os.path.join(hub_dir(), STATE)
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data.setdefault("items", {})
        data.setdefault("failed", [])
        data.setdefault("sent", [])
        yield data
        if not save:
            return  # dry-run 은 기억을 바꾸지 않음
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)


def run(bot: str, dry: bool = False, lister=None, shower=None, deliver=None) -> dict:
    """새 오너 답을 전달. 반환 {sent, failed, seen, baseline}"""
    items = feature_items(bot, lister)
    res = {"sent": [], "failed": [], "seen": len(items), "baseline": False}
    with state(not dry) as st:
        first = not st.get("started")
        res["baseline"] = first
        for it in items:
            key = str(it["number"])
            fresh = key not in st["items"]  # 나중에 '허브:' 가 붙어 처음 보는 항목도 옛 답은 보내지 않음(12-10 #453)
            mem = st["items"].setdefault(key, {"after": 0, "version": None, "tries": 0})
            if mem["version"] == it["version"] and not first:
                continue  # 바뀐 게 없는 항목은 show 를 부르지 않음
            events = item_asked.events_of(key, lambda a: (shower or orca)("show", *a))  # 쪽 끝까지(첫 쪽만 읽으면 뒤 답 누락)
            last = max((ev_num(e.get("id")) for e in events), default=0)
            if first or fresh:
                mem.update(after=last, version=it["version"])
                continue
            ok = True
            for n, text, question, answered in owner_answers(events, mem["after"]):
                line = relay_line(key, text, question, answered)
                if dry:
                    res["sent"].append({"item": key, "hub": it["hub"], "message": line})
                    continue
                r = send(it["hub"], line, deliver)
                if r["status"] == "sent":
                    mem.update(after=n, tries=0)
                    st["sent"] = (st["sent"] + [{"item": key, "text": norm(text)}])[-SENT_KEEP:]
                    res["sent"].append({"item": key, "hub": it["hub"], "message": r["message"]})
                    continue
                mem["tries"] = mem.get("tries", 0) + 1
                if mem["tries"] < FAIL_LIMIT:
                    ok = False
                    res["failed"].append({"item": key, "hub": it["hub"], "codes": r.get("codes"), "retry": True})
                    break
                st["failed"].append({"item": key, "hub": it["hub"], "event": f"e{n}", "text": text[:200]})
                res["failed"].append({"item": key, "hub": it["hub"], "codes": r.get("codes"), "retry": False})
                mem.update(after=n, tries=0)
            if ok and not dry:
                mem.update(after=max(mem["after"], last), version=it["version"])
        if not dry:
            st["started"] = True
            st["failed"] = st["failed"][-50:]
        else:
            st["started"] = st.get("started", False)
    return res


def main(argv=None, lister=None, shower=None, deliver=None) -> int:
    p = argparse.ArgumentParser(prog="item_relay.py", description="기능 항목 오너 답을 코디네이터에 바로 전달(모델 없음)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="새 오너 답 전달")
    r.add_argument("--bot", default="")
    r.add_argument("--dry-run", action="store_true", help="보내지 않고 보낼 줄만 출력(기억도 안 바꿈)")
    r.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="기억·실패 목록")
    s.add_argument("--item", default="")
    a = p.parse_args(argv)
    if a.cmd == "status":
        with state() as st:
            view = st if not a.item else {"item": st["items"].get(a.item),
                                         "failed": [f for f in st["failed"] if f["item"] == a.item]}
        print(json.dumps(view, ensure_ascii=False, indent=1))
        return 0
    try:
        res = run(a.bot or bot_name(), a.dry_run, lister, shower, deliver)
    except RuntimeError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        tag = "기준 잡음(옛 답은 보내지 않음)" if res["baseline"] else f"전달 {len(res['sent'])} · 실패 {len(res['failed'])}"
        print(f"기능 항목 {res['seen']}개 · {tag}")
        for x in res["sent"]:
            print(f"  {'(dry) ' if a.dry_run else ''}#{x['item']} → {x['hub']}: {x['message']}")
        for x in res["failed"]:
            print(f"  실패 #{x['item']} → {x['hub']} ({','.join(x['codes'] or []) or '후보 없음'}){' 다음 회차 재시도' if x['retry'] else ' 접음 — 봇이 손으로 전달'}",
                  file=sys.stderr)
    return 1 if res["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
