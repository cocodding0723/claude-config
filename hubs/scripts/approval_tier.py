#!/usr/bin/env python3
"""승인 등급(auto·owner) 판정·사후 보고 기록·하루 두 번 결재 묶음(사장님 12-06).

auto  추천안이 정해진 일상 승인(빨리감기·dev 받기·초안 미리보기·ready·CI 재실행). 사람 없이 진행하고 approval-auto.jsonl 에 남김
owner 병합(dev/main)·외부 메시지·기획 판단. 12:00·18:00 결재 묶음 때만 알림, 그 밖엔 항목에 조용히 쌓아 둠(approval-queue.json)
표는 hubs/approval_tiers.tsv 한 곳. 결재 묶음은 Orca 항목 하나로만 보냄(Slack 전송 없음).

사용:
  approval_tier.py grade --did D-x [--text 제목]   등급 출력
  approval_tier.py due                              결재 묶음 보낼 때면 종료 0, 아니면 1(자동화 precheck)
  approval_tier.py batch [--dry-run] [--json]       결재 묶음 항목 1개(제목·요약만). 상세 목록은 stdout(--json 은 JSON)
종료 코드: 0 정상, 1 보낼 것 없음·orca 실패, 2 인자 오류
"""
from __future__ import annotations  # 시스템 python3 3.9(자동화 precheck)에서 `X | None` 주석 허용

import argparse
import datetime
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
TABLE = "approval_tiers.tsv"
AUTO, OWNER = "auto", "owner"
AUTO_LOG = "approval-auto.jsonl"  # 자동 승인 한 줄씩. 다음 결재 묶음에 사후 보고로 실음
QUEUE = "approval-queue.json"  # 알림 미룬 owner 결정 {항목 id: {did, question, options, at}}
STATE = "approval-batch.json"  # 마지막 묶음 시각·보고한 자동 승인 줄 수
SLOTS = (12, 18)  # 결재 묶음 시각(시). 이 시각부터 WINDOW_MIN 분 안에만 알림
WINDOW_MIN = 30


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def table_path() -> str:
    for d in (os.environ.get("LRM_APPROVAL_TIERS_DIR"), hub_dir(), os.path.join(HERE, "..")):
        if d and os.path.isfile(os.path.join(d, TABLE)):
            return os.path.join(d, TABLE)
    return ""


