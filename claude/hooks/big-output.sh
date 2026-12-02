#!/usr/bin/env bash
# PostToolUse(Bash): 출력이 20KB 넘으면 다음 호출용 줄이기 안내(차단 아님) + 주간 비교용 기록 한 줄.
# 왜: 큰 결과는 이후 모든 호출에서 다시 읽힘(12-02 측정: 3일간 20KB 초과 결과 1,496회, 자동 compact 296회).
# 기록: $STATE_DIR/logs/big-output.tsv (시각·세션·KB·명령 앞 80자). 집계는 hook_stats.py 의 big_outputs.
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/common.sh"
LIMIT="${LRM_BIG_OUTPUT_BYTES:-20480}"
hook_input
n=$(printf '%s' "$HOOK_JSON" | jq -r '[.tool_response.stdout?, .tool_response.stderr?, (if (.tool_response|type)=="string" then .tool_response else empty end)] | map(select(type=="string") | utf8bytelength) | add // 0' 2>/dev/null)
[ "${n:-0}" -gt "$LIMIT" ] 2>/dev/null || exit 0
kb=$((n / 1024))
cmd=$(hj '.tool_input.command' | tr '\t\n' '  ' | cut -c1-80)
printf '%s\t%s\t%s\t%s\n' "$(date '+%F %T')" "$(hj '.session_id')" "$kb" "$cmd" >> "$STATE_DIR/logs/big-output.tsv"
jq -cn --arg kb "$kb" '{hookSpecificOutput:{hookEventName:"PostToolUse",additionalContext:("[big-output] 출력 " + $kb + " KB — 이 결과는 이후 매 호출마다 다시 읽힘. 다음엔 head/grep/sed -n 범위·--json 필드 지정으로 필요한 줄만, 긴 로그는 파일로 받아 grep. 허브 상태 확인은 hub_digest.py 1회.")}}'
