#!/usr/bin/env bash
# SessionStart: prune old state, report stale worktrees, kick off GitHub issue sync (detached).
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/common.sh"
hook_input; cwd=$(hj '.cwd'); src=$(hj '.source')
prune_state
# 압축 직후 코디네이터 허브: 카드 상태 재주입(아래 stale 보고와 한 번에 내보냄)
restore=""; [ "$src" = compact ] && restore=$("$HOOKS_DIR/lib/compact_restore.sh" "$cwd" 2>/dev/null)
sync=""; [ "$src" = compact ] || sync=$("$HOOKS_DIR/lib/install_sync.sh" check 2>/dev/null)
emit() { jq -cn --arg m "$1" --arg c "$2" '{hookSpecificOutput:{hookEventName:"SessionStart", additionalContext:$c}} + (if $m != "" then {systemMessage:$m} else {} end)'; }
top=$(repo_top "$cwd") || { [ -n "$sync" ] && emit "$sync" "$sync"; exit 0; }
git -C "$top" worktree prune 2>/dev/null

# --- stale worktree report (never deletes) ---
main=$(git -C "$top" symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##'); main=${main:-main}
report=""; total=0; stale=0
while IFS= read -r line; do
  case "$line" in
    "worktree "*) wt=${line#worktree }; total=$((total+1)) ;;
    "branch "*)   br=${line#branch refs/heads/} ;;
    "")
      [ -n "$wt" ] && [ "$wt" != "$(git -C "$top" rev-parse --path-format=absolute --show-toplevel)" ] && [ -n "$br" ] && {
        reason=""
        git -C "$top" merge-base --is-ancestor "$br" "$main" 2>/dev/null && reason="${main}에 merge됨"
        [ -z "$reason" ] && [ -n "$(find "$wt" -maxdepth 0 -mtime +7 2>/dev/null)" ] && reason="7일+ 미변경"
        [ -n "$reason" ] && {
          dirty=$(git -C "$wt" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
          stale=$((stale+1)); report="$report
  - $wt ($br, $reason${dirty:+, 미커밋 ${dirty}개})"
        }
      }
      wt=""; br="" ;;
  esac
# $() 가 끝 빈 줄을 지우므로 밖에서 붙임. 없으면 마지막 작업 공간이 빠짐
done <<< "$(git -C "$top" worktree list --porcelain 2>/dev/null)"$'\n'

# --- issue sync (detached, incremental, max every 6h) ---
if [ "$src" != compact ] && [ -n "$(gh_slug "$top")" ]; then
  rh=$(repo_hash "$top"); stamp="$(repo_dir "$rh")/issues.sync"
  if [ ! -f "$stamp" ] || [ "$(( $(date +%s) - $(cat "$stamp") ))" -gt 21600 ]; then
    nohup "$HOOKS_DIR/lib/issue-sync.sh" "$top" >/dev/null 2>&1 &
  fi
fi

# 계정 프로필 설정이 정본과 다르면 경고만(12-16 항목 776, 막지 않음)
drift=""; [ "$src" = startup ] && drift=$(python3 -I "$HOOKS_DIR/lib/profile_settings.py" check --quiet 2>/dev/null)
[ -n "$drift" ] && restore="${restore:+$restore
}$drift"
[ -n "$report" ] || [ -n "$restore" ] || [ -n "$sync" ] || exit 0
msg="$sync"; [ -n "$report" ] && msg="${msg:+$msg
}stale worktree 발견 (총 ${total}개 중):$report
정리하려면 /worktree-gc"
# 모델에는 한 줄만(목록은 매 세션 첫 턴 수 KB). 사용자 화면(systemMessage)엔 전체 목록
ctx=""; [ -n "$report" ] && ctx="stale worktree ${stale}개(총 ${total}개). 목록·정리는 /worktree-gc"
[ -n "$restore" ] && ctx="${ctx:+$ctx
}$restore"
[ -n "$sync" ] && ctx="${ctx:+$ctx
}$sync"
emit "$msg" "$ctx"
