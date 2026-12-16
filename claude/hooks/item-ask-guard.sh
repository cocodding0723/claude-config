#!/usr/bin/env bash
# PreToolUse(Bash): 봇 항목에 이미 답한 질문을 다시 거는 `orca bot item set … --ask` 거부(12-09 항목 453 재게시).
# + 오너 질문 전 보고 문서·항목 글 로컬 경로(lib/item_gate.py, 12-16 항목 776).
# 차단 범위: 같은 항목에서 같은 질문(첫 줄)에 오너 답 이벤트가 있을 때만. 조회 실패·다른 명령은 통과.
# 판정은 lib/ask_repeat.py → hubs/scripts/item_asked.py. stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -q 'bot item' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
# 12-16 항목 776: 오너 질문(needs-you·--ask)은 보고 문서 링크 뒤에만, 항목 글의 로컬 경로 거부. 차단 범위는 bot item 명령만(커밋·push·야간 작업 무관)
out=$(printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/item_gate.py" 2>/dev/null)
[ -n "$out" ] && { printf '%s\n' "$out"; exit 0; }
printf '%s' "$cmd" | grep -q -- '--ask' || exit 0
out=$(printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/ask_repeat.py") || echo "item-ask-guard: 실행 실패 — 통과 처리" >&2
[ -n "$out" ] && { printf '%s\n' "$out"; exit 0; }
# 항목 783 결정2: 병합·외부 전달·비용·되돌리기 어려움·취향에 안 걸리는 질문은 경고만(거부 없음, 야간 포함)
printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/ask_need.py" 2>/dev/null
exit 0
