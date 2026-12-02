#!/usr/bin/env bash
# 단계 → 모델 출력. 표는 hubs/models.tsv 한 곳
# 사용: model_for.sh <단계> [--all|--next <현재 모델>]   기본은 첫 모델, --all 은 쉼표 순서 전체, --next 는 한도 걸린 모델 다음
# 환경: LRM_MODELS 표 경로
# 종료 코드: 0 출력함, 2 인자·표 오류, 3 다음 모델 없음
set -euo pipefail
SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
TABLE="${LRM_MODELS:-$(cd "$(dirname "$SRC")" && pwd -P)/../models.tsv}"
case "${1:-}" in ''|-h|--help) sed -n 2,5p "$SRC"; exit 0 ;; esac
[ -f "$TABLE" ] || { echo "오류: 표 없음 $TABLE — LRM_MODELS 확인" >&2; exit 2; }
row=$(awk -F'\t' -v s="$1" '$1==s {print $2; exit}' "$TABLE")
[ -n "$row" ] || { echo "오류: 단계 '$1' 없음 — $TABLE 의 첫 칸 확인" >&2; exit 2; }
case "${2:-}" in
  '') echo "${row%%,*}" ;;
  --all) echo "$row" ;;
  --next)
    cur="${3:?--next 뒤에 현재 모델 필요}"; IFS=, read -ra ms <<<"$row"
    for i in "${!ms[@]}"; do
      if [ "${ms[$i]}" = "$cur" ] && [ $((i+1)) -lt ${#ms[@]} ]; then echo "${ms[$((i+1))]}"; exit 0; fi
    done
    echo "오류: '$cur' 다음 모델 없음 — 한도 풀릴 때까지 대기" >&2; exit 3 ;;
  *) echo "오류: 알 수 없는 인자 $2 — --help 참고" >&2; exit 2 ;;
esac
