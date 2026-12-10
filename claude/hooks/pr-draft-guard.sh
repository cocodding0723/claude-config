#!/usr/bin/env bash
# PreToolUse(Bash): 새 PR 은 draft 로만(gh pr create 에 --draft 필수) + 생성 승인(Orca 하위 작업 공간의 자기 작업 브랜치는 상시, 그 밖은 D-PR<해시> 카드·계획·터미널 승인·메인 대화의 사용자 직접 지시. 사용자 11-16·11-17).
# ready·병합(12-10 항목 522): 승인 카드·장부·문장 대조 없이 기계 조건만(검사 성공·AI 리뷰 N/N·충돌 없음·미해결 지적 0). 오너 승인은 말로 받고 병합 뒤 PR 에 인용 한 줄. 판정 불가는 ask.
# 명령 해석은 lib/pr_guard.py(따옴표·heredoc 안 글자 무시, cd·-R 추적). stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
cwd=$(printf '%s' "$input" | jq -r '.cwd // ""' 2>/dev/null)
tp=$(printf '%s' "$input" | jq -r '.transcript_path // ""' 2>/dev/null)   # 메인 대화의 사용자 직접 지시 대조용
sid=$(printf '%s' "$input" | jq -r '.session_id // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -Eq '(^|[^[:alnum:]_.-])gh([^[:alnum:]_-]|$)' || exit 0   # gh 를 쓰지 않으면 즉시 통과
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
out=$(printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/pr_guard.py" "$cwd" "$tp" "$sid" 2>/dev/null) \
  || out=$(jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"ask",permissionDecisionReason:"pr-draft-guard 실행 실패 — gh pr create·ready·merge 가 규칙에 맞는지 확인 필요"}}')
[ -n "$out" ] && printf '%s\n' "$out"
exit 0
