#!/usr/bin/env bash
# pr_merged_cleanup.sh 시험. 임시 저장소와 가짜 gh·orca·bd·ws_gc·feature_close 만 씀(실제 작업 공간·작업판·Slack 은 건드리지 않음).
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
SCRIPT="$HERE/../../hubs/scripts/pr_merged_cleanup.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
chk() { if eval "$2"; then ok "$1"; else ko "$1" "${3:-조건 불일치}"; fi; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/prclean.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
BIN="$SB/bin" CALLS="$SB/calls" O="$SB/origin.git" WS="$SB/ws/game" MAIN="$SB/repos/game"
mkdir -p "$BIN" "$SB/ws/game" "$SB/repos" "$SB/board"

# ---- 저장소: dev ← 통합 브랜치(feat/x) ← 카드 브랜치(feat/x-a) 를 PR 로 병합 ------------------------
git init -q --bare -b dev "$O"; git clone -q "$O" "$MAIN" 2>/dev/null
git -C "$MAIN" checkout -q -b dev; echo b > "$MAIN/b.txt"; git -C "$MAIN" add -A; git -C "$MAIN" commit -q -m base; git -C "$MAIN" push -q origin dev
wt() { git -C "$MAIN" worktree add -q -b "$2" "$WS/$1" "$3" 2>/dev/null; }
wt coord-feat-x-hub feat/x dev                                             # 기능 허브(통합 브랜치)
wt card-a feat/x-a feat/x; echo a > "$WS/card-a/a.txt"; git -C "$WS/card-a" add -A; git -C "$WS/card-a" commit -q -m a
git -C "$WS/coord-feat-x-hub" merge -q --no-ff -m "merge a" feat/x-a
wt card-late feat/x-late feat/x-a; echo l > "$WS/card-late/l.txt"; git -C "$WS/card-late" add -A; git -C "$WS/card-late" commit -q -m late  # 병합 뒤 새 커밋(포함 안 됨)
git -C "$MAIN" push -q origin feat/x feat/x-a 2>/dev/null
wt other dev2 dev                                                          # dev 에서 갈라진 무관한 곳
wt coord-feat-y-hub feat/y dev                                             # 다른 기능 허브
git -C "$MAIN" checkout -q dev; git -C "$MAIN" merge -q --no-ff -m "PR #7" feat/x; git -C "$MAIN" push -q origin dev
MERGE=$(git -C "$MAIN" rev-parse dev)

# ---- 가짜 명령 ---------------------------------------------------------------------------
cat > "$BIN/gh" <<EOF
#!/bin/bash
echo "gh \$*" >> "$CALLS"
if [[ "\$*" == *"--json comments"* ]]; then [ -n "\${QUOTE:-}" ] && echo '{"comments":[{"body":"승인 인용: 병합해 (항목 1)"}]}' || echo '{"comments":[]}'; exit 0; fi
case "\$3" in
  7) echo '{"state":"MERGED","headRefName":"feat/x","mergeCommit":{"oid":"$MERGE"},"url":"https://x/pull/7"}' ;;
  8) echo '{"state":"OPEN","headRefName":"feat/z","mergeCommit":null,"url":"https://x/pull/8"}' ;;
  *) exit 1 ;;
esac
EOF
{ echo '#!/bin/bash'; echo "echo \"orca \$*\" >> \"$CALLS\""
  printf '%s\n' "jq -n --arg w '$WS' '{ok:true,result:{worktrees:([\"coord-feat-x-hub\",\"card-a\",\"card-late\",\"other\",\"coord-feat-y-hub\"] | map({path:(\$w+\"/\"+.),isMainWorktree:false}))}}'"; } > "$BIN/orca"
cat > "$BIN/bd" <<'EOF'
#!/bin/bash
echo "bd $*" >> "$CALLS"
case "$*" in
  "list --all -l branch:feat/x --json") echo '[{"id":"ep","issue_type":"epic","status":"open","labels":["feature:x","branch:feat/x"]}]' ;;
  "list --all --parent ep --json") echo '[{"id":"ep.1","status":"in_progress","labels":["branch:feat/x-a"]},{"id":"ep.2","status":"open","labels":["branch:feat/x-late"]},{"id":"ep.3","status":"closed","labels":["branch:feat/x-a"]}]' ;;
  close*) ;;
  *) echo '[]' ;;
