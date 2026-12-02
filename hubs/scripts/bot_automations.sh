#!/usr/bin/env bash
# 봇 예약 실행 등록. 목록은 hubs/bot_automations.tsv 한 곳. 같은 이름이 이미 있으면 건너뜀(반복 실행 안전)
# 표 5·6칸(선택): precheck 명령·제한 초. precheck 가 0 아닌 값으로 끝나면 에이전트 실행 없음(셸만 도는 작업)
# 사용: bot_automations.sh [--dry-run|--apply] [--bot 통합] [--table 경로]   기본 --dry-run(명령만 출력)
# 환경: LRM_ORCA orca 실행 파일 · LRM_BOT_AUTOMATIONS 표 경로
# 종료 코드: 0 성공, 1 등록 실패 1건 이상, 2 인자·표 오류
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
MODE=dry BOT=통합 TABLE="${LRM_BOT_AUTOMATIONS:-$HERE/../bot_automations.tsv}"
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) MODE=dry; shift ;;
    --apply) MODE=apply; shift ;;
    --bot) BOT="${2:?--bot 값 필요}"; shift 2 ;;
    --table) TABLE="${2:?--table 값 필요}"; shift 2 ;;
    -h|--help) sed -n 2,5p "$0"; exit 0 ;;
    *) echo "오류: 알 수 없는 인자 $1 — --help 참고" >&2; exit 2 ;;
  esac
done
[ -f "$TABLE" ] || { echo "오류: 표 없음 $TABLE — 경로 확인" >&2; exit 2; }
ORCA="${LRM_ORCA:-orca}"
existing=""
if [ "$MODE" = apply ]; then
  existing=$("$ORCA" automations list --json 2>/dev/null | python3 -c 'import json,sys
for a in json.load(sys.stdin).get("result",{}).get("automations",[]): print(a.get("name",""))') \
    || { echo "오류: orca automations list 실패 — orca 실행 확인" >&2; exit 1; }
fi
fail=0
while IFS=$'\t' read -r name trig at prompt pre pre_to; do
  case "$name" in ''|'#'*) continue ;; esac
  [ -n "${prompt:-}" ] || { echo "오류: 칸 부족 '$name' — 4칸(이름·주기·시각·할 일)" >&2; exit 2; }
  case "$trig" in
    on:*) when=(--on "${trig#on:}") ;;  # GitHub 이벤트
    *) when=(--trigger "$trig"); [ "$at" = - ] || when+=(--time "$at") ;;
  esac
  args=(automations create --name "$name" --bot "$BOT" "${when[@]}" --runs-in chat --results-to chat --prompt "$prompt" --json)
  if [ -n "${pre:-}" ] && [ "$pre" != - ]; then
    args+=(--precheck "$pre"); [ -z "${pre_to:-}" ] || args+=(--precheck-timeout "$pre_to")
  fi
  if [ "$MODE" = dry ]; then
    printf "[dry-run] %s\t%s --name '%s' --bot %s %s --runs-in chat --results-to chat --prompt …%s\n" "$name" "$ORCA automations create" "$name" "$BOT" "${when[0]} '${when[1]}'${when[2]:+ ${when[2]} ${when[3]}}" "${pre:+ --precheck …}"
    continue
  fi
  if grep -qxF "$name" <<<"$existing"; then echo "건너뜀(이미 있음) $name"; continue; fi
  if "$ORCA" "${args[@]}" >/dev/null; then echo "등록 $name"; else echo "실패 $name" >&2; fail=1; fi
done < "$TABLE"
exit $fail
