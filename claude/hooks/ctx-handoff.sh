#!/usr/bin/env bash
# PostToolUse: 세션 컨텍스트가 상한(기본 30만 토큰)을 넘으면 "기능 단위 끝나면 인계 문서 쓰고 새 세션" 안내를 세션당 1회(차단 아님).
# 왜: 호출당 입력이 턴 순번 따라 13.9만→69.4만으로 커짐. 30만에서 끊으면 추가 약 15% 절감(12-02 측정, 세션 596개).
# 계산: transcript 마지막 assistant usage 의 input + cache_read + cache_creation 토큰.
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/common.sh"
LIMIT="${LRM_CTX_HANDOFF_TOKENS:-300000}"
hook_input
sid=$(hj '.session_id'); tp=$(hj '.transcript_path')
[ -n "$sid" ] && [ -f "$tp" ] || exit 0
mark="$STATE_DIR/sessions/$sid.ctx-handoff"
[ -f "$mark" ] && exit 0
# 끝부분만 읽음. 긴 transcript 전체 파싱은 매 도구 호출마다 느림
n=$(tail -c 400000 "$tp" | grep '"usage"' | tail -1 | jq -r '(.message.usage // {}) | (.input_tokens // 0) + (.cache_read_input_tokens // 0) + (.cache_creation_input_tokens // 0)' 2>/dev/null)
[ "${n:-0}" -gt "$LIMIT" ] 2>/dev/null || exit 0
mkdir -p "$STATE_DIR/sessions" && : > "$mark"
k=$((n / 1000))
jq -cn --arg k "$k" --arg l "$((LIMIT / 1000))" '{hookSpecificOutput:{hookEventName:"PostToolUse",additionalContext:("[ctx-handoff] 컨텍스트 약 " + $k + "k 토큰(상한 " + $l + "k). 지금 기능 단위를 끝내면 인계 문서(목표·결정과 이유·남은 일·확인 방법)를 쓰고 새 세션으로 넘긴다. 코디네이터는 restart_hub.sh, 작업자는 반납 뒤 새 작업자 배정. 양식: orca-coordinator 스킬 「인계」. 진행 중 작업은 끊지 않는다.")}}'
