#!/usr/bin/env python3
"""범위 밖 병합 거부 중 반복 건수 세기: 같은 카드·같은 이유가 앞 거부 window 초 안에 다시 난 건.
수정 전후 비교용. 읽기 전용.

사용: reject_repeats.py [--since YYYY-MM-DD] [--window 600] [--json] [기록 파일]
      기록 파일 생략 시 $BOARD_DIR/incidents.jsonl (BOARD_DIR 기본 ~/orca/board)
종료 코드: 0 성공 · 2 기록 파일 없음
"""
import argparse
import collections
import datetime as dt
import json
import os
import sys


def count(lines, since="", window=600):
    last, total, rep, days = {}, 0, 0, collections.Counter()
    for line in lines:
        try:
            r = json.loads(line)
            at = dt.datetime.fromisoformat(r["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if r.get("kind") != "merge_reject" or r.get("source") != "board-merge-check" or r["at"][:10] < since:
            continue
        total += 1
        key = (r.get("card"), r.get("cause"))
        if key in last and (at - last[key]).total_seconds() <= window:
            rep += 1
            days[r["at"][:10]] += 1
        last[key] = at
    return {"rejects": total, "repeats": rep, "by_day": dict(sorted(days.items()))}


def main():
    ap = argparse.ArgumentParser(description="범위 밖 병합 거부의 10분 안 반복 건수")
    ap.add_argument("path", nargs="?", default=os.path.join(os.environ.get("BOARD_DIR", os.path.expanduser("~/orca/board")), "incidents.jsonl"))
    ap.add_argument("--since", default="", help="이 날짜(UTC, YYYY-MM-DD) 이후만")
    ap.add_argument("--window", type=int, default=600, help="반복으로 볼 간격(초)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if not os.path.exists(a.path):
        print(f"실패: 기록 파일 없음 {a.path}. 조치: 경로 인자 또는 BOARD_DIR 확인", file=sys.stderr)
        sys.exit(2)
    with open(a.path, encoding="utf-8") as f:
        res = count(f, a.since, a.window)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"범위 밖 거부 {res['rejects']}건 · {a.window}초 안 반복 {res['repeats']}건")
        for d, n in res["by_day"].items():
            print(f"  {d} {n}")


if __name__ == "__main__":
    main()
