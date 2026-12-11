#!/usr/bin/env bash
# deny-hint 시험: 거부 사유 코드·대신 할 명령. 임시 폴더만 씀.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
H="$HERE/../../claude/hooks"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-dh.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
mkdir -p "$SB/home"
export CLAUDE_HOOKS_STATE="$SB/state"

# dh <명령> [세션] → search-guard 를 감싼 결과의 사유(통과면 pass)
dh() {
  local out
  out=$(jq -cn --arg c "$1" --arg d "$SB" --arg s "${2:-}" '{tool_input:{command:$c},cwd:$d,session_id:$s}' | HOME="$SB/home" "$H/deny-hint.sh" bash "$H/search-guard.sh" 2>/dev/null)
  [ -z "$out" ] && { echo pass; return; }
  printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason'
}
# dhr <사유> [세션] → deny_hint.py 가 고친 사유
dhr() { jq -cn --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$r}}' | python3 -I "$H/lib/deny_hint.py" ${2:-} | jq -r '.hookSpecificOutput.permissionDecisionReason'; }

r=$(dh 'find / -name x'); case "$r" in "[find-wide] "*"대신: "*rg*) ok "find / 에 코드·대신 명령";; *) ko "find /" "$r";; esac
[ "$(dh 'find ./x -name y')" = pass ] && ok "통과 결과는 그대로" || ko "통과" "출력 바뀜"
r=$(dhr "처음 보는 사유"); [ "$r" = "처음 보는 사유" ] && ok "모르는 사유는 원문 유지" || ko "모르는 사유" "$r"
r=$(dhr "작업 공간을 직접 만들지 않음(git worktree add 거부)"); case "$r" in "[worktree-add] "*create_worker_ws.sh*) ok "worktree add 안내";; *) ko "worktree" "$r";; esac
r=$(dhr "쓰기 대상을 해석할 수 없음(heredoc)"); case "$r" in "[write-opaque] "*Write*test-box*) ok "heredoc 쓰기 안내";; *) ko "heredoc" "$r";; esac
r=$(dhr "git stash drop/clear 차단됨."); case "$r" in "[stash-drop] "*"WIP 커밋"*) ok "stash drop 안내";; *) ko "stash" "$r";; esac
r=$(dhr "[find-wide] 이미 붙은 사유"); [ "$r" = "[find-wide] 이미 붙은 사유" ] && ok "코드 이미 있으면 그대로" || ko "중복 코드" "$r"

# 같은 세션 같은 코드 2회째: 짧은 안내. 다른 세션·다른 코드는 첫 안내
dh 'find / -name x' s1 >/dev/null
r=$(dh 'find / -name x' s1); case "$r" in "[find-wide] 같은 거부 2회째"*"대신: "*) ok "2회째는 짧은 안내";; *) ko "2회째" "$r";; esac
case "$r" in *"루트 전체"*) ko "2회째 원문 생략" "$r";; *) ok "2회째는 원문 생략";; esac
r=$(dh 'find / -name x' s2); case "$r" in "[find-wide] "*"루트 전체"*) ok "다른 세션은 첫 안내";; *) ko "다른 세션" "$r";; esac
r=$(dhr "git stash drop/clear 차단됨." s1); case "$r" in *"회째"*) ko "다른 코드" "$r";; *) ok "다른 코드는 첫 안내";; esac
r=$(dhr "git stash drop/clear 차단됨." "../x"); case "$r" in *"회째"*) ko "이상한 세션 id" "$r";; *) ok "이상한 세션 id 는 상태 안 씀";; esac

# 승인 거부 반복: 3회째에 멈춤(continue:false), 다른 코드는 멈추지 않음
dhj() { jq -cn --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$r}}' | python3 -I "$H/lib/deny_hint.py" "$2"; }
A="Jira 상태 변경는 사용자 승인 뒤에만(시험)"
dhj "$A" s3 >/dev/null; r=$(dhj "$A" s3); [ "$(printf '%s' "$r" | jq -r '.continue')" = null ] && ok "승인 거부 2회째는 계속" || ko "승인 2회째" "$r"
r=$(dhj "$A" s3); printf '%s' "$r" | jq -e '.continue == false and (.stopReason | test("approval"))' >/dev/null && ok "승인 거부 3회째는 멈춤" || ko "승인 3회째" "$r"
for _ in 1 2; do dhj "git stash drop/clear 차단됨." s3 >/dev/null; done; r=$(dhj "git stash drop/clear 차단됨." s3)
[ "$(printf '%s' "$r" | jq -r '.continue')" = null ] && ok "다른 코드는 3회째도 계속" || ko "다른 코드 멈춤" "$r"

# ready·병합 조건 미충족(12-10 항목 522): 진행 중은 기다리라는 안내, 나머지는 조건 고침 안내
r=$(dhr "o/r#5 병합 조건 미충족: CI 진행 중: Unity — gh pr checks 5 -R o/r --watch 로 끝날 때까지 기다린 뒤 한 번만 다시 실행. 조건"); case "$r" in "[pr-wait] "*"--watch"*) ok "진행 중 거부는 pr-wait·--watch 안내";; *) ko "pr-wait" "$r";; esac
r=$(dhr "o/r#5 병합 조건 미충족: 충돌 있음. 조건"); case "$r" in "[pr-merge] "*"대신: "*) ok "병합 조건 미충족은 pr-merge";; *) ko "pr-merge" "$r";; esac
r=$(dhr "Ready 까지 만들고 보고한다. 병합은 오너 승인을 직접 들은 봇·메인 세션이 한다"); case "$r" in "[pr-session] "*"대신: "*) ok "작업자 세션 병합 거부는 pr-session";; *) ko "pr-session" "$r";; esac
r=$(dhr "o/r#5 ready 조건 미충족: 미해결 리뷰 스레드 1개. 조건"); case "$r" in "[pr-ready] "*) ok "ready 조건 미충족은 pr-ready";; *) ko "pr-ready" "$r";; esac
r=$(dhr "o/r#5 ready 조건 미충족: 정적 분석 기록 없음 — python3 x. 조건"); case "$r" in "[pr-evidence] "*"lrm-verify gate"*) ok "기록 없음 ready 거부는 pr-evidence + 명령";; *) ko "pr-evidence" "$r";; esac

# PR 관문 반복은 (저장소·PR·사유) 단위(#1794): 다른 PR·다른 사유는 첫 안내, 같은 PR·같은 사유만 2회째
M="o/r#7 병합 조건 미충족: AI 리뷰 전부 통과 아님. 조건"
dhr "$M" s4 >/dev/null
r=$(dhr "o/r#8 병합 조건 미충족: AI 리뷰 전부 통과 아님. 조건" s4); case "$r" in *"회째"*) ko "다른 PR" "$r";; *) ok "다른 PR 은 반복 아님";; esac
r=$(dhr "o/r#7 병합 조건 미충족: 충돌 있음. 조건" s4); case "$r" in *"회째"*) ko "다른 사유" "$r";; *) ok "다른 사유는 반복 아님";; esac
r=$(dhr "$M" s4); case "$r" in "[pr-merge] 같은 거부 2회째"*) ok "같은 PR·사유는 2회째";; *) ko "같은 PR 2회째" "$r";; esac

echo "----"; echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
