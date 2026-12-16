#!/usr/bin/env bash
# PreToolUse(Claude Docs 쓰기·Artifact): 세션 claude.ai 계정이 허용 표 밖이면 게시 거부. 판정은 lib/docs_account_guard.py
# 실행 실패는 통과(계정 확인 실패가 게시 전체를 막지 않게. 표 밖 판정만 거부)
input=$(cat)
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$input" | python3 -I "$GUARD_DIR/lib/docs_account_guard.py" 2>/dev/null
exit 0
