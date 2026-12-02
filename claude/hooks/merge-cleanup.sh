#!/usr/bin/env bash
# PostToolUse(Bash): `gh pr merge` 직후 그 PR 의 작업 공간·카드 정리(pr_merged_cleanup.sh --apply)를 백그라운드로 띄움. 차단 없음.
# 왜: gh-watch(60초 주기)보다 빠르게, 세션이 병합한 PR 은 즉시 정리(사용자 12-02). 같은 PR 은 정리 스크립트의 처리 기록이 1회로 막음.
# 판정: 명령에 gh pr merge 가 있고, 그 PR 이 실제로 MERGED 일 때만 실행(실패한 병합·자동 병합 예약은 건너뜀 — gh-watch 가 나중에 줍음).
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/common.sh"
CLEANUP="${LRM_PR_CLEANUP:-$HOME/.config/lrm-hubs/pr_merged_cleanup.sh}"
hook_input
cmd=$(hj '.tool_input.command')
printf '%s' "$cmd" | grep -Eq '(^|[[:space:];&|(])gh[[:space:]]+pr[[:space:]]+merge([[:space:]]|$)' || exit 0
[ -x "$CLEANUP" ] || exit 0
cwd=$(hj '.cwd'); [ -d "$cwd" ] || cwd="$PWD"

# 병합 대상: URL 이면 그 저장소·번호, 아니면 -R/--repo 또는 작업 폴더 origin 과 번호
seg=$(printf '%s' "$cmd" | grep -Eo 'gh[[:space:]]+pr[[:space:]]+merge[^;&|]*' | head -1)
url=$(printf '%s' "$seg" | grep -Eo 'https://github\.com/[^/[:space:]]+/[^/[:space:]]+/pull/[0-9]+' | head -1)
if [ -n "$url" ]; then
  repo=$(printf '%s' "$url" | sed -E 's#https://github\.com/([^/]+/[^/]+)/pull/.*#\1#'); num=${url##*/}
else
  repo=$(printf '%s' "$seg" | grep -Eo -- '(-R|--repo)[[:space:]=]+[^[:space:]]+' | head -1 | sed -E 's/^(-R|--repo)[[:space:]=]+//')
  num=$(printf '%s' "$seg" | sed -E 's/^gh[[:space:]]+pr[[:space:]]+merge//' | tr ' ' '\n' | grep -Ex '[0-9]+' | head -1)
  [ -n "$repo" ] || repo=$(git -C "$cwd" remote get-url origin 2>/dev/null | sed -E 's#^(git@github\.com:|https://github\.com/)##; s#\.git$##')
fi
[ -n "$repo" ] && [ -n "$num" ] || exit 0  # 번호 없는 병합(현재 브랜치 PR)은 gh-watch 몫

log="$STATE_DIR/logs/merge-cleanup.log"
( state=$(gh pr view "$num" -R "$repo" --json state -q .state 2>/dev/null)
  [ "$state" = MERGED ] || { printf '%s\t%s#%s\tskip state=%s\n' "$(date '+%F %T')" "$repo" "$num" "${state:-?}" >> "$log"; exit 0; }
  printf '%s\t%s#%s\tstart\n' "$(date '+%F %T')" "$repo" "$num" >> "$log"
  "$CLEANUP" "$repo#$num" --apply --quiet >> "$log" 2>&1
) </dev/null >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
