#!/usr/bin/env python3
"""기능 구현 동시 상한. 남은 메모리·부하·Unity 자리와 진행 중 기능의 상태로 매번 계산.
board-stage(구현 진입 검사)·feature_open.sh(코디네이터 생성 안내)가 같은 함수를 부름. 기준값은 schedule.tsv 의 build_* 줄.

사용: board_caps.py status [--project 키] [--json]   지금 상한·사용량·근거(BOARD_DIR 작업판의 열린 기능 카드로 셈)
고정: 환경 BOARD_BUILD_LIMIT=N, 또는 schedule.tsv 의 build_limit / build_limit:<프로젝트> 줄. 있으면 계산하지 않음
시험: LRM_SYSINFO_JSON(자원 조회 고정), LRM_UNITY_SLOTS(Unity 자리 고정)"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))  # unity_res: 자원 조회·Unity 자리 계산 공용
import board_sched as sched  # noqa: E402

try:
    import unity_res  # noqa: E402
except ImportError:  # 저장소 밖 설치 등. 계산 없이 안전 기본값
    unity_res = None

ENV_FIXED = "BOARD_BUILD_LIMIT"
FALLBACK = 5  # 자원 조회가 안 될 때. 예전 고정 상한
# 표에 없을 때만 쓰는 기본값. 고칠 땐 schedule.tsv
DEFAULTS = {
    "build_min": 2,            # 압박 중에도 보장할 수
    "build_max": 8,            # 자원이 넉넉해도 넘지 않을 수(검수·병합 병목)
    "build_mb_per": 4096,      # 구현 중 기능 1개가 쓰는 메모리(작업자 2~3개·빌드 도구)
    "build_reserve_mb": 8192,  # OS·브라우저 몫
    "build_load_per_core": 2.0,
    "build_per_unity": 3,      # Unity 자리 1개로 검증을 돌릴 수 있는 기능 수
    "build_weight_blocked": 0.0,  # 막힌 기능(카드 상태 blocked)은 자원을 안 씀
    "build_weight_idle": 0.5,     # 진행 중 하위 카드가 없는 기능(답·검수 대기)
    "build_stale_hours": 24,      # 이 시간 넘게 갱신 없는 기능은 멈춘 것으로 봄
    "build_weight_stale": 0.0,    # 12-02 작업판: 구현 단계 30개 중 절반이 3일 넘게 갱신 없음
}


def conf(key):
    return sched.number(key, DEFAULTS[key])


def fixed(proj):
    """고정 상한. 환경 > 프로젝트 줄 > 전체 줄. 없으면 None"""
    v = os.environ.get(ENV_FIXED)
    if not v:
        rows = sched.settings()
        v = (rows.get(f"build_limit:{proj}") or rows.get("build_limit") or [""])[-1]
    try:
        return int(float(v)) if v else None
    except ValueError:
        return None


def _age_h(epic, now):
    try:
        return (now - datetime.fromisoformat(epic.get("updated_at", "").replace("Z", "+00:00")).timestamp()) / 3600
    except ValueError:
        return 0.0


def weight(epic, kids, now=None):
    """기능 하나가 상한에서 차지하는 몫"""
    if _age_h(epic, now or time.time()) > conf("build_stale_hours"):
        return conf("build_weight_stale")
    if epic.get("status") == "blocked":
        return conf("build_weight_blocked")
    if not any(k.get("parent") == epic.get("id") and k.get("status") == "in_progress" for k in kids):
        return conf("build_weight_idle")
    return 1.0


def used(busy, kids):
    return sum(weight(e, kids) for e in busy)


def dynamic(snap, unity_slots, busy=0.0):
    """자원 기준 상한과 근거 한 줄. 남은 메모리는 진행 중 기능이 이미 쓴 뒤라 그 수(busy)에 더함. 압박이면 지금 수 이상 늘리지 않음"""
    lo, hi = int(conf("build_min")), int(conf("build_max"))
    by_mem = int(busy + max(0, (snap["avail_mb"] - conf("build_reserve_mb")) // conf("build_mb_per")))
    pressed = snap["load"] > snap["cores"] * conf("build_load_per_core")
    by_unity = int(unity_slots * conf("build_per_unity"))
    n = int(busy) if pressed else min(by_mem, by_unity)
    why = (f"메모리 {snap['avail_mb'] // 1024}GB→{by_mem} · Unity 자리 {unity_slots}→{by_unity} · "
           f"부하 {snap['load']}/{snap['cores']}코어{'(압박)' if pressed else ''} · 범위 {lo}~{hi}")
    return max(lo, min(hi, n)), why


def limit(proj, probe=None, busy=0.0):
    """(상한, 근거). busy = 진행 중 기능 가중 합(used). 고정값이 있으면 그 값"""
    f = fixed(proj)
    if f is not None:
        return f, f"고정({ENV_FIXED} 또는 schedule.tsv build_limit)"
    if unity_res is None:
        return FALLBACK, "자원 조회 모듈 없음 → 기본값"
    probe = probe or unity_res.Probe()
    try:
        snap = probe.snapshot()
        return dynamic(snap, unity_res.allow_cmd(0, probe), busy)
    except (OSError, ValueError, KeyError, AttributeError) as e:
        return FALLBACK, f"자원 조회 실패({e}) → 기본값"


def status(proj, epics, kids, probe=None):
    busy = [e for e in epics if e.get("status") != "closed" and sched.BUILD_LABEL in (e.get("labels") or [])
            and (not proj or sched.project(e) == proj)]
    u = used(busy, kids)
    n, why = limit(proj, probe, u)
    return {"project": proj, "limit": n, "used": u, "building": [e.get("id") for e in busy], "why": why}


def _bd_list(*args):
    r = subprocess.run(["bd", "list", *args, "--limit", "0", "--json"], capture_output=True, text=True,
                       cwd=os.path.expanduser(os.environ.get("BOARD_DIR", "~/orca/board")))
    return json.loads(r.stdout or "[]") if r.returncode == 0 else []


def main(argv):
    ap = argparse.ArgumentParser(prog="board_caps.py", description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["status"])
    ap.add_argument("--project", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        epics, kids = _bd_list("-t", "epic"), _bd_list()
    except (OSError, ValueError) as e:
        print(f"실패: bd list ({e}). 조치: BOARD_DIR·bd 설치 확인", file=sys.stderr)
        return 4
    s = status(a.project, epics, kids)
    print(json.dumps(s, ensure_ascii=False) if a.json else f"구현 상한 {s['used']:g}/{s['limit']} — {s['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
