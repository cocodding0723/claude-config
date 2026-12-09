#!/usr/bin/env python3
"""Claude 터미널 화면 판별(입력 칸·대화상자)과 전송 뒤 제출 확인. 허브 전송(hub_term.py)·옆 패널(panel_collect.py)·카드 후속 동작(card_actions.py)이 같은 규칙을 씀.

설정 환경 변수 이름(LRM_PUSH_*)은 옛 Slack 전달기에서 이어 씀.
"""
import os
import re
import time


def env_num(name, default, lo, hi):
    """숫자 환경 변수. 숫자가 아니면 default, 범위 밖이면 경계값. 잘못된 설정 하나가 전달 전체를 막지 않게 함"""
    try:
        v = float(os.environ.get(name, default))
    except ValueError:
        return default
    return max(lo, min(v, hi))


OFF = frozenset({"off", "0", "false", "no"})
CONFIRM = 0 if os.environ.get("LRM_PUSH_CONFIRM", "").strip().lower() in OFF else env_num("LRM_PUSH_CONFIRM", 20, 1, 120)
CONFIRM_GAP = env_num("LRM_PUSH_TEST_CONFIRM_GAP", 1, 0.05, 1)  # 연속 두 판정 사이 최소 간격(초). 렌더 지연 방어라 운영에선 1 고정, 시험만 낮춤
CONFIRM_TICK = env_num("LRM_PUSH_CONFIRM_TICK", 2, CONFIRM_GAP, 30)  # 화면 재확인 간격
CONFIRM_STREAK = 2  # 제출 판정이 연속 이 횟수일 때만 확정. 붙여 넣기가 그려지기 전 순간의 빈 입력 칸을 제출로 오판하지 않게 함
IDLE_CHECK = "relaxed" if os.environ.get("LRM_PUSH_IDLE_CHECK", "").strip().lower() == "relaxed" else "strict"  # 그 밖의 값은 strict

ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
DIALOG_RE = re.compile("|".join([
    r"do you (?:want|trust)|would you like to|ready to (?:code|proceed)", r"\((?:y/n|yes/no)\)|\[(?:y/n|yes/no)\]", r"^\s*[❯›>]\s*\d+[.)]\s",
    r"enter to (?:confirm|select)|press enter to|↑/↓|↑↓|esc to (?:cancel|exit)", r"don't ask again|allow (?:once|always)|yes, allow",
    r"permission (?:request|required)", r"trust (?:the files|this folder)", r"tab to (?:amend|add)",
]), re.IGNORECASE | re.MULTILINE)
PROMPT_RE = re.compile(r"^\s*[│┃|]?\s*([>❯›!])(?:\s+(.*?))?\s*[│┃|]?\s*$")  # 입력 줄. 1: 프롬프트 기호(! 는 셸 모드), 2: 입력된 글
BORDER_RE = re.compile(r"^[\s─━│┃┌┐└┘├┤┬┴┼╭╮╰╯═║╔╗╚╝\-_=+|]+$")
PLACEHOLDER_RE = re.compile(r"^Try\b")               # 빈 입력 칸에 흐리게 보이는 추천 문구
PASTED_RE = re.compile(r"\[Pasted text #\d+")       # 입력 칸에 접혀 보이는 붙여 넣은 여러 줄 글
SCREEN_TAIL, PROMPT_ZONE, FOOTER_MAX, FOOTER_CHARS = 8, 5, 3, 120  # 대화상자 검사 줄 수, 입력 칸을 찾는 끝 줄 수, 입력 칸 아래 허용 줄 수·줄 길이


