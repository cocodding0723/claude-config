#!/usr/bin/env python3
"""허브 코디네이터 터미널 찾기와 한 줄 전송(제출 확인 포함). 허브 분할(hub_split.py)이 씀."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 복사·링크 설치에서도 같은 폴더의 공용 모듈을 찾음
import main_terminal as mt  # noqa: E402
import term_screen as sp  # noqa: E402

SEND_TIMEOUT, SUBMIT_WAIT_S = 30, 20
WORKER_MARK = "worker"  # 제목·pane 제목에 이 말이 들어간 터미널은 코디네이터가 아니라 워커(대소문자 무시)


def is_worker(t: dict) -> bool:
    return any(WORKER_MARK in str(t.get(k) or "").lower() for k in ("title", "paneTitle"))


def find_hub_terminal(run, path: str):
    """(핸들|None, 실패 사유|None). 작업 폴더가 허브 전체 경로와 같고 연결된 쓰기 가능 claude 터미널 중 워커 표시(제목·pane 제목)가 없는 것이 정확히 1개일 때만.
    orphaned(탭 없는 살아 있는 세션)도 후보이며 탭 있는 후보가 있으면 그쪽 우선. 같은 워크트리에 붙은 리뷰·작업 워커는 후보가 아님. 워커만 있으면 코디네이터를 확인할 수 없으므로 하달하지 않음"""
    rows = mt.list_rows(run)
    if rows is None:
        return None, "터미널 목록 조회 실패"
    live = [t for t in rows
            if str(t.get("worktreePath") or "").rstrip("/") == path.rstrip("/") and t.get("agentIdentity") == "claude"
            and t.get("connected") is True and t.get("writable") is True]
    coord = [t for t in live if not is_worker(t)]
    # orphaned = 탭은 닫혔지만 세션은 살아 있음(재시작 뒤 복원). 후보로 두되 탭 있는 쪽 우선
    hit = [t["handle"] for t in coord if not t.get("orphaned")] or [t["handle"] for t in coord]
    name = os.path.basename(path.rstrip("/"))
    if not hit:
        return None, f"{name} 코디네이터 터미널 없음" + ("(워커 터미널만 있어 코디네이터 확인 불가)" if live else "")
    return (hit[0], None) if len(hit) == 1 else (None, f"{name} 코디네이터 후보 {len(hit)}개")


def send_line(run, handle: str, text: str) -> str:
    """영수증까지 확인한 결과. 'sent'(입력 접수 + turn_started) | 'rejected'(입력 전 거절: 핸들 무효·accepted=false) |
    'unconfirmed'(입력은 접수됐으나 턴 시작 미확인 — 시간 초과 관찰 등) | 'unknown'(시간 초과·일반 오류·영수증 이상, 입력됐을 수 있음)"""
    rc, d = run(["terminal", "send", "--terminal", handle, "--text", text, "--enter", "--wait-submit", str(SUBMIT_WAIT_S), "--json"], SEND_TIMEOUT)
    if rc != 0:
        return "rejected" if mt.error_code(d) in mt.HANDLE_GONE_CODES else "unknown"
    send = ((d or {}).get("result") or {}).get("send") if isinstance(d, dict) else None
    if not isinstance(send, dict) or not isinstance(send.get("accepted"), bool):
        return "unknown"
    if not send["accepted"]:
        return "rejected"
    prompt = send.get("prompt") if isinstance(send.get("prompt"), dict) else {}
    stages = prompt.get("stages") if isinstance(prompt.get("stages"), list) else []
    if "turn_started" in stages:
        return "sent"
    return "unconfirmed" if "input_accepted" in stages else "unknown"  # 입력 접수 근거가 있을 때만 화면 보강 확인 대상


def screen_probe(run, ok_target):
    """화면 1회 관찰 함수(sp.confirm_screen 의 check). ok_target(터미널 dict) -> None | 'not_writable' | 그 밖의 사유(= 보낸 터미널이 아님).
    판정 'submitted' | 'draft' | 'unknown' | 'changed'. 읽기만 함"""
    def check(handle):
        rc, d = run(["terminal", "show", "--terminal", handle, "--json"], 20)
        if rc is None or rc == 127:
            return "unknown", "show_fail"
        t = ((d or {}).get("result") or {}).get("terminal") if isinstance(d, dict) else None
        if rc != 0 or not isinstance(t, dict):
            return ("changed", "handle_gone") if mt.error_code(d) in mt.HANDLE_GONE_CODES else ("unknown", "show_fail")
        if t.get("handle") not in (None, handle):
            return "changed", "handle_gone"
        why = ok_target(t)
        if why == "not_writable":
            return "unknown", why
        if why:
            return "changed", why
        pv = t.get("preview")
        return sp.box_state(pv) if isinstance(pv, str) else ("unknown", "no_preview")
    return check


def hub_target(t: dict):
    """허브 터미널 화면 관찰 대상 검증. 경로는 목록 조회로 이미 확인했으므로 같은 핸들이 여전히 살아 있는 claude 인지만 봄"""
    if t.get("connected") is not True:
        return "handle_dead"
    if t.get("writable") is not True:
        return "not_writable"
    return None if t.get("agentIdentity") == "claude" else "not_claude"


def send_confirmed(run, handle: str, text: str, ok_target) -> str:
    """send_line 결과가 'unconfirmed'(입력 접수·turn_started 없음)이면 term_screen 의 화면 재확인으로 제출을 확인:
    제출 확인 → 'sent', 아니면(입력 칸에 글 남음·화면 판별 불가·읽기 실패) 'unconfirmed'. LRM_PUSH_CONFIRM=off 면 확인하지 않음. 재전송하지 않음"""
    res = send_line(run, handle, text)
    if res != "unconfirmed" or not sp.CONFIRM:
        return res
    verdict, _, _ = sp.confirm_screen(handle, check=screen_probe(run, ok_target))
    return "sent" if verdict == "sent" else "unconfirmed"
