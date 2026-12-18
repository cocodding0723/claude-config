#!/usr/bin/env bash
# 역할 → 모델·생각 수준(effort) 출력. 표는 hubs/models.tsv 한 곳
# 사용: model_for.sh <역할> [--all|--next <현재 모델>|--effort|--args|--agent] [--size <small|normal|large>] [--fails <n>] [--reason "<사유>"] [--author <모델>] [--difficulty <easy|normal|hard>]
#       model_for.sh --list
#   기본은 첫 모델, --all 은 쉼표 순서 전체, --next 는 한도 걸린 모델 다음, --effort 는 생각 수준, --args 는 기동 인자 "--model M --effort E"
#   --size·--fails·--reason 이 표의 올림 조건에 맞으면 올림 역할 값을 냄(stderr 에 "올림: …" 한 줄). --author 는 그 모델 계열을 건너뜀(독립 리뷰)
#   --difficulty 는 hubs/model_difficulty.tsv 의 칸으로 맨 앞 모델·effort 를 바꿈(올림이 맞으면 올림이 우선)
#   모델 칸의 "<에이전트>/<모델>"(예 codex/sol)은 Claude 밖 에이전트. 접두 없으면 claude. --agent 는 맨 앞 모델의 에이전트
#   --args 는 Claude 면 "--model M --effort E", 밖이면 "--agent A --model M [--effort E]"(effort 칸 "-" 면 생략)
#   예: model_for.sh build --args --difficulty hard · model_for.sh build --args --size large · model_for.sh review --args --author claude-sonnet-5-5
# 환경: LRM_MODELS 표 경로, LRM_MODEL_DIFFICULTY 난이도 표 경로
# 종료 코드: 0 출력함, 2 인자·표 오류, 3 다음 모델 없음
set -euo pipefail
SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
TABLE="${LRM_MODELS:-$(cd "$(dirname "$SRC")" && pwd -P)/../models.tsv}"
DIFF_TABLE="${LRM_MODEL_DIFFICULTY:-$(cd "$(dirname "$SRC")" && pwd -P)/../model_difficulty.tsv}"
die() { echo "오류: $1" >&2; exit "${2:-2}"; }
case "${1:-}" in ''|-h|--help) sed -n 2,13p "$SRC"; exit 0 ;; esac
[ -f "$TABLE" ] || die "표 없음 $TABLE — LRM_MODELS 확인"
row_of() { awk -F'\t' -v s="$1" '!/^#/ && $1==s {print; exit}' "$TABLE"; }
if [ "$1" = --list ]; then awk -F'\t' 'BEGIN {print "역할\t모델 순서\teffort\t올림"} !/^#/ && NF {print $1 "\t" $2 "\t" $3 "\t" $4}' "$TABLE"; exit 0; fi

ROLE="$1"; shift
MODE=model CUR="" SIZE="" FAILS=0 REASON="" AUTHOR="" DIFF=normal
while [ $# -gt 0 ]; do
  case "$1" in
    --all) MODE=all; shift ;;
    --effort) MODE=effort; shift ;;
    --args) MODE=args; shift ;;
    --agent) MODE=agent; shift ;;
    --next|--size|--fails|--reason|--author|--difficulty) [ $# -ge 2 ] || die "$1 뒤에 값 필요 — --help 참고"
      case "$1" in --next) MODE=next CUR="$2";; --size) SIZE="$2";; --fails) FAILS="$2";; --reason) REASON="$2";; --author) AUTHOR="$2";; --difficulty) DIFF="$2";; esac; shift 2 ;;
    *) die "알 수 없는 인자 $1 — --help 참고" ;;
  esac
done
case "$SIZE" in ''|small|normal|large) ;; *) die "--size 값 오류 $SIZE — small|normal|large(board-size 판정)" ;; esac
case "$DIFF" in easy|normal|hard) ;; *) die "--difficulty 값 오류 $DIFF — easy|normal|hard($DIFF_TABLE 머리 기준)" ;; esac
[[ "$FAILS" =~ ^[0-9]+$ ]] || die "--fails 값 오류 $FAILS — 0 이상 정수"

row=$(row_of "$ROLE")
[ -n "$row" ] || die "역할 '$ROLE' 없음 — $TABLE 의 첫 칸 확인(전체: model_for.sh --list)"
IFS=$'\t' read -r _ models effort up _ <<<"$row"