def load(path: str = "") -> list:
    """[(번호 정규식|None, 본문 정규식|None, 등급)]. 틀린 줄은 건너뜀"""
    rows, path = [], path or table_path()
    if not path:
        return rows
    with open(path, encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("#") or not ln.strip():
                continue
            c = ln.rstrip("\n").split("\t")
            if len(c) < 3 or c[2] not in (AUTO, OWNER):
                continue
            try:
                rx = [None if v == "-" else re.compile(v, re.I) for v in c[:2]]
            except re.error:
                continue
            rows.append((rx[0], rx[1], c[2]))
    return rows


def grade(did: str = "", text: str = "", rows=None) -> str:
    """처음 맞는 줄의 등급. 없으면 owner(안전한 쪽)"""
    for drx, trx, g in load() if rows is None else rows:
        if drx is None and trx is None:
            continue
        if (drx is None or drx.search(did or "")) and (trx is None or trx.search(text or "")):
            return g
    return OWNER


def log_auto(did: str, title: str, how: str = "") -> None:
    """자동 승인 사후 보고 한 줄. 실패는 조용히 넘김(진행에 영향 없음)"""
    try:
        os.makedirs(hub_dir(), exist_ok=True)
        with open(os.path.join(hub_dir(), AUTO_LOG), "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": int(time.time()), "did": did, "title": " ".join(str(title).split())[:120],
                                "how": how}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def slot(now: datetime.datetime | None = None) -> str:
    """지금이 결재 묶음 창이면 'YYYY-MM-DD HH', 아니면 ''"""
    if now is None and os.environ.get("LRM_APPROVAL_NOW"):  # 시험용 시각(HH:MM)
        hh, mm = os.environ["LRM_APPROVAL_NOW"].split(":")
        now = datetime.datetime.now().replace(hour=int(hh), minute=int(mm))
    now = now or datetime.datetime.now()
    for h in SLOTS:
        start = now.replace(hour=h, minute=0, second=0, microsecond=0)
        if start <= now < start + datetime.timedelta(minutes=WINDOW_MIN):
            return start.strftime("%Y-%m-%d %H")
    return ""


def _read(name: str, default):
    try:
        with open(os.path.join(hub_dir(), name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(name: str, data) -> None:
    p = os.path.join(hub_dir(), name)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def defer(iid: str, did: str, question: str, options: list) -> None:
    """owner 결정을 다음 결재 묶음까지 미룸"""
    q = _read(QUEUE, {})
    q[iid] = {"did": did, "question": question, "options": options, "at": int(time.time())}
    _write(QUEUE, q)


def _autos(since: int) -> list:
    try:
        with open(os.path.join(hub_dir(), AUTO_LOG), encoding="utf-8") as f:
            lines = [ln for ln in f if ln.strip()]
    except OSError:
        return []
    out = []
    for ln in lines[since:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def body(now: datetime.datetime | None = None) -> tuple:
    """(제목, 본문, 보고한 자동 승인 끝 줄 수). 보낼 것이 없으면 제목 ''"""
    st = _read(STATE, {})
    q = _read(QUEUE, {})
    seen = int(st.get("auto_done", 0))
    autos = _autos(seen)
    if not q and not autos:
        return "", "", seen
    when = slot(now) or (now or datetime.datetime.now()).strftime("%Y-%m-%d %H")
    lines = [f"사장님 승인 대기 {len(q)}건 · 자동 승인 사후 보고 {len(autos)}건",
             "답하는 법: 아래 항목 번호의 Orca 항목에 1(승인) 또는 2(거절)를 댓글로"]
    for n, (iid, d) in enumerate(sorted(q.items(), key=lambda kv: kv[1].get("at", 0)), 1):
        opts = " / ".join(str(o) for o in d.get("options") or [])
        lines.append(f"{n}. [{d.get('did', '')}] {d.get('question', '')} — 선택지: {opts} (항목 {iid})")
    if autos:
        lines.append("자동 승인(되돌리려면 그 허브 창에 지시):")
        lines += [f"- {time.strftime('%m-%d %H:%M', time.localtime(a.get('at', 0)))} {a.get('did', '')} {a.get('title', '')}"
                  for a in autos[-30:]]
    return f"결재 묶음 {when}시", "\n".join(lines), seen + len(autos)


def _emit(title: str, text: str, iid: str, as_json: bool) -> None:
    """상세 목록은 stdout 으로만. 자동화 실행이 문서로 만듦(12-10 오너: 질문 텍스트 대신 문서)"""
    if as_json:
        print(json.dumps({"title": title, "item": iid, "summary": text.split("\n", 1)[0], "body": text},
                         ensure_ascii=False))
        return
    print(title)
    print(text)
    if iid:
        print(f"{title} 항목 {iid}")


def batch(dry: bool = False, now: datetime.datetime | None = None, as_json: bool = False) -> int:
    title, text, upto = body(now)
    if not title:
        print("보낼 결재 없음")
        return 1
    if dry:
        _emit(title, text, "", as_json)
        return 0
    sys.path.insert(0, HERE)
    import orca_item

    try:
        iid = orca_item.add(title)
        orca_item.ask(iid, f"{title}: {text.split(chr(10), 1)[0]}", [("확인함", "각 항목에 답을 남김")], 1)
    except orca_item.ItemError as err:
        sys.stderr.write(f"오류: 결재 묶음 항목 실패 — {err}. Orca 앱 실행 확인 뒤 다음 회차가 다시 시도\n")
        return 1
    _write(QUEUE, {})  # 묶음에 실은 건 각 항목에 남아 있음. 다음 묶음엔 새로 미룬 것만
    _write(STATE, {"auto_done": upto, "last": title})
    _emit(title, text, iid, as_json)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="approval_tier.py", description="승인 등급·결재 묶음")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grade")
    g.add_argument("--did", default="")
    g.add_argument("--text", default="")
    sub.add_parser("due", help="결재 묶음 창이고 보낼 것이 있으면 0")
    b = sub.add_parser("batch")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--json", action="store_true", help="제목·항목·요약·상세 목록을 JSON 한 줄로")
    a = p.parse_args(argv)
    if a.cmd == "grade":
        print(grade(a.did, a.text))
        return 0
    if a.cmd == "due":
        return 0 if slot() and _read(STATE, {}).get("last", "") != f"결재 묶음 {slot()}시" and body()[0] else 1
    return batch(a.dry_run, as_json=a.json)


if __name__ == "__main__":
    sys.exit(main())
