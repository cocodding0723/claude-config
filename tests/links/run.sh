#!/usr/bin/env bash
# 설치 목록 누락 검사: 훅 최상위 스크립트·작업판 명령·모듈이 links.tsv 에 없으면 실패.
# 근거(12-02): deny-hint.sh·board_delegation.py 가 목록에서 빠져 설치 뒤 훅 에러·작업판 가져오기 실패
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LINKS="$ROOT/links.tsv"
fail=0
cd "$ROOT" || exit 2
for f in $(git ls-files 'claude/hooks/*.sh' 'board/bin/*' 'board/lib/*.py'); do
  case "$f" in claude/hooks/*/*) continue ;; esac  # lib 는 폴더째 링크
  if ! cut -f1 "$LINKS" | grep -qx "$f"; then
    echo "FAIL  links.tsv 에 없음: $f"; fail=$((fail + 1))
  fi
done
[ "$fail" = 0 ] && echo "통과: 설치 목록 누락 없음" || echo "실패 $fail건 — links.tsv 에 한 줄씩 추가"
exit $((fail > 0))
