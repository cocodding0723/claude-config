#!/usr/bin/env bash
# PreToolUse(Bash): 봇 항목을 Waiting 으로 바꿀 때 사유에 조건·깨울 장치 id·마감 세 칸이 없으면 거부(12-07 대기 항목 점검).
# 차단 범위: `orca bot item set … --status waiting` 한 가지. 다른 상태 변경·댓글·다른 명령은 통과. 검사 실행 실패는 통과(작업을 막지 않음).
# 판정은 lib/wait_reason.py. stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -q 'waiting' || exit 0   # 해당 명령이 아니면 즉시 통과
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/wait_reason.py" || echo "item-wait-guard: 실행 실패 — 통과 처리" >&2
exit 0
