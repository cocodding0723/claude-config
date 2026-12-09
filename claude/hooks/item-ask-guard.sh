#!/usr/bin/env bash
# PreToolUse(Bash): 봇 항목에 이미 답한 질문을 다시 거는 `orca bot item set … --ask` 거부(12-09 항목 453 재게시).
# 차단 범위: 같은 항목에서 같은 질문(첫 줄)에 오너 답 이벤트가 있을 때만. 조회 실패·다른 명령은 통과.
# 판정은 lib/ask_repeat.py → hubs/scripts/item_asked.py. stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -q -- '--ask' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/ask_repeat.py" || echo "item-ask-guard: 실행 실패 — 통과 처리" >&2
exit 0
