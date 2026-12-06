#!/usr/bin/env bash
# pre-push: 로컬 전용 시험 브랜치(test/local-suite)가 원격으로 나가지 않게 막음. 모든 저장소 대상(브랜치가 없으면 즉시 통과).
# 막는 것: 그 브랜치 자체 push · 그 브랜치 커밋을 품은 커밋 push(dev 병합 경로) · 시험 폴더(Tests.Local/)가 든 트리 push.
# 사용자 승인 12-06: 시험 코드는 로컬 브랜치에만, 게임 기능 브랜치·dev 에 넣지 않음(정오님 허락 규칙).
SUITE_BRANCH=test/local-suite
SUITE_DIR=Tests.Local
set -u
tip=$(git rev-parse -q --verify "refs/heads/$SUITE_BRANCH" 2>/dev/null)
die() { printf 'local-suite 거부: %s\n  조치: %s\n' "$1" "$2" >&2; exit 1; }
while read -r lref lsha rref _; do
  [[ ${lsha:-0} =~ ^0+$ ]] && continue
  case "$lref $rref" in *"$SUITE_BRANCH"*) die "$SUITE_BRANCH 는 로컬 전용" "push 하지 않음. 시험은 lrm-verify suite save 로 로컬에만 저장";; esac
  if [ -n "$tip" ] && git merge-base --is-ancestor "$tip" "$lsha" 2>/dev/null; then
    die "${lsha:0:8} 이 $SUITE_BRANCH 커밋을 품음(병합됨)" "그 병합을 되돌린 브랜치로 push. 시험 코드는 기능 브랜치·dev 에 넣지 않음"
  fi
  git cat-file -e "$lsha:$SUITE_DIR" 2>/dev/null && die "${lsha:0:8} 트리에 $SUITE_DIR/ 가 있음" "그 폴더를 커밋에서 빼고 다시 push(시험은 .lrm-local/ 에서만)"
done
exit 0
