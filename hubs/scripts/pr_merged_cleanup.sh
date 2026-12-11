#!/bin/bash
# PR 병합 시 그 기능의 작업 공간·카드 정리를 한 번에 실행. 기본은 --dry-run(실행할 일만 출력), 실제 정리는 --apply 로만.
# 판정·보관·삭제는 ws_gc.sh(--merged-ref), 허브 종료·epic 닫기는 feature_close.sh 에 맡김. 절차는 hubs/docs/ws-gc.md 「PR 병합 즉시 정리」.
set -uo pipefail
export PATH="$PATH:/Applications/Orca.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin"

SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
HERE=$(cd "$(dirname "$SRC")" && pwd -P)
. "$HERE/lib/hub_name.sh"

# ── 설정(값은 이 블록 한 곳. 환경 변수로 덮어씀) ──────────────────────────────────────────────
CFG_WS_ROOT="${WS_GC_ROOT:-$HOME/orca/workspaces}"                 # <루트>/<저장소 이름>/<작업 공간>
CFG_REPO_ROOT="${LRM_REPO_ROOT:-$HOME/orca}"                       # <루트>/<저장소 이름> = 본체 체크아웃(fetch 용)
CFG_BOARD="${LRM_BOARD:-$HOME/orca/board}"
CFG_GC="${LRM_WS_GC:-$HERE/ws_gc.sh}"
CFG_FEATURE_CLOSE="${LRM_FEATURE_CLOSE:-$HERE/feature_close.sh}"
CFG_DONE="${LRM_PR_CLEANUP_DONE:-$HOME/.config/lrm-hubs/pr_merged_cleanup.tsv}"  # 처리한 PR 기록(같은 PR 1회: gh-watch·Orca bot 중복 방지)
CFG_NOTIFY="${WS_GC_NOTIFY:-$HOME/.config/lrm-hubs/slack_notify.sh}"
CFG_REPORT="${LRM_HUB_REPORT:-$HERE/hub_report.py}"               # 카드 항목 알림(승인 인용 없는 병합)
CFG_HUB_PREFIX="coord-"

usage() {
  cat <<'EOF'
사용: pr_merged_cleanup.sh <owner/repo#번호> [--dry-run | --apply] [--force] [--json] [--quiet]
병합된 PR 하나에 속한 작업 공간과 작업판 카드를 정리함. 기본은 --dry-run(아무것도 바꾸지 않음).

대상:
  작업 공간  <WS_GC_ROOT>/<저장소 이름>/ 아래 Orca 작업 공간 중 HEAD 가 PR 병합 커밋의 조상인 곳(통합 브랜치 공간·카드 작업 공간),
             그 기능의 코디네이터 허브(coord-*). 판정은 ws_gc.sh --path <곳> --merged-ref <병합 커밋>:
             미push 커밋·서브모듈 변경·Unity 열림·일하는 워커가 있으면 보존, 창만 붙은 곳은 창을 닫고 보관 뒤 삭제
  카드       PR 브랜치를 label branch:<브랜치> 로 가진 기능 카드(epic)와 그 하위 카드 중 branch: 가 병합 커밋에 포함된 카드
순서(--apply):
  1 저장소 본체 git fetch origin(병합 커밋을 로컬에 받음)
  2 포함된 하위 카드 bd close(사유: PR 병합에 포함)
  3 feature_close.sh --slug <기능> --yes: 작업자 반납·하위 정리·허브 창 닫기·마무리 보고·epic 닫기·허브 마무리 목록 등록
  4 남은 작업 공간마다 ws_gc.sh --path <곳> --merged-ref <병합 커밋> --apply(허브는 마무리 목록에 올라 있어 바로 보관 뒤 삭제)
  5 처리 기록 한 줄(<시각>\t<PR>\t<결과>) + Slack progress 한 줄 + 승인 인용 없는 병합 알림(카드 항목, 없으면 Slack)
같은 PR 은 처리 기록이 있으면 건너뜀(--force 로 다시 실행). 동시에 두 번 불려도 한쪽만 실행(PR 별 잠금).
사용자 확인이 필요한 단계는 없음. feature_close 의 점검 결과(남은 카드·미병합 브랜치)는 Slack 요약에 남김.

옵션:
  --dry-run  (기본) 대상·단계만 출력
  --apply    실제 실행
  --force    처리 기록이 있어도 다시 실행
  --json     결과를 JSON 한 줄로 출력
  --quiet    화면 출력 생략(gh-watch 호출용)
환경: WS_GC_ROOT·LRM_REPO_ROOT·LRM_BOARD·LRM_WS_GC·LRM_FEATURE_CLOSE·LRM_PR_CLEANUP_DONE·WS_GC_NOTIFY
종료 코드: 0 완료(또는 이미 처리함), 1 단계 일부 실패, 2 인자 오류, 3 환경 오류(gh·orca·jq·git 없음, PR 조회 실패), 4 PR 이 병합되지 않음
예:
  pr_merged_cleanup.sh Basakansoft/LoveRevolutionMaker#912
  pr_merged_cleanup.sh Basakansoft/LoveRevolutionMaker#912 --apply
EOF
}
die() { echo "$1" >&2; exit "${2:-2}"; }

