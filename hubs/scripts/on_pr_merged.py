#!/usr/bin/env python3
"""PR 병합 이벤트 한 번 처리(모델 없이). 개발봇 자동화 두 개(병합 즉시 정리·카드 기록, 병합 뒤 기능 대기열 열기)를 대신함(12-16 토큰).

1) gh pr view 로 병합 확인 2) 브랜치가 맞는 작업판 카드에 '[gh-watch] PR #N 병합됨' 코멘트(이미 있으면 건너뜀, 상위만)
3) pr_merged_cleanup.sh 를 뒤에서 시작(같은 PR 은 그 스크립트가 1회만 함) 4) feature_queue.py --once(최대 30분)
보고할 것이 있을 때만 출력: 카드 기록 수·대기열 opened·실패 줄. 출력 없으면 자동화는 NO_REPLY.
사용: on_pr_merged.py <owner/repo>#<N> [--dry-run]   (--dry-run: 카드 쓰기·정리·대기열 없이 할 일만 출력)
환경: LRM_GH · LRM_BD · BOARD_DIR 작업판(기본 ~/orca/board) · LRM_PR_CLEANUP · LRM_FEATURE_QUEUE_PY · LRM_HUB_DIR
종료 코드: 0 성공(보고 없음 포함), 1 조회·기록·대기열 실패 있음(출력에 사유), 2 인자 오류
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import gh_watch_sinks as sinks  # noqa: E402

GH = os.environ.get("LRM_GH") or shutil.which("gh") or "gh"
HUB = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
QUEUE = os.environ.get("LRM_FEATURE_QUEUE_PY", os.path.join(HERE, "feature_queue.py"))
REPORT = re.compile(r"결과=(opened|open_failed|gh_error|bad_row|bad_state|state_failed)\b")
QUEUE_TIMEOUT_S = 1800


def target(arg: str) -> tuple:
    m = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", arg or "")
    if not m:
        raise ValueError(f"인자 형식 '{arg}' — <owner/repo>#<번호>")
    return m.group(1), m.group(2)


def pr_event(repo: str, num: str) -> dict:
    out = subprocess.run([GH, "pr", "view", num, "-R", repo, "--json", "number,title,headRefName,url,mergedBy,state"],
                         capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise RuntimeError(f"gh pr view 실패 — {out.stderr.strip()[:200]}")
    d = json.loads(out.stdout)
    return {"kind": "pr_merged", "pr": d["number"], "title": d.get("title"), "branch": d.get("headRefName"),
            "url": d.get("url"), "by": (d.get("mergedBy") or {}).get("login"), "state": d.get("state")}


def note_cards(ev: dict, board, dry: bool) -> tuple:
    """반환 (기록 수, 맞는 카드 수, 실패 사유)"""
    cards = board.cards()
    if cards is None:
        return 0, 0, "작업판 카드 조회 실패 — bd 확인"
    item = {"ev": ev, "tries": 1, "done": []}
    if dry:
        return 0, len(sinks.cards_for(cards, ev["branch"])), ""
    sent, hit, ok = sinks.note_event(board, cards, item)
    return sent, hit, "" if ok else "카드 코멘트 실패 — bd 확인"


def start_cleanup(repo: str, num: str) -> None:
    log = open(os.path.join(HUB, "pr-merged-cleanup.log"), "a")
    subprocess.Popen(["bash", sinks.CLEANUP, f"{repo}#{num}", "--apply", "--quiet"], stdin=subprocess.DEVNULL,
                     stdout=log, stderr=log, start_new_session=True)


def run_queue() -> tuple:
    """반환 (보고할 줄, 실패 여부)"""
    try:
        out = subprocess.run([sys.executable, QUEUE, "--once"], capture_output=True, text=True, timeout=QUEUE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return ["기능 대기열 30분 초과 — feature_queue 로그 확인"], True
    lines = [ln for ln in out.stdout.splitlines() if REPORT.search(ln)]
    if out.returncode in (1, 2) and not lines:
        lines = [f"기능 대기열 종료 {out.returncode} — {(out.stderr or out.stdout).strip()[-200:]}"]
    return lines, out.returncode in (1, 2)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    try:
        repo, num = target(args[0] if args else "")
    except ValueError as err:
        sys.stderr.write(f"오류: {err}\n")
        return 2
    bad = False
    try:
        ev = pr_event(repo, num)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as err:
        print(f"PR #{num} 조회 실패: {err}")
        return 1
    if ev["state"] != "MERGED":
        print(f"PR #{num} 병합 아님({ev['state']}) — 건너뜀")
        return 0
    board = sinks.Board(os.environ.get("BOARD_DIR", os.path.expanduser("~/orca/board")))
    sent, hit, why = note_cards(ev, board, dry) if ev.get("branch") else (0, 0, "")
    if why:
        print(f"PR #{num} {why}")
        bad = True
    elif sent or dry:
        print(f"PR #{num} 카드 기록 {sent}건(맞는 카드 {hit})")
    if dry:
        print(f"PR #{num} 정리·기능 대기열 실행 예정(dry-run)")
        return 0
    try:
        start_cleanup(repo, num)
    except OSError as err:
        print(f"PR #{num} 정리 시작 실패: {err}")
        bad = True
    lines, failed = run_queue()
    for ln in lines:
        print(ln)
    return 1 if bad or failed else 0


if __name__ == "__main__":
    sys.exit(main())
