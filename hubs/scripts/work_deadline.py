#!/usr/bin/env python3
"""작업 시한(12-16 항목 780). 생성 명령(feature_open·worker_start)이 시한을 orca-deadlines.json 에 남기고, 현황 수집이 넘긴 것을 빨강·알림 1회로 올림.

기본값은 오너 확정(12-16): 작은 수정 15분 · 구현 1시간 · 코디네이터 단계 1시간.
같은 파일의 결정 기한(orca_item, 키 = 항목 id)과 섞이지 않게 키는 'work:<이름>'. orca_item.due 는 이 줄을 건너뜀.
야간 자율 작업을 막지 않음: 표시·알림만 하고 닫거나 멈추지 않음.

사용:
  work_deadline.py set --name <허브·작업 이름> --kind fix|build|coord [--min N] [--label 글]   시한 기록(다시 부르면 새로 시작)
  work_deadline.py clear --name <이름>                                                     시한 지움
  work_deadline.py list [--json]                                                           기록 전부(넘긴 것 표시)
환경: LRM_HUB_DIR 작업 폴더
종료 코드: 0 성공, 1 파일 읽기·쓰기 실패, 2 인자 오류
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import sys
import time

FILE = "orca-deadlines.json"
PREFIX = "work:"
DEFAULT_MIN = {"fix": 15, "build": 60, "coord": 60}
KIND_LABEL = {"fix": "작은 수정", "build": "구현", "coord": "코디네이터 단계"}


def _path() -> str:
    return os.path.join(os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs"), FILE)


@contextlib.contextmanager
def table():
    """orca_item._locked 와 같은 잠금 파일(.lock)을 써서 결정 기한 쓰기와 겹치지 않음"""
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)


def is_work(key: str) -> bool:
    return key.startswith(PREFIX)


def set_deadline(name: str, kind: str, minutes: "int | None" = None, label: str = "", now: "float | None" = None) -> dict:
    now = time.time() if now is None else now
    mins = int(minutes or DEFAULT_MIN[kind])
    row = {"name": name, "kind": kind, "min": mins, "start": now, "due": now + mins * 60, "label": label or KIND_LABEL[kind]}
    with table() as t:
        t[PREFIX + name] = row
    return row


def clear(name: str) -> bool:
    with table() as t:
        return t.pop(PREFIX + name, None) is not None


def rows() -> list:
    with table() as t:
        return [dict(v) for k, v in t.items() if is_work(k)]


def overdue(now: "float | None" = None) -> list:
    now = time.time() if now is None else now
    return [r for r in rows() if r.get("due", now + 1) <= now]


def mark_alerted(name: str, now: float) -> bool:
    """처음 알릴 때만 True. 같은 시한은 한 번만 알림"""
    with table() as t:
        row = t.get(PREFIX + name)
        if not row or row.get("alerted"):
            return False
        row["alerted"] = now
        return True


def over_text(r: dict, now: float) -> str:
    return f"{r['label']} 시한 {r['min']}분 넘김(+{int((now - r['due']) // 60)}분)"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="work_deadline.py", description="작업 시한 기록(표시·알림만, 닫지 않음)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("--name", required=True)
    s.add_argument("--kind", required=True, choices=list(DEFAULT_MIN))
    s.add_argument("--min", type=int, default=0, help="분. 생략하면 종류 기본값(15·60·60)")
    s.add_argument("--label", default="")
    c = sub.add_parser("clear")
    c.add_argument("--name", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "set" and a.min < 0:
        print("오류: --min 은 0 이상(0 = 기본값)", file=sys.stderr)
        return 2
    try:
        if a.cmd == "set":
            r = set_deadline(a.name, a.kind, a.min or None, a.label)
            print(f"시한 기록: {a.name} {r['label']} {r['min']}분")
        elif a.cmd == "clear":
            print(f"시한 지움: {a.name}" if clear(a.name) else f"시한 없음: {a.name}")
        else:
            now, all_rows = time.time(), rows()
            if a.json:
                print(json.dumps(all_rows, ensure_ascii=False))
            for r in [] if a.json else all_rows:
                print(f"{r['name']:40} {r['label']:10} {r['min']:>4}분  {'넘김' if r['due'] <= now else '남음'}")
    except OSError as err:
        print(f"오류: {err} — {_path()} 쓰기 권한 확인", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