REF="" APPLY=0 FORCE=0 JSON=0 QUIET=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --dry-run) APPLY=0; shift ;;
    --apply) APPLY=1; shift ;;
    --force) FORCE=1; shift ;;
    --json) JSON=1; shift ;;
    --quiet) QUIET=1; shift ;;
    -*) die "알 수 없는 인자: $1 — --help 참고" ;;
    *) [ -z "$REF" ] || die "PR 은 하나만 — 받은 값: $REF, $1"; REF="$1"; shift ;;
  esac
done
[[ "$REF" =~ ^([A-Za-z0-9_.-]+/([A-Za-z0-9_.-]+))#([0-9]+)$ ]] || die "PR 형식은 owner/repo#번호 — 받은 값: ${REF:-없음}"
REPO="${BASH_REMATCH[1]}" NAME="${BASH_REMATCH[2]}" NUM="${BASH_REMATCH[3]}"
for c in gh orca jq git; do command -v "$c" >/dev/null 2>&1 || die "$c 없음 — 설치하거나 PATH 확인. 아무것도 바꾸지 않음" 3; done

STEPS="[]" FAIL=0
say() { [ "$QUIET" = 1 ] || [ "$JSON" = 1 ] || printf '%s\n' "$1"; }
step() { STEPS=$(jq -c --arg n "$1" --arg s "$2" --arg m "$3" '. + [{step:$n, status:$s, message:$m}]' <<<"$STEPS"); say "단계 $1: $2 — $3"; }
emit() { # 상태 종료코드
  if [ "$JSON" = 1 ]; then
    jq -nc --arg s "$1" --arg pr "$REF" --arg b "${HEAD_BR:-}" --arg m "${MERGE_SHA:-}" --arg slug "${SLUG:-}" --argjson st "$STEPS" \
      '{status:$s, pr:$pr, branch:$b, merge_commit:$m, feature:$slug, steps:$st}'
  else say "결과: $1"; fi
  exit "$2"
}

# 같은 PR 1회: 기록 확인과 실행을 PR 별 잠금(mkdir 원자적) 안에서. 죽은 잠금은 pid 로 회수
if [ "$APPLY" = 1 ]; then
  mkdir -p "$(dirname "$CFG_DONE")" || die "기록 폴더 생성 실패: $(dirname "$CFG_DONE")" 3
  LOCK="$CFG_DONE.$(printf '%s' "$REF" | tr '/#' '__').lock"
  if ! mkdir "$LOCK" 2>/dev/null; then
    owner=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null; then step lock skipped "같은 PR 을 다른 실행(pid $owner)이 처리 중"; emit busy 0; fi
    rm -rf -- "${LOCK:?}"; mkdir "$LOCK" 2>/dev/null || { step lock skipped "잠금 경합"; emit busy 0; }
  fi
  echo $$ > "$LOCK/pid"; trap 'rm -rf -- "${LOCK:?}"' EXIT
  if [ "$FORCE" = 0 ] && [ -f "$CFG_DONE" ] && awk -F'\t' -v r="$REF" '$2 == r { f = 1 } END { exit !f }' "$CFG_DONE"; then
    step record skipped "이미 처리한 PR($CFG_DONE). 다시 하려면 --force"; emit done_before 0
  fi
fi

PRJ=$(gh pr view "$NUM" -R "$REPO" --json state,headRefName,mergeCommit,url 2>/dev/null) || die "gh pr view $NUM -R $REPO 실패 — 로그인·네트워크 확인" 3
[ "$(jq -r .state <<<"$PRJ")" = MERGED ] || { step pr skipped "PR 이 병합 상태가 아님($(jq -r .state <<<"$PRJ"))"; emit not_merged 4; }
HEAD_BR=$(jq -r .headRefName <<<"$PRJ") MERGE_SHA=$(jq -r '.mergeCommit.oid // empty' <<<"$PRJ") URL=$(jq -r .url <<<"$PRJ")
[ -n "$MERGE_SHA" ] || die "병합 커밋을 못 읽음 — gh pr view $NUM -R $REPO --json mergeCommit 확인" 3
step pr ok "#$NUM $HEAD_BR 병합(${MERGE_SHA:0:10})"

# 1 병합 커밋 받기. 본체가 없으면 작업 공간 하나에서 fetch(같은 저장소 객체 공유)
WS_DIR="$CFG_WS_ROOT/$NAME"; MAIN="$CFG_REPO_ROOT/$NAME"
[ -d "$MAIN/.git" ] || MAIN=$(find "$WS_DIR" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | head -1)
[ -n "$MAIN" ] && [ -d "$MAIN" ] || die "저장소 $NAME 의 체크아웃 없음($CFG_REPO_ROOT/$NAME, $WS_DIR) — LRM_REPO_ROOT·WS_GC_ROOT 확인" 3
git -C "$MAIN" fetch -q origin 2>/dev/null || step fetch failed "git fetch origin 실패 — 기존 원격 ref 로 판정"
git -C "$MAIN" cat-file -e "$MERGE_SHA^{commit}" 2>/dev/null || die "병합 커밋 ${MERGE_SHA:0:10} 이 로컬에 없음 — git -C $MAIN fetch origin 확인" 3
# 1-1 승인 인용: 병합 커밋 메시지나 PR 댓글에 없으면 알림(12-11 항목 629: 훅을 거치지 않은 병합 #1723·#1687 사후 발견용)
QUOTED=1  # 1 있음·0 없음·2 조회 실패(알림 안 보냄: 거짓 경보 방지)
if ! git -C "$MAIN" log -1 --format=%B "$MERGE_SHA" 2>/dev/null | grep -q "승인 인용"; then
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1])
try:
    import hook_stats
