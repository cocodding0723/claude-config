#!/usr/bin/env bash
# PreToolUse(Bash·Slack MCP 발송): 사장님 외 사람 DM·허용 표 밖 채널의 새 글만 승인 1건당 1회 통과(사용자 12-04).
# 판정은 lib/slack_send_guard.py, 표는 hubs/slack_send_allow.tsv. 실행 실패는 deny(받는 곳 확인 못 한 발송을 내보내지 않음).
input=$(cat)
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
out=$(printf '%s' "$input" | python3 -I "$GUARD_DIR/lib/slack_send_guard.py" 2>/dev/null) \
  || out=$(jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"slack-send-guard 실행 실패 — 받는 곳을 확인 못 해 발송 보류. 훅 오류를 사장님께 알릴 것"}}')
[ -n "$out" ] && printf '%s\n' "$out"
exit 0
