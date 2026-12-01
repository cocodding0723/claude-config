#!/bin/bash
# 감싼 PreToolUse 훅의 거부 사유에 사유 코드·대신 할 명령을 붙임(lib/deny_hint.py). deny 가 아니면 결과 그대로.
# 사용: deny-hint.sh <훅 명령...>   (settings 의 PreToolUse command 를 가장 바깥에서 감쌈)
set -u
[ $# -gt 0 ] || { sed -n '2,3p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
input=$(cat)
out=$(printf '%s' "$input" | "$@"); rc=$?
if [ -n "$out" ] && printf '%s' "$out" | grep -q '"deny"'; then
  sid=$(printf '%s' "$input" | jq -r '.session_id // ""' 2>/dev/null)
  hinted=$(printf '%s' "$out" | python3 -I "$DIR/lib/deny_hint.py" "$sid" 2>/dev/null) && [ -n "$hinted" ] && out=$hinted
fi
[ -n "$out" ] && printf '%s\n' "$out"
exit "$rc"
