#!/bin/bash
# 허브 코디네이터를 새 세션으로 재시작. 새 세션이 첫 출력을 낸 뒤에만 옛 세션(같은 허브 폴더의 다른 claude 코디네이터)을 정리함.
# 환경: LRM_HUB_RUN(이어받을 Run id) · HUB_ROOT(허브 상위 폴더), ROLE_FILE(역할 파일), COMMON_FILE(공통 규칙 파일, 빈 문자열이면 읽지 않음), READY_TIMEOUT(준비 대기 초, 기본 60)
# 기본값은 기존 허브용. 새 문서 허브는 HUB_ROOT=claude-config 워크스페이스 폴더, ROLE_FILE=$HUB/hubs/roles/role-doc-kit.txt, COMMON_FILE= 로 호출
set -eu
. "$(dirname "$0")/lib/py.sh"  # PY = 3.10 이상 python3 (launchd 짧은 PATH 의 3.9 방지)

SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
HERE=$(cd "$(dirname "$SRC")" && pwd -P)
DUPS="${HUB_DUPS_PY:-$HERE/hub_dups.py}"

usage() {
  cat <<'E'
사용: restart_hub.sh [--dry-run] [--wake] <옛 터미널> <허브 폴더명> <role 이름>
      restart_hub.sh --help

  새 코디네이터를 띄우고 첫 출력을 확인한 뒤, 옛 터미널과 같은 허브 폴더의 다른 claude 코디네이터를 닫는다.
  닫기 전에 각 터미널 마지막 화면을 ~/.config/lrm-hubs/hub-inbox/<slug>/ 에 보관한다(LRM_HUB_INBOX 로 변경).
  orchestration 워커(active·retained Dispatch)는 닫지 않는다. 새 세션이 준비되지 않으면 옛 세션을 그대로 둔다.
  --dry-run   띄우거나 닫지 않고 새로 띄울 명령 요약만 출력
  --wake      휴면 허브(hubs.tsv 의 #dormant 줄, resume_all.sh --list 로 확인)를 이번에만 띄움. 없으면 휴면 허브는 거부
출력: 새 터미널 핸들 한 줄(stdout)
종료 코드: 0 성공, 1 기동·준비 실패 또는 일부 정리 실패(옛 세션 유지), 2 인자·파일 오류, 3 휴면 허브 거부
예: restart_hub.sh term_abc123 coord-test-qa-hub test
E
}

DRY=0 WAKE=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --dry-run) DRY=1; shift ;;
    --wake) WAKE=1; shift ;;
    *) break ;;
  esac