except Exception:
    sys.exit(2)
sys.exit(0 if hook_stats.quoted(sys.argv[2], sys.argv[3], "") else 1)' "$HERE" "$REPO" "$NUM" 2>/dev/null; rc=$?
  [ "$rc" = 0 ] || QUOTED=$([ "$rc" = 1 ] && echo 0 || echo 2)
  # quoted() 는 조회 실패도 False 라, 없음으로 나왔을 때 댓글 조회가 되는지 따로 확인
  [ "$QUOTED" != 0 ] || gh pr view "$NUM" -R "$REPO" --json comments >/dev/null 2>&1 || QUOTED=2
fi
case "$QUOTED" in 1) step quote ok "승인 인용 있음" ;; 0) step quote missing "병합 글·PR 댓글에 승인 인용 없음" ;;
  *) step quote unknown "PR 댓글 조회 실패 — 승인 인용 판정 못 함(알림 없음)" ;; esac
included() { git -C "$MAIN" rev-parse -q --verify "$1^{commit}" >/dev/null 2>&1 && git -C "$MAIN" merge-base --is-ancestor "$1" "$MERGE_SHA" 2>/dev/null; }

# 2 카드: PR 브랜치를 label 로 가진 기능 카드 → slug(label feature:)·하위 카드
SLUG="" EPIC=""
if command -v bd >/dev/null 2>&1 && [ -d "$CFG_BOARD" ]; then
  CARDS=$(cd "$CFG_BOARD" && bd list --all -l "branch:$HEAD_BR" --json 2>/dev/null) || CARDS="[]"
  EPIC=$(jq -r '[.[]? | select(.issue_type == "epic")][0].id // empty' <<<"$CARDS")
  SLUG=$(jq -r '[.[]? | (.labels // [])[] | select(startswith("feature:")) | sub("^feature:"; "")][0] // empty' <<<"$CARDS")