def screen_state(preview):
    """화면 끝(preview 는 Orca 가 주는 끝 300자 안팎)으로 본 입력 상태: 'empty' | 'dialog' | 'draft' | 'idle' | 'unknown'.
    붙여 넣기 뒤의 Enter 는 메뉴의 강조된 선택지(보통 승인)를 확정하고, 입력 칸에 쓰다 만 글이 있으면 그 뒤에 붙어 제출되므로
    (/명령·셸 모드 !) 'idle'(빈 입력 줄이 끝에 보임)일 때만 안전함.
    입력 칸 = 끝 PROMPT_ZONE 줄 안의 마지막 프롬프트 줄로, 그 아래에는 테두리·짧은 상태줄만 FOOTER_MAX 줄까지 허용(위쪽의 지난 대화 인용 줄과 구분)"""
    lines = [ln for ln in ANSI_RE.sub("", str(preview or "")).replace("\r", "\n").split("\n") if ln.strip()]
    if not lines:
        return "empty"
    if DIALOG_RE.search("\n".join(lines[-SCREEN_TAIL:])):
        return "dialog"
    for i in range(len(lines) - 1, max(-1, len(lines) - 1 - PROMPT_ZONE), -1):
        m = PROMPT_RE.match(lines[i])
        if not m:
            continue
        below = lines[i + 1:]
        if len(below) > FOOTER_MAX or not all(BORDER_RE.match(b) or len(b.strip()) <= FOOTER_CHARS for b in below):
            return "unknown"
        typed = (m.group(2) or "").strip()
        return "draft" if m.group(1) == "!" or (typed and not PLACEHOLDER_RE.match(typed)) else "idle"
    return "unknown"


SCREEN_HOLD = {"empty": "empty_preview", "dialog": "dialog", "draft": "draft", "unknown": "no_idle_marker"}


def screen_hold(preview):
    """전달을 보류할 사유 코드|None. strict(기본)는 'idle' 만 통과. relaxed 는 대화상자·쓰던 글·빈 화면만 보류하고 판별 불가는 통과"""
    st = screen_state(preview)
    if st == "idle" or (st == "unknown" and IDLE_CHECK == "relaxed"):
        return None
    return SCREEN_HOLD[st]


def box_state(preview):
    """접수 뒤 화면 끝으로 본 입력 칸: ('submitted'|'draft'|'unknown', 표식 종류).
    접수 전 입력 칸이 비어 있었으므로(strict 판별 통과) 칸에 보이는 글은 우리 글로 봄. 양성 근거(빈 입력 칸)만 제출로 보고 칸을 못 찾으면 판별 불가"""
    st = screen_state(preview)
    lines = [ln for ln in ANSI_RE.sub("", str(preview or "")).replace("\r", "\n").split("\n") if ln.strip()]
    if st == "draft":
        return "draft", "pasted" if any(PASTED_RE.search(ln) for ln in lines[-PROMPT_ZONE:]) else "typed"
    if st == "idle":
        return "submitted", "idle"
    if st in ("empty", "dialog"):
        return "unknown", st
    # 입력 칸을 못 찾으면 판별 불가. 작업 중 표식(esc to interrupt)은 제출 증거가 아니므로 보지 않음(작업 중에도 입력 칸은 보임)
    return "unknown", "no_box"


def confirm_screen(handle, check):
    """turn_started 없는 접수 영수증의 보강 확인: (판정, 사유 코드, 로그 정보). 판정 'sent' | 'unsubmitted' | 'unknown'.
    check(handle) -> (판정, 표식)은 화면 1회 관찰 함수. 판정 'submitted' | 'draft' | 'unknown' | 'changed'(보낸 터미널이 아님).
    CONFIRM 초 동안 CONFIRM_TICK 마다 화면을 다시 읽어 제출 판정이 연속 CONFIRM_STREAK 회면 전달 완료.
    재전송하지 않음(입력 칸에 글이 남아 있으면 중복됨). 확정 전에는 최소 CONFIRM_STREAK 회 읽음"""
    end = time.time() + CONFIRM
    reads = streak = 0
    first_ok = 0.0
    last = ("unknown", "none")
    while True:
        res, kind = check(handle)
        reads += 1
        if res == "changed":
            return "unknown", "target_changed", {"confirm": "changed", "screen": kind, "reads": reads}
        if res == "submitted":
            streak += 1
            if streak == 1:
                first_ok = time.time()
            if streak >= CONFIRM_STREAK and time.time() - first_ok >= CONFIRM_GAP:
                return "sent", None, {"confirm": "screen", "screen": kind, "reads": reads}
        else:
            streak, last = 0, (res, kind)
        if reads >= CONFIRM_STREAK and time.time() + CONFIRM_TICK > end:
            break
        time.sleep(CONFIRM_TICK)
    return "unsubmitted", "unsubmitted", {"confirm": "still_draft" if last[0] == "draft" else "unknown", "screen": last[1], "reads": reads}
