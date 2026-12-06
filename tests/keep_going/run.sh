#!/usr/bin/env bash
# keep-going 훅(claude/hooks/keep-going.sh) 시험. 가짜 Stop 입력만 씀.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
H="$HERE/../../claude/hooks/keep-going.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
unset ORCA_ROLE
run() { jq -cn --arg c "$1" --arg m "$2" --argjson a "${3:-false}" '{hook_event_name:"Stop",cwd:$c,last_assistant_message:$m,stop_hook_active:$a}' | bash "$H"; }
HUB=/Users/x/orca/workspaces/coord-di-hub
STALL=$'접수 단계를 닫았습니다.\n\n다음 단계\n1. 승인 카드를 올립니다.\n\n다음 행동: 사용처를 센 뒤 처리표 초안을 씁니다.'
[ "$(run "$HUB" "$STALL" | jq -r .decision)" = block ] && ok "허브 + 다음 행동으로 끝 → 되돌림" || ko "block" ""
[ -z "$(run "$HUB" "$STALL" true)" ] && ok "재진입이면 통과(무한 반복 없음)" || ko "재진입" ""
[ -z "$(run /Users/x/orca/LoveRevolutionMaker "$STALL")" ] && ok "허브 밖 세션은 대상 아님" || ko "허브 밖" ""
[ -z "$(run "$HUB" $'요약\n\n다음 행동: 사용자 답을 기다립니다.')" ] && ok "기다림 신호 있으면 통과" || ko "기다림" ""
[ -z "$(run "$HUB" $'다음 행동: X\n\n끝. 결정 카드 올림, 답 대기.')" ] && ok "마지막 문단만 판정" || ko "마지막 문단" ""
[ -z "$(run "$HUB" '기능 1 완료. 커밋 abc123.')" ] && ok "다음 행동 없는 보고는 통과" || ko "일반 보고" ""
[ -z "$(ORCA_ROLE=main run "$HUB" "$STALL")" ] && ok "ORCA_ROLE=main 이면 대상 아님" || ko "role main" ""
[ "$(ORCA_ROLE=worker run /tmp/ws "$STALL" | jq -r .decision)" = block ] && ok "ORCA_ROLE=worker 는 대상" || ko "role worker" ""
[ "$(printf garbage | bash "$H"; echo $?)" = 0 ] && ok "깨진 입력도 종료 0" || ko "깨진 입력" ""
[ -z "$(run "$HUB" '다음 행동: 워커가 보고하면 카드 2를 병합합니다.')" ] && ok "조건부 다음 행동(~하면)은 통과" || ko "조건부" ""
T=$(mktemp -d)
WAIT='PR 올림. CI 결과 나오면 확인하겠습니다.'
printf '%s\n' '{"type":"user","message":{"content":"진행"}}' '{"type":"assistant","message":{"content":[{"type":"text","text":"x"}]}}' >"$T/no.jsonl"
printf '%s\n' '{"type":"user","message":{"content":"진행"}}' '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash","input":{"command":"orca automations watch-pr o/r#1 --bot b"}}]}}' >"$T/yes.jsonl"
runt() { jq -cn --arg c "$HUB" --arg m "$WAIT" --arg t "$1" '{hook_event_name:"Stop",cwd:$c,last_assistant_message:$m,transcript_path:$t}' | bash "$H"; }
[ "$(runt "$T/no.jsonl" | jq -r .decision)" = block ] && ok "기다림 + 깨울 장치 없음 → 되돌림" || ko "장치 없음" ""
[ -z "$(runt "$T/yes.jsonl")" ] && ok "watch-pr 만든 뒤 기다림은 통과" || ko "장치 있음" ""
rm -rf "$T"
printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