fi
if [ -n "$EPIC" ]; then
  KIDS=$(cd "$CFG_BOARD" && bd list --all --parent "$EPIC" --json 2>/dev/null) || KIDS="[]"
  while IFS=$'\t' read -r id br; do
    [ -n "$id" ] || continue
    if [ -z "$br" ] || ! included "$br"; then step card kept "$id: branch:${br:-없음} 이 병합에 포함 안 됨 — 그대로 둠"; continue; fi
    if [ "$APPLY" = 0 ]; then step card planned "bd close $id (branch $br 포함)"; continue; fi
    (cd "$CFG_BOARD" && bd close "$id" --reason "PR #$NUM 병합에 포함(pr_merged_cleanup)" >/dev/null 2>&1) && step card ok "닫음: $id" || { step card failed "bd close $id 실패"; FAIL=1; }
  done < <(jq -r '.[]? | select(.status != "closed") | [.id, ([(.labels // [])[] | select(startswith("branch:")) | sub("^branch:"; "")][-1] // "")] | @tsv' <<<"$KIDS")
else
  step card skipped "label branch:$HEAD_BR 인 기능 카드 없음 — 작업 공간만 정리"
fi

# 3 기능 코디네이터 종료(feature_close 의 기존 절차)
if [ -n "$SLUG" ]; then
  if [ "$APPLY" = 1 ]; then o=$(bash "$CFG_FEATURE_CLOSE" --slug "$SLUG" --yes --json 2>&1); rc=$?
  else o=$(bash "$CFG_FEATURE_CLOSE" --slug "$SLUG" --yes --dry-run --json 2>&1); rc=$?; fi
  m=$(tail -1 <<<"$o" | jq -r '"\(.status) 남은 카드 \(.open_cards | length)·미병합 브랜치 \(.unmerged_branches | length)"' 2>/dev/null) || m=$(tail -1 <<<"$o")
  if [ "$rc" = 0 ]; then step feature "$([ "$APPLY" = 1 ] && echo ok || echo planned)" "feature_close --slug $SLUG: $m"
  else step feature failed "feature_close --slug $SLUG 종료 $rc: $m"; FAIL=1; fi
else
  step feature skipped "기능 slug 없음 — 허브 종료 생략"
fi

