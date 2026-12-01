#!/usr/bin/env bash
# 워커 작업 공간의 Claude 메모리 폴더를 같은 저장소 메인 체크아웃 메모리로 심볼릭 링크.
# Claude 메모리는 작업 폴더 경로별(~/.claude/projects/<경로 키>/memory)이라 워커가 메인 메모리를 못 봄(12-01 실측: 메인 234개, 워커 0개).
# 사용:
#   mem_link.sh link --ws <작업 공간> [--repo <메인 체크아웃>] [--json]   한 곳 연결(즉시 적용)
#   mem_link.sh sweep [--root <작업 공간 루트>] [--repo <메인>] [--apply] [--json]   루트 아래 전부. 기본은 미리보기
# 판정(덮지 않음): same=이미 같은 링크, link=없음·빈 폴더라 연결, own=파일 든 폴더(개별 메모리 보존), other=다른 곳 링크·파일, no-main=메인 메모리 없음, long=키 200자 초과
# 종료 코드: 0 정상, 2 인자 오류, 3 link 대상이 보존 판정(own·other·no-main·long)
set -euo pipefail
PROJ="${CLAUDE_PROJECTS_DIR:-$HOME/.claude/projects}"
REPO="${REPO:-$HOME/orca/LoveRevolutionMaker}"
ROOT="${WS_ROOT:-$HOME/orca/workspaces/LoveRevolutionMaker}"
CFG_KEY_MAX=200  # Claude Code 는 이보다 긴 키를 잘라 해시를 붙임. 규칙을 재현하지 않고 건너뜀
usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; }

key_of() { # 경로 → 프로젝트 키(영숫자 외 문자를 - 로)
  python3 -c 'import re,sys; print(re.sub(r"[^A-Za-z0-9]", "-", sys.argv[1]), end="")' "$1"
}

judge() { # 작업 공간 → "상태<TAB>작업 공간<TAB>메모리 경로"
  local ws="$1" main dst k
  main="$PROJ/$(key_of "$REPO")/memory"
  k="$(key_of "$ws")"; dst="$PROJ/$k/memory"
  if [ ! -d "$main" ]; then printf 'no-main\t%s\t%s\n' "$ws" "$dst"; return; fi
  if [ "${#k}" -gt "$CFG_KEY_MAX" ]; then printf 'long\t%s\t%s\n' "$ws" "$dst"; return; fi
  if [ -L "$dst" ]; then
    if [ "$(readlink "$dst")" = "$main" ]; then printf 'same\t%s\t%s\n' "$ws" "$dst"; else printf 'other\t%s\t%s\n' "$ws" "$dst"; fi
  elif [ -e "$dst" ] && [ ! -d "$dst" ]; then printf 'other\t%s\t%s\n' "$ws" "$dst"
  elif [ -d "$dst" ] && [ -n "$(ls -A "$dst")" ]; then printf 'own\t%s\t%s\n' "$ws" "$dst"
  else printf 'link\t%s\t%s\n' "$ws" "$dst"; fi
}

apply_one() { # 판정이 link 일 때만 연결. 빈 폴더만 지우고 링크
  local st="$1" dst="$3"
  [ "$st" = link ] || return 0
  mkdir -p "$(dirname "$dst")"
  if [ -d "$dst" ]; then rmdir "$dst"; fi
  ln -s "$PROJ/$(key_of "$REPO")/memory" "$dst"
}

emit() {
  if [ "$JSON" = 1 ]; then
    jq -nc --arg s "$1" --arg w "$2" --arg m "$3" --argjson a "$APPLY" '{status:$s, ws:$w, memory:$m, applied:($a == 1 and $s == "link")}'
  else printf '%-8s %s\n' "$1" "$2"; fi
}

cmd="${1:-}"; [ $# -gt 0 ] && shift
WS="" APPLY=0 JSON=0
while [ $# -gt 0 ]; do case "$1" in
  --ws) WS="$2"; shift 2;; --repo) REPO="$2"; shift 2;; --root) ROOT="$2"; shift 2;;
  --apply) APPLY=1; shift;; --json) JSON=1; shift;; -h|--help) usage; exit 0;;
  *) echo "알 수 없는 인자: $1 — mem_link.sh --help 확인" >&2; exit 2;; esac; done
REPO="${REPO%/}"
case "$cmd" in
  link)
    [ -n "$WS" ] || { echo "--ws 필요 — 예: mem_link.sh link --ws ~/orca/workspaces/LoveRevolutionMaker/foo" >&2; exit 2; }
    APPLY=1
    IFS=$'\t' read -r st w d < <(judge "${WS%/}")
    apply_one "$st" "$w" "$d"; emit "$st" "$w" "$d"
    case "$st" in link|same) exit 0;; *) exit 3;; esac ;;
  sweep)
    [ -d "$ROOT" ] || { echo "작업 공간 루트 없음: $ROOT — --root 로 지정" >&2; exit 2; }
    n=0
    for ws in "$ROOT"/*/; do
      ws="${ws%/}"; [ -e "$ws/.git" ] || continue  # git 작업 공간만
      IFS=$'\t' read -r st w d < <(judge "$ws")
      if [ "$APPLY" = 1 ]; then apply_one "$st" "$w" "$d"; fi
      emit "$st" "$w" "$d"; n=$((n + 1))
    done
    if [ "$JSON" = 0 ]; then
      if [ "$APPLY" = 1 ]; then echo "적용: ${n}곳 판정"; else echo "미리보기: ${n}곳 판정. 적용은 --apply"; fi
    fi ;;
  -h|--help) usage ;;
  "") usage; exit 2 ;;
  *) echo "알 수 없는 명령: $cmd — link 또는 sweep" >&2; exit 2 ;;
esac
