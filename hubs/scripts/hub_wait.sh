#!/usr/bin/env bash
# 허브 이벤트 대기: 변화가 생기거나 상한 시간이 지날 때까지 셸에서 블록하고, 깨어날 때 바뀐 요약만 출력.
# 왜: 허브 턴의 28.7%가 판단 없는 폴링 턴(12-02 측정, 비용 11.4%). 폴링을 LLM 턴 밖 셸 루프로 옮김.
# 신호: 작업자 메시지(orca check --peek --wait 로 즉시 깨어남), 작업판 카드·단계·댓글, main_inbox(사용자 Slack 답), PR·CI.
#       판정은 hub_digest.py 가 함(직전 상태와 비교). 메시지는 --peek 로 엿보기만 하고 소비는 digest 가 함.
set -uo pipefail
usage() {
  cat <<'U'
사용: hub_wait.sh [--max-min N] [--every S] <hub_digest.py 인자...>
  --max-min N  상한 시간(분, 기본 30). 지나면 'timeout' 한 줄 출력 후 종료
  --every S    작업판·편지함·PR 확인 간격(초, 기본 60). 작업자 메시지는 간격 안에서도 바로 깨어남
  나머지 인자는 hub_digest.py 로 그대로 전달(--run R --terminal T --epic ID --pr N --repo O/R --box BOX)
예:  hub_wait.sh --run run_1c37 --terminal term_4414 --epic lrm-bovs --pr 1366 --repo O/R --box feat-x
     Bash run_in_background 로 실행하거나 Monitor 로 기다림. 종료 알림이 오면 출력만 읽고 판단.
출력: 변화 시 digest JSON 한 줄(종료 0) · 상한 도달 시 'timeout N분 변화 없음 HH:MM:SS'(종료 0)
종료 코드: 0 변화 또는 상한, 2 인자 오류(digest 오류 포함)
환경: HUB_WAIT_DIGEST digest 명령(기본 같은 폴더 hub_digest.py) · HUB_WAIT_ORCA orca 명령 · HUB_WAIT_MIN_GAP 최소 루프 간격 초(기본 10)
U
}
max_min=30 every=60 run="" term="" args=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --max-min) max_min=${2:-}; shift 2 ;;
    --every) every=${2:-}; shift 2 ;;
    --run) run=${2:-}; args+=("$1" "$run"); shift 2 ;;
    --terminal) term=${2:-}; args+=("$1" "$term"); shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done
case "$max_min$every" in *[!0-9]*|"") echo "오류: --max-min·--every 는 양의 정수. 예: --max-min 30 --every 60" >&2; exit 2 ;; esac
[ ${#args[@]} -gt 0 ] || { echo "오류: 볼 대상 없음 — hub_digest 인자(--run/--terminal·--epic·--pr·--box)를 줌" >&2; exit 2; }
HERE=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
read -r -a digest <<< "${HUB_WAIT_DIGEST:-python3 $HERE/hub_digest.py}"
read -r -a orca <<< "${HUB_WAIT_ORCA:-orca}"
min_gap=${HUB_WAIT_MIN_GAP:-10}
deadline=$(( $(date +%s) + max_min * 60 ))
while :; do
  start=$(date +%s)
  left=$(( deadline - start )); [ "$left" -le 0 ] && break
  out=$("${digest[@]}" "${args[@]}"); rc=$?
  [ "$rc" -ne 0 ] && { printf '%s\n' "$out"; exit 2; }
  case "$out" in unchanged*) ;; *) printf '%s\n' "$out"; exit 0 ;; esac
  wait_s=$every; [ "$wait_s" -gt "$left" ] && wait_s=$left
  if [ -n "$run" ] && [ -n "$term" ]; then
    # 메시지가 오면 즉시 반환. 엿보기만 하므로 소비는 다음 digest 가 함
    "${orca[@]}" orchestration check --run "$run" --terminal "$term" --peek --wait --timeout-ms $((wait_s * 1000)) >/dev/null 2>&1
  else
    sleep "$wait_s"
  fi
  # 대기 명령이 바로 끝나도(오류·남은 메시지) 빈 루프가 돌지 않게
  spent=$(( $(date +%s) - start )); [ "$spent" -lt "$min_gap" ] && sleep $(( min_gap - spent ))
done
echo "timeout ${max_min}분 변화 없음 $(date +%H:%M:%S)"
