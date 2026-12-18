#!/usr/bin/env bash
# 작업자 기동: --spec 끝에 문서 게시 안내(publish_note.txt)를 붙이고, 역할·난이도로 hubs/model_difficulty.tsv·models.tsv 에서 모델·effort 를 골라 orca orchestration worker-start 에 붙임
# 사용: worker_start.sh --role <역할> [--difficulty <easy|normal|hard>] [--deadline 분] [--author <모델>] [--size …] [--fails n] [--reason "…"] [--dry-run] -- <worker-start 인자…>
#   시한(12-16 오너 확정): 생략하면 easy 는 작은 수정 15분, 그 밖은 구현 60분. orca-deadlines.json 에 남기고 넘기면 현황 문서 빨강·알림 1회(닫지 않음)
#   난이도 생략 = normal. 기준은 hubs/model_difficulty.tsv 머리. --author·--size·--fails·--reason 은 model_for.sh 로 그대로 넘김
#   --model·--effort 는 표에서 정하므로 -- 뒤에 주면 거부. 표 모델이 <에이전트>/<모델>(image·quick)이면 --agent 도 표에서 정함
#   quick(Copilot)은 읽기 조회만: --task·--spec-file 거부, --spec 에 커밋·push·PR·병합 말이 있으면 거부
#   예: worker_start.sh --role build --difficulty easy -- --from <세션> --spec "문구 수정" --worktree current --agent claude --json
# 환경: LRM_ORCA 실행할 orca 명령(시험용), LRM_MODELS·LRM_MODEL_DIFFICULTY 표 경로
# 종료 코드: worker-start 의 종료 코드, 2 인자·표 오류
set -euo pipefail
export PATH="$PATH:/Applications/Orca.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin"
SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
HERE=$(cd "$(dirname "$SRC")" && pwd -P)
ORCA="${LRM_ORCA:-orca}"
die() { echo "오류: $1" >&2; exit 2; }
case "${1:-}" in ''|-h|--help) sed -n 2,9p "$SRC"; exit 0 ;; esac

ROLE="" DIFF=normal DRY=0 PICK=() DEADLINE="" SPEC_HEAD=""
while [ $# -gt 0 ]; do
  case "$1" in
    --) shift; break ;;
    --dry-run) DRY=1; shift ;;
    --role|--difficulty|--author|--size|--fails|--reason|--deadline) [ $# -ge 2 ] || die "$1 뒤에 값 필요 — --help 참고"
      case "$1" in --role) ROLE="$2";; --difficulty) DIFF="$2";; --deadline) DEADLINE="$2";; *) PICK+=("$1" "$2");; esac; shift 2 ;;
    *) die "알 수 없는 인자 $1 — worker-start 인자는 -- 뒤에(--help 참고)" ;;
  esac
done
[ -z "$DEADLINE" ] || [[ "$DEADLINE" =~ ^[1-9][0-9]*$ ]] || die "--deadline 은 분(1 이상 정수) — 예 --deadline 30"
[ -n "$ROLE" ] || die "--role 필요 — 역할 목록: model_for.sh --list"
[ $# -gt 0 ] || die "-- 뒤에 worker-start 인자 필요(--spec·--agent 등)"
for a in "$@"; do case "$a" in --model|--model=*|--effort|--effort=*) die "$a 는 표에서 정함 — 빼고 --role·--difficulty 로 고름" ;; esac; done

ARGS=$("$HERE/model_for.sh" "$ROLE" --args --difficulty "$DIFF" ${PICK[@]+"${PICK[@]}"}) || exit 2
AGENT="" MODEL="" EFFORT=""
read -ra PA <<<"$ARGS"
for ((i=0; i<${#PA[@]}; i+=2)); do case "${PA[$i]}" in --agent) AGENT="${PA[$i+1]}";; --model) MODEL="${PA[$i+1]}";; --effort) EFFORT="${PA[$i+1]}";; esac; done
if [ -n "$AGENT" ]; then
  for a in "$@"; do case "$a" in --agent|--agent=*|--terminal|--terminal=*) die "$a 는 표에서 정함($ROLE → $AGENT) — 빼고 다시" ;; esac; done
fi
if [ "$ROLE" = quick ]; then
  prev=""
  for a in "$@"; do
    case "$prev" in --spec)
      if printf '%s' "$a" | { grep -qiE '커밋|commit|push|푸시|풀 ?리퀘|pull request|병합|merge|gh pr' || printf '%s' "$a" | grep -qE '(^|[^A-Za-z])PR([^A-Za-z]|$)'; }; then
        die "quick(Copilot) 작업에 커밋·push·PR 지시 — build 등 다른 역할로 기동"; fi ;; esac
    case "$a" in --task|--task=*|--spec-file|--spec-file=*) die "quick 은 --spec 본문만(지시 검사용) — $a 대신 --spec" ;; esac
    prev="$a"
  done
fi
echo "모델: $ROLE · $DIFF → ${AGENT:+$AGENT/}$MODEL${EFFORT:+ ($EFFORT)}" >&2
NOTE=$(cat "$HERE/publish_note.txt") || die "publish_note.txt 없음"
ARGV=()
while [ $# -gt 0 ]; do
  case "$1" in
    --spec) [ $# -ge 2 ] || die "--spec 뒤에 값 필요"
      SPEC_HEAD=${2%%$'\n'*}
      case "$2" in *"[문서 게시]"*) ARGV+=("$1" "$2") ;; *) ARGV+=("$1" "$2"$'\n\n'"$NOTE") ;; esac; shift 2 ;;
    *) ARGV+=("$1"); shift ;;
  esac
done
set -- "${ARGV[@]}"
CMD=("$ORCA" orchestration worker-start "$@" ${AGENT:+--agent "$AGENT"} --model "$MODEL" ${EFFORT:+--effort "$EFFORT"})
if [ "$DRY" = 1 ]; then printf '%q ' "${CMD[@]}"; echo; exit 0; fi
KIND=build; [ "$DIFF" = easy ] && KIND=fix
RC=0; OUT=$("${CMD[@]}") || RC=$?
printf '%s\n' "$OUT"
[ "$RC" = 0 ] || exit "$RC"
ID=$(printf '%s' "$OUT" | grep -oE 'ctx_[0-9a-f]+' | head -1 || true)
if [ -z "$ID" ]; then echo "경고: dispatch id 를 못 찾아 시한 기록 안 함" >&2
else . "$HERE/lib/hub_name.sh"; HUB_OF=$(hub_slug "$(basename "$PWD")") && HUB_OF="feat-$HUB_OF" || HUB_OF=""
  python3 "$HERE/work_deadline.py" set --name "worker:$ID" ${HUB_OF:+--hub "$HUB_OF"} --show "작업자 ${SPEC_HEAD:-$ROLE}" --kind "$KIND" ${DEADLINE:+--min "$DEADLINE"} >&2 || echo "경고: 시한 기록 실패 — 작업자는 그대로 띄움" >&2
fi
