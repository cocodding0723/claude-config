#!/usr/bin/env bash
# PostToolUse(Bash): `gh pr merge` 직후 오너 승인 인용 댓글(approval_quote.py)과 그 PR 의 작업 공간·카드 정리(pr_merged_cleanup.sh --apply)를 백그라운드로 띄움. 차단 없음.
# 왜: gh-watch(60초 주기)보다 빠르게, 세션이 병합한 PR 은 즉시 정리(사용자 12-02). 같은 PR 은 정리 스크립트의 처리 기록이 1회로 막음.
# 판정: 명령에 gh pr merge 가 있고, 그 PR 이 실제로 MERGED 일 때만 실행(실패한 병합·자동 병합 예약은 건너뜀 — gh-watch 가 나중에 줍음).
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/common.sh"
CLEANUP="${LRM_PR_CLEANUP:-$HOME/.config/lrm-hubs/pr_merged_cleanup.sh}"
# 병합 뒤 오너 승인 인용 한 줄(12-10 항목 555). 저장소의 hubs/scripts 를 훅 실제 위치 기준으로 찾음
QUOTE="${LRM_APPROVAL_QUOTE:-$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/../../hubs/scripts/approval_quote.py}"
HOOK_LIB="$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib"
hook_input
cmd=$(hj '.tool_input.command')
printf '%s' "$cmd" | grep -Eq '(^|[[:space:];&|(])gh[[:space:]]+pr[[:space:]]+merge([[:space:]]|$)' || exit 0
cwd=$(hj '.cwd'); [ -d "$cwd" ] || cwd="$PWD"

# 병합 대상: 병합 관문(pr_guard)과 같은 해석(따옴표·cd·같은 명령의 변수 대입 R=…; -R $R)
target=$(printf '%s' "$cmd" | python3 -I "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/lib/pr_guard.py" --merge-target "$cwd" 2>/dev/null)
ref=${target%%	*}; line=${target#*	}; [ "$line" = "$target" ] && line=""   # 저장소#번호<TAB>승인 인용 줄
repo=${ref%#*}; num=${ref##*#}
[ -n "$target" ] || exit 0  # 번호 없는 병합(현재 브랜치 PR)·못 푼 변수는 gh-watch 몫

log="$STATE_DIR/logs/merge-cleanup.log"
( state=$(gh pr view "$num" -R "$repo" --json state -q .state 2>/dev/null)
  [ "$state" = MERGED ] || { printf '%s\t%s#%s\tskip state=%s\n' "$(date '+%F %T')" "$repo" "$num" "${state:-?}" >> "$log"; exit 0; }
  printf '%s\t%s#%s\tstart\n' "$(date '+%F %T')" "$repo" "$num" >> "$log"
  [ -f "$QUOTE" ] && [ -n "$line" ] && python3 "$QUOTE" "$repo#$num" --line "$line" >> "$log" 2>&1
  [ -x "$CLEANUP" ] && "$CLEANUP" "$repo#$num" --apply --quiet >> "$log" 2>&1
  # claude-config 병합이면 설치본 체크아웃도 갱신(항목 774). 다른 저장소는 install_sync 가 건너뜀
  "${LRM_INSTALL_SYNC:-$HOOK_LIB/install_sync.sh}" pull --repo "$repo" >> "$log" 2>&1
) </dev/null >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
