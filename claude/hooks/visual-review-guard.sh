#!/usr/bin/env bash
# PreToolUse(Bash): 봇 항목 댓글·bot reply 로 시안(아티팩트 링크·그림)을 보낼 때 astra 다른 세션 검수 판정을 요구(12-11 항목 629).
# 차단 범위: orca bot item comment|set|link·reply 중 시안 후보가 있고 VISUAL_REVIEW 판정이 없거나 안 맞을 때만. NOT_MOCKUP 사유는 통과·기록.
# 판정은 lib/visual_review.py. 실행 실패는 통과(작업을 막지 않음). stdin: hook JSON.
input=$(cat)
printf '%s' "$input" | grep -q 'bot' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$input" | python3 -I "$GUARD_DIR/lib/visual_review.py" || echo "visual-review-guard: 실행 실패 — 통과 처리" >&2
exit 0
