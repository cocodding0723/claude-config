#!/usr/bin/env python3
"""승인 등급(auto·owner) 판정·자동 승인 기록(사장님 12-06).

auto  추천안이 정해진 일상 승인(빨리감기·dev 받기·초안 미리보기·ready·CI 재실행). 사람 없이 진행하고 approval-auto.jsonl 에 남김
owner 병합(dev/main)·외부 메시지·기획 판단. 바로 항목 질문으로 알림(결재 묶음은 12-10 오너 결정으로 걷음)
표는 hubs/approval_tiers.tsv 한 곳.

사용:
  approval_tier.py grade --did D-x [--text 제목]   등급 출력
종료 코드: 0 정상, 2 인자 오류
"""
from __future__ import annotations  # 시스템 python3 3.9 에서 `X | None` 주석 허용

import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
TABLE = "approval_tiers.tsv"
AUTO, OWNER = "auto", "owner"
AUTO_LOG = "approval-auto.jsonl"  # 자동 승인 한 줄씩(사후 확인용 기록)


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


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="approval_tier.py", description="승인 등급")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grade")
    g.add_argument("--did", default="")
    g.add_argument("--text", default="")
    a = p.parse_args(argv)
    print(grade(a.did, a.text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