esac
EOF
cat > "$SB/fake_gc.sh" <<EOF
#!/bin/bash
echo "ws_gc \$*" >> "$CALLS"
echo '{"items":[{"verdict":"candidate","reason":"pr_done","detail":"가짜"}]}'
EOF
cat > "$SB/fake_close.sh" <<EOF
#!/bin/bash
echo "feature_close \$*" >> "$CALLS"
echo '{"status":"dry_run","open_cards":[],"unmerged_branches":[]}'
EOF
cat > "$SB/fake_report.py" <<EOF
import sys
open("$CALLS", "a").write("report " + " ".join(sys.argv[1:]) + "\\n")
EOF
chmod +x "$BIN"/* "$SB"/fake_*.sh
run() { : > "$CALLS"; env CALLS="$CALLS" QUOTE="${QUOTE:-}" PATH="$BIN:$PATH" WS_GC_ROOT="$SB/ws" LRM_REPO_ROOT="$SB/repos" LRM_BOARD="$SB/board" LRM_WS_GC="$SB/fake_gc.sh" \
  LRM_FEATURE_CLOSE="$SB/fake_close.sh" LRM_PR_CLEANUP_DONE="$SB/done.tsv" WS_GC_NOTIFY="$SB/none" LRM_HUB_REPORT="$SB/fake_report.py" bash "$SCRIPT" "$@" > "$SB/out" 2>&1; RC=$?; }

run; chk "인자 없음: 종료 2" '[ "$RC" = 2 ]'
run x/y#8; chk "병합 안 된 PR: 종료 4·정리 없음" '[ "$RC" = 4 ] && ! grep -q "^ws_gc\|^feature_close" "$CALLS"' "$(cat "$SB/out")"
run x/game#7
chk "dry-run: 이 PR 이 들여온 카드 공간과 기능 허브만 ws_gc --merged-ref(시험 모드)" \
  'grep -q "^ws_gc --path $WS/card-a --merged-ref $MERGE --json --no-slack$" "$CALLS" && grep -q "^ws_gc --path $WS/coord-feat-x-hub " "$CALLS" && [ "$(grep -c "^ws_gc" "$CALLS")" = 2 ]' "$(cat "$CALLS")"
chk "dry-run: dev 에서 갈라진 곳·병합 뒤 새 커밋·다른 기능 허브는 대상 아님" '! grep -q "other\|card-late\|coord-feat-y-hub" <(grep "^ws_gc" "$CALLS")'
chk "dry-run: 포함된 하위 카드만 닫기 예정, 포함 안 된 카드는 그대로" 'grep -q "planned — bd close ep.1" "$SB/out" && grep -q "kept — ep.2" "$SB/out" && ! grep -q "^bd close" "$CALLS"' "$(cat "$SB/out")"
chk "dry-run: feature_close --yes --dry-run, 기록 없음" 'grep -q "^feature_close --slug x --yes --dry-run --json" "$CALLS" && [ ! -e "$SB/done.tsv" ]'
run x/game#7 --apply --json
chk "apply: 카드 닫기·feature_close --yes·ws_gc --apply" 'grep -q "^bd close ep.1 " "$CALLS" && ! grep -q "^bd close ep.2" "$CALLS" && grep -q "^feature_close --slug x --yes --json" "$CALLS" && grep -q "^ws_gc --path $WS/card-a .*--apply" "$CALLS"' "$(cat "$CALLS")"
chk "apply: 순서 카드 → 허브 종료 → 작업 공간" '[ "$(grep -n "^bd close" "$CALLS" | cut -d: -f1)" -lt "$(grep -n "^feature_close" "$CALLS" | cut -d: -f1)" ] && [ "$(grep -n "^feature_close" "$CALLS" | cut -d: -f1)" -lt "$(grep -n "^ws_gc" "$CALLS" | head -1 | cut -d: -f1)" ]'
chk "apply: 처리 기록·JSON 결과" 'grep -q "	x/game#7	done 정리 2" "$SB/done.tsv" && tail -1 "$SB/out" | jq -e ".status == \"done\" and .merge_commit == \"$MERGE\"" >/dev/null' "$(cat "$SB/out")"
chk "apply: 승인 인용 없는 병합은 카드 항목에 알림" 'grep -q "^report add .*--kind warn --card ep .*승인 인용 없이 병합" "$CALLS"' "$(cat "$CALLS")"
QUOTE=1 run x/game#7 --apply --force
chk "apply: PR 댓글에 승인 인용 있으면 알림 없음" '[ "$RC" = 0 ] && ! grep -q "^report" "$CALLS" && grep -q "승인 인용 있음" "$SB/out"' "$(cat "$SB/out")"
run x/game#7 --apply
chk "같은 PR 두 번째 호출: 건너뜀(gh-watch·Orca bot 중복 방지)" '[ "$RC" = 0 ] && grep -q "이미 처리한 PR" "$SB/out" && ! grep -q "^ws_gc\|^feature_close\|^gh" "$CALLS"' "$(cat "$SB/out")"
mkdir "$SB/done.tsv.x_game_7.lock"; sleep 30 & echo $! > "$SB/done.tsv.x_game_7.lock/pid"
run x/game#7 --apply --force
chk "같은 PR 을 처리 중이면 기다리지 않고 건너뜀" '[ "$RC" = 0 ] && grep -q "처리 중" "$SB/out" && ! grep -q "^ws_gc" "$CALLS"' "$(cat "$SB/out")"
kill %1 2>/dev/null; wait 2>/dev/null
run x/game#7 --apply --force
chk "죽은 잠금은 회수, --force 로 다시 실행" '[ "$RC" = 0 ] && grep -q "^ws_gc" "$CALLS"' "$(cat "$SB/out")"

echo "----"; echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
