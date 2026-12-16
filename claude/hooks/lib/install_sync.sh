#!/usr/bin/env bash
# 설치본(~/.claude/* 링크가 가리키는 claude-config 체크아웃)을 origin/main 으로 맞춤. 항목 774: 병합한 규칙이 설치본에 안 들어가 세션에 적용 안 되던 사고.
# 사용: install_sync.sh pull [--repo 소유자/이름]  — fetch + pull --ff-only --autostash, 결과 한 줄을 로그에
#       install_sync.sh check                     — fetch 없이 뒤처짐만 보고(한 줄), 뒤면 pull 을 백그라운드로
# --repo 가 체크아웃의 origin 과 다르면 아무것도 안 함. 종료 코드는 항상 0(훅에서 부름).
. "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")/common.sh"
DIR="${CLAUDE_CONFIG_CHECKOUT:-$HOME/orca/claude-config}"
CLAUDE_HOOKS_HOME="${CLAUDE_HOOKS_HOME:-$HOME/.claude/hooks}"
LOG="$STATE_DIR/logs/install-sync.log"
mode=${1:-check}; want=""; [ "${2:-}" = --repo ] && want=${3:-}
mkdir -p "$(dirname "$LOG")"
note() { printf '%s\t%s\n' "$(date '+%F %T')" "$1" >> "$LOG"; }
[ -d "$DIR/.git" ] || [ -f "$DIR/.git" ] || exit 0
slug=$(git -C "$DIR" remote get-url origin 2>/dev/null | sed -E 's#(\.git)?/*$##; s#^.*[:/]([^/]+/[^/]+)$#\1#')
[ -z "$want" ] || [ "$(printf '%s' "$want" | tr A-Z a-z)" = "$(printf '%s' "$slug" | tr A-Z a-z)" ] || exit 0
br=$(git -C "$DIR" branch --show-current 2>/dev/null)

pull() {
  [ "$br" = main ] || { note "갱신 안 함: 체크아웃 브랜치 ${br:-분리됨} — $DIR 에서 git switch main"; return; }
  lock="$STATE_DIR/install-sync.lock"
  find "$lock" -maxdepth 0 -mmin +10 -exec rmdir {} \; 2>/dev/null
  mkdir "$lock" 2>/dev/null || { note "갱신 건너뜀: 다른 갱신이 실행 중 ($lock)"; return; }
  old=$(git -C "$DIR" rev-parse HEAD)
  if ! ferr=$(git -C "$DIR" fetch -q origin main 2>&1); then
    note "갱신 실패: fetch — $(printf '%s' "$ferr" | grep -m1 -E 'fatal|error' || printf '%s' "$ferr" | tail -1). 네트워크·인증 확인 뒤 $DIR 에서 git fetch"
    rmdir "$lock"; return
  fi
  both=$(comm -12 <(git -C "$DIR" diff --name-only HEAD | sort) <(git -C "$DIR" diff --name-only --no-renames HEAD origin/main 2>/dev/null | sort) | tr '\n' ' ')
  if [ "$(git -C "$DIR" branch --show-current)" != main ]; then
    note "갱신 안 함: 갱신 중 브랜치가 바뀜 — $DIR 에서 git switch main"
  elif [ -n "$both" ]; then
    note "갱신 건너뜀: 로컬 수정과 겹치는 파일 ${both}— $DIR 에서 수정을 커밋하거나 되돌린 뒤 git pull --ff-only"
  elif ! out=$(git -C "$DIR" merge --ff-only --autostash -q origin/main 2>&1); then
    note "갱신 실패: $(printf '%s' "$out" | grep -v '^\s*$' | tail -1) — $DIR 에서 git status 확인 뒤 git pull --ff-only --autostash"
  elif [ -n "$(git -C "$DIR" ls-files -u)" ]; then
    note "갱신 뒤 로컬 수정 재적용 충돌: $(git -C "$DIR" ls-files -u | cut -f2 | sort -u | tr '\n' ' ')— 훅이 깨졌을 수 있음. $DIR 에서 충돌 해결 뒤 git stash list 의 수정분 확인"
  else
    note "갱신 $(git -C "$DIR" rev-parse --short HEAD)$(git -C "$DIR" diff --quiet "$old" HEAD -- links.tsv claude/settings.base.json || echo " — 새 링크·훅 있음: $DIR/install.sh --dry-run 확인 뒤 install.sh")"
  fi
  rmdir "$lock"
}

# settings 가 부르는 ~/.claude/hooks 파일 중 없는 것을 저장소 파일로 링크(Codex 호환 훅은 체크아웃의 settings.base.json 을 바로 읽음)
link_hooks() {
  local base="$DIR/claude/settings.base.json" rel dst src
  [ -f "$base" ] || return
  for rel in $(grep -o '~/\.claude/hooks/[A-Za-z0-9._/-]*' "$base" | sed 's#^~/\.claude/hooks/##' | sort -u); do
    dst="$CLAUDE_HOOKS_HOME/$rel"; src="$DIR/claude/hooks/$rel"
    [ -e "$dst" ] && continue
    if [ ! -e "$src" ]; then
      note "훅 없음: settings 가 부르는 ~/.claude/hooks/$rel 이 저장소에도 없음 — settings.base.json 확인"
    elif mkdir -p "$(dirname "$dst")" && ln -sfn "$src" "$dst" 2>/dev/null; then
      note "훅 링크 추가: $rel"
    else
      note "훅 링크 실패: $dst — 권한 확인 뒤 $DIR/install.sh"
    fi
  done
}

case "$mode" in
  pull) pull; link_hooks ;;
  check)
    [ "$br" = main ] || exit 0
    n=$(git -C "$DIR" rev-list --count HEAD..origin/main 2>/dev/null || echo 0)
    ( git -C "$DIR" fetch -q origin main 2>/dev/null; [ "$(git -C "$DIR" rev-list --count HEAD..origin/main 2>/dev/null)" -gt 0 ] && pull; link_hooks ) </dev/null >/dev/null 2>&1 &
    disown 2>/dev/null
    [ "${n:-0}" -gt 0 ] && echo "설치본 claude-config 가 origin/main 보다 ${n}커밋 뒤 — 백그라운드로 갱신 중. 실패 시 $LOG 확인" ;;
esac
exit 0
