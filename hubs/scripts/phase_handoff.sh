#!/bin/bash
# 기능 코디네이터 단계 전환 재시작: 지금 상태를 HANDOFF.md·작업판 카드에 적고 새 문맥 코디네이터로 넘김(12-09 문맥 줄이기).
# 왜: 기능 코디네이터 339개 중 154개가 압축, 호출당 평균 문맥 19만 토큰. 단계가 바뀌면 앞 단계 대화는 다시 읽을 필요가 없음.
# 단계·남은 카드·PR·작업자 id 는 스크립트가 모으고, 결정·다음 할 일만 코디네이터가 넘김.
# 새 세션은 run-use 로 같은 Run 을 이어받아 작업자 보고(worker_done)가 새 터미널에 닿음(옛 term id 로 간 우편 소실 사고 방지).
set -eu
SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
HERE=$(cd "$(dirname "$SRC")" && pwd -P)
usage() {
  cat <<'E'
사용: phase_handoff.sh --epic <기능 카드> --next "<다음 할 일>" [--decisions "<정한 것과 이유>"] [--terminal <지금 터미널>] [--dry-run]
  board-stage 로 단계를 옮긴 직후 실행. 지금 터미널은 새 세션이 준비된 뒤 닫힘(이 명령이 마지막 행동).
  모으는 것: 단계(board-stage --json), 열린 하위 카드(bd), 기능 브랜치 PR(gh), Run·작업자(orca orchestration).
  --dry-run  HANDOFF.md 내용만 출력, 쓰거나 재시작하지 않음
출력: 새 터미널 핸들 한 줄. 종료 코드: 0 성공, 1 재시작 실패(옛 세션 유지), 2 인자·카드 오류
환경: BOARD_DIR(기본 ~/orca/board) · LRM_RESTART_HUB(기본 같은 폴더 restart_hub.sh)
예: phase_handoff.sh --epic lrm-spn --next "verify: 확인 방법 실행·녹화" --decisions "선물 수량 상한 99(쉬움, 추천안)"
E
}
EPIC="" NEXT="" DEC="" OLD="${ORCA_TERMINAL_HANDLE:-}" DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --epic) EPIC=${2:-}; shift 2 ;;
    --next) NEXT=${2:-}; shift 2 ;;
    --decisions) DEC=${2:-}; shift 2 ;;
    --terminal) OLD=${2:-}; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    *) echo "오류: 모르는 인자 $1 — --help 참고" >&2; exit 2 ;;
  esac
done
[ -n "$EPIC" ] && [ -n "$NEXT" ] || { usage >&2; exit 2; }
BOARD="${BOARD_DIR:-$HOME/orca/board}"
EJ=$(cd "$BOARD" && bd show "$EPIC" --json 2>/dev/null | jq -c 'if type=="array" then .[0] else . end') || EJ=""
SLUG=$(printf '%s' "$EJ" | jq -r '(.labels // [])[] | select(startswith("feature:")) | sub("^feature:";"")' 2>/dev/null | head -1)
[ -n "$SLUG" ] || { echo "오류: $EPIC 에 feature:<이름> label 없음 — 기능 카드 id 확인(bd list -t epic)" >&2; exit 2; }
HUBDIR="coord-feat-$SLUG-hub"; HUB="${HUB_ROOT:-$HOME/orca/workspaces/LoveRevolutionMaker}/$HUBDIR"
STAGE=$("$BOARD/bin/board-stage" "$EPIC" --json 2>/dev/null | jq -r '.stage // ""') || STAGE=""
CARDS=$(cd "$BOARD" && bd list --parent "$EPIC" --json --limit 0 2>/dev/null | jq -r '.[] | select(.status!="closed") | "- \(.id) [\(.status)] \(.title)"') || CARDS=""
BRANCH=$(git -C "$HUB" branch --show-current 2>/dev/null || true)
PRS=$( [ -n "$BRANCH" ] && gh pr list --head "$BRANCH" --state open --json number,url,isDraft -q '.[] | "- #\(.number) \(.url)\(if .isDraft then " (draft)" else "" end)"' -R "$(git -C "$HUB" remote get-url origin 2>/dev/null)" 2>/dev/null || true)
# Run 은 호출한 세션 기준(다른 세션 대신 조회 불가) — 코디네이터 자신이 실행해야 함
RUN=$(orca orchestration run-current --json 2>/dev/null | jq -r '.result.runId // empty') || RUN=""
WORKERS=$( [ -n "$RUN" ] && orca orchestration worker-list --run "$RUN" --terminal-state active --json 2>/dev/null | jq -r '.. | objects | select(.dispatchId? and .taskId?) | "- \(.taskId) \(.dispatchId)"' | sort -u || true)
DOC="# 인계 ($(date '+%m-%d %H:%M'), 단계 전환 재시작)
- 기능 카드: $EPIC · 단계: ${STAGE:-확인 못 함} · 브랜치: ${BRANCH:-확인 못 함}
- Run: ${RUN:-없음}${RUN:+ (새 세션 첫 명령: orca orchestration run-use --id $RUN — 작업자 보고를 이 세션으로 받음)}
## 다음 할 일
$NEXT
## 정한 것
${DEC:-없음}
## 열린 카드
${CARDS:-없음}
## 열린 PR
${PRS:-없음}
## 일하는 작업자(task dispatch)
${WORKERS:-없음}"
if [ "$DRY" = 1 ]; then printf '%s\n' "$DOC"; exit 0; fi
[ -n "$OLD" ] || { echo "오류: 지금 터미널을 모름 — --terminal <term_…> 로 지정" >&2; exit 2; }
printf '%s\n' "$DOC" > "$HUB/HANDOFF.md"
(cd "$BOARD" && bd comments add "$EPIC" "단계 전환 인계 — 다음: $NEXT" >/dev/null 2>&1) || echo "경고: 카드 댓글 실패 — HANDOFF.md 는 씀" >&2
exec env ${RUN:+LRM_HUB_RUN=$RUN} bash "${LRM_RESTART_HUB:-$HERE/restart_hub.sh}" "$OLD" "$HUBDIR" "feat-$SLUG"
