#!/usr/bin/env python3
"""Orca 봇 항목 보고 헬퍼. hub_report 의 Slack 전송을 대신해 `orca bot item` 으로 보고·결정을 남김.

주제 하나(카드 → 작업 번호 → 허브 순) = 항목 하나. 주제 → 항목 id 는 <작업 폴더>/orca-items.json 에 기억함.
info·done·warn·block → 항목 댓글, decide → 항목을 needs-you 로 바꾸고 --ask·--option 으로 선택지 질문.
항목 쓰기는 봇 채팅 실행 안에서만 됨 → '통합' 봇 자동화가 precheck(pending) 뒤 drain 을 부름.
환경: ORCA_BIN orca 실행 파일(시험은 가짜로 교체) · LRM_HUB_DIR 작업 폴더
종료 코드: 0 성공, 1 orca 호출 실패, 2 인자 오류
"""
import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 같은 폴더의 hub_report·decide_card

MAP_NAME = "orca-items.json"
POS_NAME = "orca-drain.json"  # 옮긴 outbox 기록 수. 한 줄 옮긴 뒤에만 늘림


class ItemError(Exception):
    pass


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))


def map_path() -> str:
    return os.path.join(hub_dir(), MAP_NAME)


def run(args: list) -> dict:
    """orca 호출 → JSON 결과. ok=false·비JSON 은 ItemError"""
    cmd = [os.environ.get("ORCA_BIN", "orca"), "bot", "item", *args, "--json"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ItemError(f"orca 실행 실패({type(err).__name__}) — Orca 앱 실행·PATH 확인")
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        raise ItemError(f"orca 응답 해석 실패(종료 {out.returncode}) — {out.stderr.strip()[:200]}")
    if not data.get("ok", out.returncode == 0):
        raise ItemError(f"orca 오류 — {(data.get('error') or {}).get('message', out.stderr.strip())[:200]}")
    return data.get("result", data)


def _item_id(res: dict) -> str:
    item = res.get("item", res)
    iid = (item.get("uid") or item.get("id")) if isinstance(item, dict) else None  # 실제 응답은 item.uid
    if not iid:
        raise ItemError("orca 응답에 항목 id 없음 — `orca bot item list --bot 통합` 으로 확인")
    return iid


@contextlib.contextmanager
def _locked_map():
    os.makedirs(hub_dir(), exist_ok=True)
    with open(map_path() + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(map_path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        tmp = map_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, map_path())


def add(title: str, description: str = "") -> str:
    """봇 채팅 실행 안에서만 됨(Orca 규칙: 항목은 봇이 자기 채팅에서 씀)"""
    args = ["add", "--title", title[:120], "--status", "in-progress"]
    if description:
        args += ["--description", description]
    return _item_id(run(args))


def ensure(topic: str, title: str) -> str:
    """주제의 항목 id. 없으면 만들어 기억함"""
    with _locked_map() as m:
        if iid := m.get(topic):
            return iid
        iid = m[topic] = add(title)
        return iid


def comment(iid: str, text: str, files=()) -> None:
    args = ["comment", iid, "--text", text]
    for f in files:
        args += ["--file", f]
    run(args)


def ask(iid: str, question: str, options: list, recommended: int = 0, body: str = "", files=()) -> None:
    """options: [(문구, 설명)]. 항목을 needs-you 로 바꾸며 선택지 질문을 담"""
    args = ["set", iid, "--status", "needs-you", "--ask", question]
    for label, detail in options:
        args += ["--option", f"{label} | {detail}" if detail else label]
    if recommended:
        args += ["--recommended", str(recommended)]
    if body:
        args += ["--comment", body]
        for f in files:
            args += ["--file", f]
    run(args)


def topic_of(rep: dict) -> str:
    if rep.get("card"):
        return f"card:{rep['card']}"
    if rep.get("task") and rep["task"] != "없음":
        return f"task:{rep['task']}"
    return f"hub:{rep['hub']}"


def deliver(rep: dict) -> str:
    """hub_report 보고 dict → Orca 항목. 반환 항목 id"""
    import decide_card  # 지연 import: CLI 단독 실행 때 불필요

    topic = topic_of(rep)
    first = rep["text"].split("\n", 1)[0]
    iid = ensure(topic, f"[{rep['hub']}] {topic.split(':', 1)[1]} — {first}"[:120])
    files = rep.get("files") or []
    if rep["kind"] == "decide":
        rows = decide_card.options(rep["options"])
        body = f"{rep['decision_id']}\n{rep['text']}"
        ask(iid, first, [(label, res) for _, label, res in rows], int(rep.get("recommend") or 0), body, files)
    else:
        comment(iid, f"[{rep['kind']}] {rep['text']}", files)
    return iid


def _outbox() -> str:
    import hub_report

    return hub_report.outbox_path()


def _pos() -> int:
    try:
        with open(os.path.join(hub_dir(), POS_NAME), encoding="utf-8") as f:
            return int(json.load(f)["done"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _set_pos(n: int) -> None:
    path = os.path.join(hub_dir(), POS_NAME)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"done": n}, f)
    os.replace(path + ".tmp", path)


def pending() -> list:
    """아직 옮기지 않은 outbox 기록"""
    import hub_report

    return hub_report.read_outbox(_outbox())[_pos():]


def drain(limit: int = 20) -> tuple:
    """outbox 새 기록을 차례로 항목에 옮김. 반환 (옮긴 수, 실패 사유). 실패하면 그 줄에서 멈춰 다음 회차가 다시 시도"""
    start = _pos()
    for i, rep in enumerate(pending()[:limit]):
        try:
            deliver(rep)
        except ItemError as err:
            return i, f"{rep.get('id')}: {err}"
        _set_pos(start + i + 1)
    return _pos() - start, ""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orca_item.py", description="Orca 봇 항목 보고 헬퍼")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="항목 만들기. --topic 을 주면 주제에 기억하고 이미 있으면 그 id")
    a.add_argument("--title", required=True)
    a.add_argument("--topic")
    a.add_argument("--description", default="")
    c = sub.add_parser("comment", help="항목 댓글")
    c.add_argument("id")
    c.add_argument("--text", required=True)
    c.add_argument("--file", action="append", default=[])
    n = sub.add_parser("needs-you", help="항목을 needs-you 로 바꾸고 선택지 질문")
    n.add_argument("id")
    n.add_argument("--ask", required=True)
    n.add_argument("--option", action="append", required=True, help="'문구' 또는 '문구 | 설명'(2개 이상)")
    n.add_argument("--recommended", type=int, default=0)
    n.add_argument("--comment", default="")
    n.add_argument("--file", action="append", default=[])
    sub.add_parser("pending", help="옮길 outbox 기록이 있으면 종료 0, 없으면 1(자동화 precheck)")
    d = sub.add_parser("drain", help="outbox 새 기록을 항목으로 옮김(봇 채팅 실행 안에서)")
    d.add_argument("--limit", type=int, default=20)
    args = p.parse_args(argv)
    if args.cmd == "pending":
        return 0 if pending() else 1
    try:
        if args.cmd == "add":
            iid = ensure(args.topic, args.title) if args.topic else add(args.title, args.description)
            print(iid)
        elif args.cmd == "drain":
            n, why = drain(args.limit)
            print(f"옮김 {n}건" + (f" · 멈춤 {why}" if why else ""))
            return 1 if why else 0
        elif args.cmd == "comment":
            comment(args.id, args.text, args.file)
        else:
            if len(args.option) < 2:
                sys.stderr.write("오류: --option 2개 이상\n")
                return 2
            opts = [tuple((o.split(" | ", 1) + [""])[:2]) for o in args.option]
            ask(args.id, args.ask, opts, args.recommended, args.comment, args.file)
    except ItemError as err:
        sys.stderr.write(f"오류: {err}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
