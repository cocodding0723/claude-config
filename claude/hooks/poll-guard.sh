#!/usr/bin/env bash
# PreToolUse(Bash): 폴링 차단 — sleep 20초 초과·while/until sleep 루프, 같은 PR 보기·우편 확인 30분 안 3번째(12-09 문맥 줄이기).
# 허용: sleep 20초 이하, gh pr checks --watch·orchestration check --wait(한 번에 깨는 대기). 판정은 lib/poll_guard.py. 검사 실패는 통과.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -Eq 'sleep|gh +pr|orchestration +(check|inbox)' || exit 0   # 해당 명령이 아니면 즉시 통과
sid=$(printf '%s' "$input" | jq -r '.session_id // ""' 2>/dev/null)
DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
state="${CLAUDE_HOOKS_STATE:-$HOME/.claude/hooks/state}/sessions"; mkdir -p "$state" 2>/dev/null
printf '%s' "$cmd" | python3 -I "$DIR/lib/poll_guard.py" "$state/${sid:-nosid}.poll" || echo "poll-guard: 실행 실패 — 통과 처리" >&2
exit 0
