#!/usr/bin/env bash
# PreToolUse(Bash): orca bot item comment|reply --file·orca artifacts share|update 의 .html 이 doc-kit check.py 실패면 거부(항목 774). 판정은 lib/doc_publish_guard.py
# 실행 실패는 통과(검사기 고장이 게시 전체를 막지 않게)
input=$(cat)
printf '%s' "$input" | grep -qi 'orca' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
printf '%s' "$input" | python3 -I "$GUARD_DIR/lib/doc_publish_guard.py" 2>/dev/null
exit 0
