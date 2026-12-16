#!/usr/bin/env python3
"""작업 시한(12-16 항목 780). 생성 명령(feature_open·worker_start)이 시한을 orca-deadlines.json 에 남기고, 현황 수집이 넘긴 것을 빨강·알림 1회로 올림.

기본값은 오너 확정(12-16): 작은 수정 15분 · 구현 1시간 · 코디네이터 단계 1시간.
같은 파일의 결정 기한(orca_item, 키 = 항목 id)과 섞이지 않게 키는 'work:<이름>'. orca_item.due 는 이 줄을 건너뜀.
야간 자율 작업을 막지 않음: 표시·알림만 하고 닫거나 멈추지 않음.

사용:
  work_deadline.py set --name <허브·작업 이름> --kind fix|build|coord [--min N] [--label 글] [--show 이름] [--keep] [--base] [--hub 허브]   시한 기록(다시 부르면 새로 시작)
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
WORKER = "worker:"  # 작업자 시한 이름 머리. 뒤는 dispatch id
WORKER_FRESH_S = 90  # 작업자 목록은 실시간 조회. 기록과 조회 사이 틈만
FRESH_S = 15 * 60  # 작업판 캐시 최대 나이(10분)보다 넉넉히
SHOW_MAX = 50  # 표시 이름 글자 수
STALE_H = 6  # 작업자 시한 정리: 완료 신호가 없어 마감 뒤 이 시간이 지나면 지움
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


def set_deadline(name: str, kind: str, minutes: "int | None" = None, label: str = "", now: "float | None" = None, show: str = "", keep: bool = False,
                 hub: str = "", base: bool = False) -> dict:
    """keep 이면 이미 있는 줄을 그대로 둠(재실행이 진행 중 시한·알림 기록을 초기화하지 않게)"""
    now = time.time() if now is None else now
    mins = int(minutes or DEFAULT_MIN[kind])
    row = {"name": name, "kind": kind, "min": mins, "start": now, "due": now + mins * 60, "label": label or KIND_LABEL[kind]}
    if hub:
        row["hub"] = hub
    if show:
        row["show"] = show.encode("utf-8", "ignore").decode("utf-8")[:SHOW_MAX]
    with table() as t:
        old = t.get(PREFIX + name) or {}
        if keep and old:
            return dict(old)
        row["base"] = mins if base or not old else old.get("base") or old.get("min") or mins  # 단계 기본 분. 늘리기는 이번 단계만, base 면 이후 단계도
        for k in ("hub", "show", "stage"):  # 늘리기(--min 만 다시 set)가 소속·표시 이름을 지우지 않게
            if old.get(k) and k not in row:
                row[k] = old[k]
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


def mark_alerted(name: str, now: float, due: "float | None" = None) -> bool:
    """처음 알릴 때만 True. 같은 시한은 한 번만 알림. due 를 주면 그 시한일 때만(전송 중 늘린 새 시한은 그대로 둠)"""
    with table() as t:
        row = t.get(PREFIX + name)
        if not row or row.get("alerted") or (due is not None and row.get("due") != due):
            return False
        row["alerted"] = now
        return True


def over_text(r: dict) -> str:
    """회차마다 같은 글(현황 문서 해시가 매번 바뀌지 않게 경과 분 대신 마감 시각)"""
    return f"{r['label']} 시한 {r['min']}분 넘김(마감 {time.strftime('%H:%M', time.localtime(r['due']))})"


def restage(stages: dict, now: float) -> list:
    """코디네이터 시한을 단계마다 새로 시작. stages = {허브: 지금 단계}. 처음 보는 줄은 단계만 적음"""
    moved = []
    with table() as t:
        for r in t.values():
            hub = r.get("name", "")
            if r.get("kind") != "coord" or hub not in stages:
                continue
            if r.get("stage") and r["stage"] != stages[hub]:
                base = r.get("base") or r["min"]
                r.update(start=now, min=base, due=now + base * 60)
                r.pop("alerted", None)
                moved.append(hub)
            r["stage"] = stages[hub]
    return moved


def hold(waiting: set, now: float) -> list:
    """오너 답 대기 중인 기능 시한은 표시만 하고, 대기가 풀린 회차에 새로 시작(기다린 시간은 시한에서 뺌)"""
    resumed = []
    with table() as t:
        for r in t.values():
            if r.get("kind") != "coord":
                continue
            if r.get("name") in waiting:
                r["wait"] = True
            elif r.pop("wait", False):
                r.update(start=now, due=now + r["min"] * 60)
                r.pop("alerted", None)
                resumed.append(r["name"])
    return resumed


def prune(now: float, open_hubs=None, live_workers=None) -> list:
    """닫힌 feat- 허브 시한, 끝난 작업자(live_workers 에 dispatch 가 없음) 시한을 지움.
    작업자 목록을 못 읽은 회차(None)는 마감 + STALE_H 시간 지난 작업자만 지움"""
    gone = []
    with table() as t:
        for k, r in list(t.items()):
            if not is_work(k):
                continue
            name = r.get("name", "")
            closed = open_hubs is not None and name.startswith("feat-") and name not in open_hubs
            worker = name.startswith(WORKER)
            ended = worker and live_workers is not None and name[len(WORKER):] not in live_workers
            stale = (not name.startswith("feat-") and not (worker and live_workers is not None)
                     and r.get("due", now) + STALE_H * 3600 <= now)
            fresh = r.get("start", 0) > now - (WORKER_FRESH_S if worker else FRESH_S)  # 목록 조회(캐시 포함) 뒤 새로 생긴 줄은 그 목록에 없을 수 있음
            closed = (closed or ended) and not fresh
            if closed or stale:
                gone.append(t.pop(k)["name"])
    return gone


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="work_deadline.py", description="작업 시한 기록(표시·알림만, 닫지 않음)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("--name", required=True)
    s.add_argument("--kind", required=True, choices=list(DEFAULT_MIN))
    s.add_argument("--min", type=int, default=0, help="분. 생략하면 종류 기본값(15·60·60)")
    s.add_argument("--label", default="")
    s.add_argument("--show", default="", help="현황 문서에 보일 이름(없으면 --name)")
    s.add_argument("--keep", action="store_true", help="이미 있으면 그대로 둠")
    s.add_argument("--base", action="store_true", help="이후 단계 기본 분도 바꿈(없으면 이번 단계만 늘림)")
    s.add_argument("--hub", default="", help="알림을 보낼 허브(작업자를 띄운 feat- 허브)")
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
            r = set_deadline(a.name, a.kind, a.min or None, a.label, show=a.show, keep=a.keep, hub=a.hub, base=a.base)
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
