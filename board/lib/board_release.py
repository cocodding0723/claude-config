"""멈춘 카드 자동 해제 판정·실행. board-claim(겹친 카드)·board-release(전체 훑기)가 같이 씀.
해제 조건은 둘 다: 갱신(heartbeat 포함)이 release_hours(schedule.tsv) 넘게 없음 + 소유 작업 프로세스 없음.
작업 프로세스 = 카드 repo:·ws: 경로 안에서 연결된 Orca 터미널(orca terminal list). 경로가 사라졌으면 없음으로 봄.
Orca 조회 실패·경로 label 없음은 '모름'으로 보고 해제하지 않음(살아 있는 작업을 빼앗지 않기 위함)."""
import json
import os
import subprocess
from datetime import datetime, timezone

import board_scope as bs
import board_sched as sched
import incident

ORCA_ENV = "BOARD_ORCA"          # orca 실행 파일 덮어쓰기(시험용)
TERMINAL_LIMIT = "500"           # orca terminal list 상한. 넘치면(truncated) 모름
ORCA_TIMEOUT = 20
KIND = "stale_release"           # 사건 기록 종류
PATH_KEYS = ("repo", "ws")


def age_hours(card):
    """마지막 갱신 뒤 경과 시간. heartbeat 는 updated_at 을 안 바꾸므로 둘 중 늦은 쪽(없으면 0)"""
    ts = []
    for key in ("heartbeat_at", "updated_at", "started_at", "created_at"):
        try:
            ts.append(datetime.fromisoformat(card[key].replace("Z", "+00:00")))
        except (KeyError, AttributeError, ValueError):
            pass
    return (datetime.now(timezone.utc) - max(ts)).total_seconds() / 3600 if ts else 0.0


_TERMS = []


def terminals():
    """연결된 Orca 터미널의 작업 경로 목록. 조회 실패면 None"""
    if _TERMS:
        return _TERMS[0]
    try:
        r = subprocess.run([os.environ.get(ORCA_ENV) or "orca", "terminal", "list", "--limit", TERMINAL_LIMIT, "--json"],
                           capture_output=True, text=True, timeout=ORCA_TIMEOUT, stdin=subprocess.DEVNULL)
        res = json.loads(r.stdout)["result"] if r.returncode == 0 else None
        rows = None if not res or res.get("truncated") else [
            os.path.realpath(t["worktreePath"]) for t in res["terminals"]
            if t.get("connected") and not t.get("orphaned") and isinstance(t.get("worktreePath"), str)]
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        rows = None
    _TERMS.append(rows)
    return rows


def owner_alive(card):
    """참: 작업 프로세스 있음 · 거짓: 없음 · None: 모름"""
    paths = [os.path.expanduser(p) for k in PATH_KEYS for p in bs.labels(card, k) if os.path.isabs(os.path.expanduser(p))]
    if not paths:
        return None
    live = [os.path.realpath(p) for p in paths if os.path.isdir(p)]
    if not live:
        return False
    terms = terminals()
    if terms is None:
        return None
    return any(bs.covers(p, t) for p in live for t in terms)


def verdict(card):
    """(해제할지, 이유). 이유는 해제 안 할 때도 채움"""
    hours, limit = age_hours(card), sched.number("release_hours", sched.DEFAULTS["release_hours"])
    if hours <= limit:
        return False, f"{hours:.1f}시간 전 갱신(기준 {limit:g}시간)"
    alive = owner_alive(card)
    if alive is None:
        return False, f"{hours:.1f}시간 갱신 없음, 작업 프로세스 확인 불가(repo:·ws: 경로 없음 또는 orca 조회 실패)"
    if alive:
        return False, f"{hours:.1f}시간 갱신 없음, 작업 터미널은 살아 있음"
    return True, f"{hours:.1f}시간 갱신 없음(기준 {limit:g}시간), 작업 터미널 없음"


def release(card, actor, why, source):
    """진행 중 → 열림 + 담당 비움, 카드 코멘트·사건 기록. 성공하면 참"""
    env = dict(os.environ, BD_ACTOR=actor)
    run = lambda *a: subprocess.run(["bd", *a], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    r = run("update", card["id"], "--status", "open", "--assignee", "", "--force")
    if r.returncode != 0:
        return False
    run("comments", "add", card["id"], f"자동 해제: {why}. 담당 {card.get('assignee') or '?'} → 없음({source})")
    incident.record(KIND, why, source=source, card=card["id"], assignee=card.get("assignee") or "")
    return True
