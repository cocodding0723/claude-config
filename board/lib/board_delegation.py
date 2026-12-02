"""작업판 관문(계획 승인 D-PLAN·검수 D-REVW·이해 확인 D-UNDR)의 기간 위임·자율주행 적용. 위임 판정은 claude/hooks/lib/delegation.py,
자율주행 범위는 hubs/decide_tiers.tsv(decide_tier.autopilot_covers) 한 곳. 모듈을 못 찾거나 위임이 없으면 False(기존 관문 그대로)."""
import os
import subprocess
import sys

_LIB = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "claude", "hooks", "lib")
_HUBS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "hubs", "scripts")
sys.path.insert(0, _LIB)
try:
    import auto_ready
    import delegation
except ImportError:  # 설치 위치가 달라 훅 모듈이 없으면 위임 없이 동작
    delegation = None
sys.path.insert(0, _HUBS)
try:
    import decide_tier
except ImportError:  # 표 판정이 없으면 자율주행 없이 동작
    decide_tier = None

BASES = ("origin/dev", "origin/main")
GIT_TIMEOUT = 10


def _git(ws, *args):
    p = subprocess.run(["git", "-C", ws, *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    return p.stdout.strip() if p.returncode == 0 else None


def evidence(ws):
    """작업 공간의 바뀐 파일(기준 브랜치 대비)과 머리 커밋 로컬 검사기 통과 여부. 못 구하면 None"""
    if not ws or not os.path.isdir(ws):
        return None
    try:
        head = _git(ws, "rev-parse", "HEAD")
        base = next((b for b in BASES if _git(ws, "rev-parse", "-q", "--verify", b)), "")
        if not head or not base or _git(ws, "status", "--porcelain") != "":
            return None  # 커밋 안 한 변경이 있으면 검사 기록이 그 상태를 대변하지 않음
        files = (_git(ws, "diff", "--name-only", f"{base}...HEAD") or "").splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return None
    gate = os.environ.get("LG_STORE") or os.path.expanduser("~/.config/lrm-hubs/local-gate")
    return {"files": files, "passed": bool(files) and auto_ready.gate_passed(head, gate)}


def delegated(kind, projects, did, title, ws="", hub=None):
    """위임으로 자동 승인이면 묶음 보고에 남기고 True"""
    if delegation is None:
        return False
    names = [p for p in projects if p]
    rec = delegation.active(kind, names, hub)
    if rec is None:
        return False
    if rec["cond"] != "any" and not delegation.evidence_ok(evidence(ws)):
        return False
    delegation.note(rec, did, title, names[0] if names else "", hub)
    return True


def autopilot(projects, did, title, hub=None):
    """자율주행이 켜졌고 그 결정이 표의 자율주행 범위면 묶음 보고에 남기고 True. 판정은 작업판 관문이 함(계획을 쓴 작업자가 아님)"""
    if delegation is None or decide_tier is None or not decide_tier.autopilot_covers(did, ""):
        return False
    names = [p for p in projects if p]
    rec = delegation.active(delegation.AUTOPILOT, names, hub)
    if rec is None:
        return False
    mode = decide_tier.cowork_tier(names[0] if names else "", hub or "")
    if mode == decide_tier.PROCEED:  # 같이 일하기: 결정 카드를 보낸 뒤 먼저 진행. 멈춤을 누르면 사람 답을 기다림
        return bool(decide_tier.answer_store.AnswerStore(hub or decide_tier.HUB_DIR).cards(did)) and not decide_tier.held(did, hub or "")
    if mode != decide_tier.AUTO:
        return False
    delegation.note(rec, did, title, names[0] if names else "", hub)
    return True
