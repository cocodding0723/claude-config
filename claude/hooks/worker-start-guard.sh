#!/usr/bin/env bash
# PreToolUse(Bash): orchestration worker-start 의 중복 작업자·담당 아닌 봇의 수정 작업 공간을 거부(항목 783 결정4). 판정은 lib/worker_start_guard.py.
# 차단 범위: worker-start 한 가지. 야간·HANDOFF_OK 는 경고만, 조회 실패는 통과.
input=$(cat)
printf '%s' "$input" | grep -q 'worker[-_]start' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$input" | python3 -I "$GUARD_DIR/lib/worker_start_guard.py" || echo "worker-start-guard: 실행 실패 — 통과 처리" >&2
exit 0
