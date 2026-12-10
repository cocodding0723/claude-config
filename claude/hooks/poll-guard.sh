#!/usr/bin/env bash
# Pre/PostToolUse(Bash): 폴링 경고(막지 않음, 12-10 오너 결정) — sleep 합계 20초 초과·while/until sleep 루프, 같은 결과가 2번 연달아 나온 우편 확인·PR 보기(12-09 문맥 줄이기).
# 허용: 결과가 바뀐 확인(새 우편·push 뒤 상태), 새 우편 알림 뒤 확인, gh pr checks --watch·check --wait. 판정은 lib/poll_guard.py.
# deny-hint.sh 를 거치지 않고 직접 등록(그 파일이 없으면 훅 전체가 실패하던 문제). 검사 실패는 통과하되 stderr 에 남김.
# 사용: poll-guard.sh pre|post   (stdin hook JSON)
mode=${1:-pre}
input=$(cat)
printf '%s' "$input" | grep -Eq 'sleep|gh +pr|git +push|orchestration +(check|inbox)' || exit 0   # 해당 명령이 아니면 즉시 통과
sid=$(printf '%s' "$input" | jq -r '.session_id // ""' 2>/dev/null)
DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
state="${CLAUDE_HOOKS_STATE:-$HOME/.claude/hooks/state}/sessions"; mkdir -p "$state" 2>/dev/null
printf '%s' "$input" | python3 -I "$DIR/lib/poll_guard.py" "$mode" "$state/${sid:-nosid}.poll" || echo "poll-guard: 판정 실패 — 통과 처리. 조치: python3 $DIR/lib/poll_guard.py 실행 확인" >&2
exit 0