done
[ $# -eq 3 ] || { usage >&2; exit 2; }
# 휴면 판정은 resume_all.sh 가 한 곳에서 소유. 폴더 coord-<slug>-hub 의 slug 가 표에 없으면(문서 허브 등) 휴면 아님
SLUG=$(printf '%s' "$2" | sed -n 's/^coord-\(.*\)-hub$/\1/p')
if [ "$WAKE" = 0 ] && [ -n "$SLUG" ]; then
  # 종료 코드 0 휴면, 1 활성, 2 표에 없는 허브(출력 없음). 그 밖이거나 2 인데 오류 출력이 있으면 판정 실패(표식 오타 등)라 경고만 내고 진행
  REASON=$(bash "$HERE/resume_all.sh" --is-dormant "$SLUG" 2>"${TMPDIR:-/tmp}/dormant-err.$$") && RC=0 || RC=$?  # set -e 아래서 비 0 종료도 판정 값으로 받음
  DERR=$(head -c 200 "${TMPDIR:-/tmp}/dormant-err.$$" 2>/dev/null | tr '\n' ' '); rm -f "${TMPDIR:-/tmp}/dormant-err.$$"
  if [ "$RC" = 0 ]; then
    echo "ERROR: 허브 $SLUG 는 휴면(${REASON:-사유 없음}) — 기능 팀으로 대체됨. 깨우려면 --wake 를 붙여 다시 실행" >&2
    exit 3
  elif [ "$RC" -gt 2 ] || { [ "$RC" = 2 ] && [ -n "$DERR" ]; }; then
    echo "경고: 휴면 판정 실패(종료 코드 $RC ${DERR}) — 휴면 여부를 모른 채 진행. hubs.tsv 의 #dormant 줄을 확인" >&2
  fi
fi
OLD="$1"; HUB="${HUB_ROOT:-$HOME/orca/workspaces/LoveRevolutionMaker}/$2"; ROLE="${ROLE_FILE:-$HOME/.config/lrm-hubs/roles/role-$3.txt}"
COMMON="${COMMON_FILE-$HOME/.claude/skills/orca-hub-create/references/common-rules.txt}"
[ -f "$HUB/HANDOFF.md" ] || { echo "ERROR: $HUB/HANDOFF.md 없음 — 인계 파일을 먼저 작성" >&2; exit 2; }
[ -f "$DUPS" ] || { echo "ERROR: hub_dups.py 없음: $DUPS — HUB_DUPS_PY 로 경로 지정" >&2; exit 2; }
if [ -n "$COMMON" ]; then ORDER="1) 역할 파일 $ROLE 2) 공통 규칙 $COMMON 3) 인계 $HUB/HANDOFF.md"; else ORDER="1) 역할 파일 $ROLE 2) 인계 $HUB/HANDOFF.md"; fi
# LRM_HUB_RUN: 이어받을 Run. 새 세션이 run-use 로 묶어야 작업자 보고가 새 터미널에 닿음(phase_handoff.sh 가 넘김)
RUNUSE=""; [ -n "${LRM_HUB_RUN:-}" ] && RUNUSE="먼저 orca orchestration run-use --id $LRM_HUB_RUN 를 실행해 작업자 보고를 이 세션으로 받는다. "
P="너는 이 허브의 코디네이터다(재시작). ${RUNUSE}순서: $ORDER 를 읽고 이어서 진행한다. 인계를 다 읽으면 사용자에게 묻거나 계획만 말하고 멈추지 말고, 인계의 '다음 할 일'부터 바로 진행한다. 승인이 필요한 일만 결정 카드로 묻는다. 다 읽으면 ~/.config/lrm-hubs/board_notify.py post --kind restart --source <허브> '재시작 완료' 한 줄로 작업판에 남긴다(메인 입력창에 보내지 않음)."

ROLE=coord; case "$2" in coord-feat-*) ROLE=feat-coord ;; esac  # 기능 허브는 feat-coord 줄(12-03)
MODEL="${LRM_HUB_MODEL:-$("$HERE/model_for.sh" "$ROLE")}"  # 역할별 표 hubs/models.tsv
EFFORT="${LRM_HUB_EFFORT:-$("$HERE/model_for.sh" "$ROLE" --effort)}"
if [ "$DRY" = 1 ]; then
  echo "새 세션: orca agent launch --agent claude --worktree path:$HUB --model $MODEL --effort $EFFORT --surface terminal"
  echo "준비 확인 뒤 정리 대상(옛 터미널 $OLD 포함, 워커 제외):"
  "$PY" "$DUPS" list --path "$HUB" || true
  exit 0
fi

# 옛 세션은 새 세션이 준비된 뒤에 닫음. 기동·준비가 실패하면 그대로 남김
NEW=$(orca agent launch --agent claude --worktree "path:$HUB" --model "$MODEL" --effort "$EFFORT" --surface terminal --prompt "$P" --json | jq -r 'first(.. | objects | .handle? // empty | select(startswith("term_")))')
[ -n "$NEW" ] || { echo "ERROR: 새 세션 핸들을 얻지 못함 — 옛 세션 유지. orca agent launch 출력 확인" >&2; exit 1; }
"$PY" "$DUPS" ready --handle "$NEW" --timeout "${READY_TIMEOUT:-60}" || { echo "ERROR: 새 세션 $NEW 첫 출력 확인 실패 — 옛 세션 유지. 새 세션 상태를 확인하고 필요하면 직접 닫기" >&2; exit 1; }
"$PY" "$DUPS" clean --path "$HUB" --keep "$NEW" --also "$OLD" >&2 || { echo "ERROR: 옛 세션 정리 일부 실패 — 위 출력 확인. 새 세션은 $NEW" >&2; echo "$NEW"; exit 1; }
echo "$NEW"