# 올림: 조건 하나라도 맞으면 대상 역할 줄로 바꿈. 한 단계만(대상 줄의 올림 칸은 보지 않음)
if [ -n "${up:-}" ] && [ "$up" != - ]; then
  target="${up%%:*}" hit=""
  IFS=, read -ra conds <<<"${up#*:}"
  for c in "${conds[@]}"; do
    case "$c" in
      size=*) if [ "$SIZE" = "${c#size=}" ]; then hit="$c"; fi ;;
      fails=*) if [ "$FAILS" -ge "${c#fails=}" ]; then hit="$c"; fi ;;
      reason) if [ -n "$REASON" ]; then hit="사유: $REASON"; fi ;;
      *) die "올림 조건 '$c' 모름 — $TABLE 의 $ROLE 줄 확인(size=·fails=·reason)" ;;
    esac
    [ -z "$hit" ] || break
  done
  if [ -n "$hit" ]; then
    row=$(row_of "$target")
    [ -n "$row" ] || die "올림 역할 '$target' 없음 — $TABLE 확인"
    echo "올림: $ROLE → $target ($hit)" >&2
    IFS=$'\t' read -r _ models effort _ _ <<<"$row"
  fi
fi

# 난이도: 올림이 없을 때만. 칸 "-" 나 줄 없음은 역할 줄 그대로
if [ -z "${hit:-}" ] && [ "$DIFF" != normal ]; then
  [ -f "$DIFF_TABLE" ] || die "난이도 표 없음 $DIFF_TABLE — LRM_MODEL_DIFFICULTY 확인"
  col=4; [ "$DIFF" = easy ] && col=2
  cell=$(awk -F'\t' -v s="$ROLE" -v c="$col" '!/^#/ && $1==s {print $c; exit}' "$DIFF_TABLE")
  if [ -n "$cell" ] && [ "$cell" != - ]; then
    dm="${cell%%:*}" de="${cell#*:}"
    [ "$dm" != "$cell" ] && [ -n "$dm" ] || die "난이도 칸 오류 '$cell' — $DIFF_TABLE 의 $ROLE 줄을 모델:effort 로"
    rest="" ; IFS=, read -ra ms <<<"$models"
    for m in "${ms[@]}"; do [ "$m" = "$dm" ] || rest="${rest:+$rest,}$m"; done
    models="$dm${rest:+,$rest}" effort="$de"
  fi
fi

# 계열 = claude- 접두와 끝 버전 숫자를 뗀 이름(claude-opus-5-5 → opus). 작성자와 같은 계열은 독립 리뷰가 아님
family() { local x="${1#claude-}"; while [[ "$x" =~ ^(.*)-[0-9.]+$ ]]; do x="${BASH_REMATCH[1]}"; done; echo "$x"; }
if [ -n "$AUTHOR" ]; then
  a=$(family "$AUTHOR") kept=""
  IFS=, read -ra ms <<<"$models"
  for m in "${ms[@]}"; do [ "$(family "$m")" = "$a" ] || kept="${kept:+$kept,}$m"; done
  [ -n "$kept" ] || die "'$AUTHOR' 와 다른 계열 모델이 $ROLE 줄에 없음 — $TABLE 에 다른 계열 추가" 3
  models="$kept"
fi

first="${models%%,*}" agent=claude bare="$first"
case "$first" in */*) agent="${first%%/*}" bare="${first#*/}" ;; esac
need_effort() {
  case "${effort:-}" in low|medium|high|xhigh|max) ;;
    -) [ "$agent" != claude ] || die "역할 '$ROLE' 의 effort 칸 '-' 는 Claude 밖 에이전트만 — $TABLE 3칸에 low|medium|high|xhigh|max" ;;
    *) die "역할 '$ROLE' 의 effort 칸 오류 '${effort:-}' — $TABLE 3칸에 low|medium|high|xhigh|max" ;; esac
}
case "$MODE" in
  model) echo "${models%%,*}" ;;
  all) echo "$models" ;;
  effort) need_effort; echo "$effort" ;;
  agent) echo "$agent" ;;
  args) need_effort
    if [ "$agent" = claude ]; then echo "--model $first --effort $effort"
    else echo "--agent $agent --model $bare${effort:+$([ "$effort" = - ] || echo " --effort $effort")}"; fi ;;
  next)
    IFS=, read -ra ms <<<"$models"
    for i in "${!ms[@]}"; do
      if [ "${ms[$i]}" = "$CUR" ] && [ $((i+1)) -lt ${#ms[@]} ]; then echo "${ms[$((i+1))]}"; exit 0; fi
    done
    die "'$CUR' 다음 모델 없음 — 한도 풀릴 때까지 대기" 3 ;;
esac