# 4 작업 공간: 이 PR 이 들여온 커밋에 HEAD 가 있는 곳(병합 커밋의 조상이고 병합 전 기준 브랜치(첫 부모)의 조상은 아님) + 그 기능 허브.
# 첫 부모 제외가 없으면 dev 에서 막 갈라진 모든 작업 공간이 "병합 커밋의 조상"으로 잡힘(12-02 실측 #1494: 허브 20여 곳)
WL=$(orca worktree list --limit 1000 --json 2>/dev/null) && jq -e .ok <<<"$WL" >/dev/null 2>&1 || die "orca worktree list 실패 — Orca 실행 여부 확인. 작업 공간 정리 안 함" 3
N_DEL=0 N_KEEP=0 HUB_DIR=""
BASE_SHA=$(git -C "$MAIN" rev-parse -q --verify "$MERGE_SHA^1" 2>/dev/null)
[ -z "$SLUG" ] || HUB_DIR=$(hub_name "$SLUG")
while IFS= read -r p; do
  [ -d "$p" ] || continue
  h=$(git -C "$p" rev-parse -q --verify HEAD 2>/dev/null) || continue
  if [ -z "$HUB_DIR" ] || [ "$(basename "$p")" != "$HUB_DIR" ]; then
    git -C "$p" merge-base --is-ancestor "$h" "$MERGE_SHA" 2>/dev/null || continue
    [ -z "$BASE_SHA" ] || ! git -C "$p" merge-base --is-ancestor "$h" "$BASE_SHA" 2>/dev/null || continue
    case "$(basename "$p")" in "$CFG_HUB_PREFIX"*) continue ;; esac  # 다른 기능 허브는 손대지 않음(허브는 위 기능 허브만)
  fi
  args=(--path "$p" --merged-ref "$MERGE_SHA" --json --no-slack)
  [ "$APPLY" = 1 ] && args+=(--apply)
  j=$(bash "$CFG_GC" "${args[@]}" 2>/dev/null | sed -n '/^{/,$p'); rc=$?
  r=$(jq -r '.items[0] | "\(.verdict) \(.reason) \(.detail)"' <<<"$j" 2>/dev/null); r="${r:-ws_gc 결과 없음(종료 $rc)}"
  case "$r" in deleted*|candidate*) N_DEL=$((N_DEL + 1)); step ws "$([ "$APPLY" = 1 ] && echo ok || echo planned)" "${p#"$CFG_WS_ROOT"/}: $r" ;;
    failed*) FAIL=1; step ws failed "${p#"$CFG_WS_ROOT"/}: $r" ;;
    *) N_KEEP=$((N_KEEP + 1)); step ws kept "${p#"$CFG_WS_ROOT"/}: $r" ;; esac
done < <(jq -r --arg d "$WS_DIR/" '.result.worktrees[] | select((.isMainWorktree | not) and (.path | startswith($d))) | .path' <<<"$WL")

[ "$APPLY" = 1 ] || emit dry_run 0

# 5 기록·보고. 실패가 있어도 기록함(재시도는 30분 정리 회차가 맡음. 같은 PR 을 되풀이해 Slack 을 채우지 않음)
RESULT=$([ "$FAIL" = 0 ] && echo done || echo partial)
printf '%s\t%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S')" "$REF" "$RESULT 정리 ${N_DEL}·보존 ${N_KEEP}" >> "$CFG_DONE"
if [ -x "$CFG_NOTIFY" ]; then
  MSG="PR #$NUM 병합 정리: 작업 공간 정리 ${N_DEL}곳·보존 ${N_KEEP}곳${SLUG:+, 기능 $SLUG 마무리}"$'\n'"• $URL"
  [ "$FAIL" = 0 ] || MSG="$MSG"$'\n'"• 일부 단계 실패 — pr_merged_cleanup.sh $REF --force 로 다시 실행"
  "$CFG_NOTIFY" --tag pr-cleanup --kind progress --from pr_merged_cleanup --state "$RESULT" "$MSG" >/dev/null 2>&1 || step notify failed "Slack 전송 실패(정리 결과는 유효)"
fi
if [ "$QUOTED" = 0 ]; then
  QMSG="PR #$NUM 이 승인 인용 없이 병합됨 — 오너 승인 원문을 PR 댓글에 '승인 인용: \"<원문>\" (항목 N)' 으로 남길 것. $URL"
  if [ -n "$EPIC" ] && python3 "$CFG_REPORT" add --hub pr-cleanup --task 없음 --kind warn --card "$EPIC" --auto --text "$QMSG" >/dev/null 2>&1; then
    step quote reported "카드 $EPIC 항목에 알림"
  elif [ -x "$CFG_NOTIFY" ] && "$CFG_NOTIFY" --tag pr-cleanup --kind warn --from pr_merged_cleanup "$QMSG" >/dev/null 2>&1; then
    step quote reported "Slack 알림(카드 없음)"
  else
    step quote failed "승인 인용 알림 전송 실패"; FAIL=1
  fi
fi
[ "$FAIL" = 0 ] && emit "$RESULT" 0
emit "$RESULT" 1
