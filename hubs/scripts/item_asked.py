#!/usr/bin/env python3
"""봇 항목에서 이미 답한 질문 판정. 질문·답의 원천은 항목 이벤트 하나(별도 답 기록 파일 없음).

같은 질문(첫 줄을 공백 정리해 비교)에 오너가 선택지·댓글로 답한 이벤트가 있으면 그 답을 돌려줌.
쓰는 곳: orca_item.ask(drain 이 거는 질문), 훅 item-ask-guard(봇 대화방이 직접 거는 질문), expire(답한 결정의 대기 경고 생략).

사용:
  item_asked.py check <항목 번호> "<질문>"   답이 있으면 답 원문 출력·종료 0, 없으면 종료 1
환경: ORCA_BIN orca 실행 파일
종료 코드: 0 이미 답함, 1 답 없음, 2 인자 오류, 3 orca 조회 실패
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

PAGES = 40  # 한 항목 이벤트 쪽수 상한(쪽당 50개)


def norm(text: str) -> str:
    first = str(text or "").strip().split("\n", 1)[0]
    first = re.sub(r"\s*\(기한 [^)]*\)\s*$", "", first)  # drain 이 붙이는 기한 꼬리
    return re.sub(r"\s+", " ", first).strip().rstrip("?？ ").strip()


def questions_of(ev: dict) -> list:
    """질문을 건 이벤트의 질문 문장들"""
    data = ev.get("data") or {}
    ask = data.get("ask") or {}
    qs = [q.get("prompt", "") for q in ask.get("questions") or [] if isinstance(q, dict)]
    if data.get("question"):
        qs.append(data["question"])
    return [q for q in qs if q]


def answer_of(events: list, question: str) -> str:
    """같은 질문에 대한 오너 답 원문(가장 최근). 없으면 빈 문자열"""
    want = norm(question)
    if not want:
        return ""
    asked = {e.get("id") for e in events if any(norm(q) == want for q in questions_of(e))}
    found = ""
    for e in events:
        data = e.get("data") or {}
        if (e.get("actor") or {}).get("kind") == "owner" and e.get("kind") == "commented" and data.get("answers") in asked:
            found = str(data.get("text") or "")
    return found


def events_of(item: str, show=None) -> list:
    """항목 이벤트 전부(쪽 넘김). show(args) → dict 은 시험용 교체"""
    def default(args):
        out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), "bot", "item", "show", *args, "--json"],
                             capture_output=True, text=True, timeout=30)
        data = json.loads(out.stdout or "{}")
        return data.get("result", data)

    show = show or default
    events, after = [], None
    for _ in range(PAGES):
        res = show([str(item)] + (["--after", after] if after else []))
        events += res.get("events") or []
        after = res.get("nextCursor")
        if not after:
            break
    return events


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3 or argv[0] != "check":
        print("사용: item_asked.py check <항목 번호> \"<질문>\"", file=sys.stderr)
        return 2
    try:
        ans = answer_of(events_of(argv[1]), argv[2])
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print(f"orca bot item show 실패({type(err).__name__}) — Orca 앱 실행 확인", file=sys.stderr)
        return 3
    if ans:
        print(ans)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
