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

r=$(dh 'find ~ -name x'); case "$r" in "[find-wide] "*"대신: "*rg*) ok "find ~ 에 코드·대신 명령";; *) ko "find ~" "$r";; esac
[ "$(dh 'find ./x -name y')" = pass ] && ok "통과 결과는 그대로" || ko "통과" "출력 바뀜"
r=$(dhr "처음 보는 사유"); [ "$r" = "처음 보는 사유" ] && ok "모르는 사유는 원문 유지" || ko "모르는 사유" "$r"
r=$(dhr "작업 공간을 직접 만들지 않음(git worktree add 거부)"); case "$r" in "[worktree-add] "*create_worker_ws.sh*) ok "worktree add 안내";; *) ko "worktree" "$r";; esac
r=$(dhr "쓰기 대상을 해석할 수 없음(heredoc)"); case "$r" in "[write-opaque] "*Write*test-box*) ok "heredoc 쓰기 안내";; *) ko "heredoc" "$r";; esac
r=$(dhr "git stash drop/clear 차단됨."); case "$r" in "[stash-drop] "*"WIP 커밋"*) ok "stash drop 안내";; *) ko "stash" "$r";; esac
r=$(dhr "[find-wide] 이미 붙은 사유"); [ "$r" = "[find-wide] 이미 붙은 사유" ] && ok "코드 이미 있으면 그대로" || ko "중복 코드" "$r"

echo "----"; echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
