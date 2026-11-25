#!/usr/bin/env bash
# commit-msg 제목 길이 검사 시험. 임시 저장소에서 훅을 직접 실행함.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
HOOK="$HERE/../../git/hooks/commit-msg"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-cmsg.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
git init -q "$SB/r"; HOME="$SB/home"; mkdir -p "$HOME"
# 훅이 호출하는 _chain 은 시험에 불필요하므로 빈 실행 파일로 대체
mkdir -p "$SB/h"; cp "$HOOK" "$SB/h/commit-msg"; printf '#!/bin/sh\nexit 0\n' > "$SB/h/_chain"; chmod +x "$SB/h/_chain"
# rep <문자> <개수>
rep() { local o="" i; for ((i = 0; i < $2; i++)); do o+="$1"; done; printf '%s' "$o"; }
# chk <이름> <제목> <기대 0|1> [로케일]
chk() {
  local f="$SB/msg"; printf '%s\n\n본문\n' "$2" > "$f"
  (cd "$SB/r" && LC_ALL="${4:-C}" bash "$SB/h/commit-msg" "$f" >/dev/null 2>&1); local rc=$?
  [ "$rc" = "$3" ] && ok "$1" || ko "$1" "기대 $3, 실제 $rc"
}
for loc in C en_US.UTF-8; do
  chk "[$loc] 영문 50자 통과" "$(rep a 50)" 0 $loc
  chk "[$loc] 영문 51자 거부" "$(rep a 51)" 1 $loc
  chk "[$loc] 한글 50자 통과" "$(rep 가 50)" 0 $loc
  chk "[$loc] 한글 51자 거부" "$(rep 가 51)" 1 $loc
done
chk "Merge 면제" "Merge branch '$(rep a 60)'" 0
chk "fixup! 면제" "fixup! $(rep a 60)" 0
chk "squash! 면제" "squash! $(rep a 60)" 0
chk "Revert 면제" "Revert \"$(rep a 60)\"" 0
git -C "$SB/r" config hooks.ticketPattern '^[A-Z]+-[0-9]+ '
chk "티켓 패턴 설정: 길이 초과 거부" "ABC-1 $(rep a 60)" 1
chk "티켓 패턴 설정: 규칙 맞고 짧으면 통과" "ABC-1 짧음" 0
chk "티켓 패턴 설정: 규칙 위반 거부" "짧음" 1
printf '\nresult: %d pass, %d fail\n' "$PASS" "$FAIL"; [ "$FAIL" = 0 ]
