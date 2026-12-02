#!/usr/bin/env bash
# hub_digest.py 검증. orca·bd·gh·board-stage·main_inbox 는 임시 폴더의 가짜 명령. 실제 작업판·PR 은 건드리지 않음.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
HD="$HERE/../../hubs/scripts/hub_digest.py"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
chk() { if eval "$2"; then ok "$1"; else ko "$1" "${3:-조건 불일치}"; fi; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-digest.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
mkdir -p "$SB/board/bin" "$SB/bin"
printf '#!/bin/sh\ncat "$FAKE/stage"\n' > "$SB/board/bin/board-stage"
printf '#!/bin/sh\ncase "$1" in list) cat "$FAKE/cards" ;; comments) cat "$FAKE/comments" ;; esac\n' > "$SB/bin/bd"
printf '#!/bin/sh\n[ -f "$FAKE/gh_fail" ] && { echo "HTTP 502" >&2; exit 1; }\ncat "$FAKE/pr"\n' > "$SB/bin/gh"
# 메시지는 읽으면 소비됨(실제 orchestration check 와 같음)
printf '#!/bin/sh\ncat "$FAKE/msgs"; echo %s > "$FAKE/msgs"\n' "'{\"messages\":[]}'" > "$SB/bin/orca"
printf 'import os\np = os.environ["FAKE"] + "/inbox"\nprint(open(p).read(), end=""); open(p, "w").close()\n' > "$SB/inbox.py"
chmod +x "$SB/board/bin/board-stage" "$SB/bin/"*
export FAKE="$SB/f" LRM_DIGEST_DIR="$SB/state" LRM_DIGEST_BOARD_DIR="$SB/board" LRM_DIGEST_BD="$SB/bin/bd" LRM_DIGEST_GH="$SB/bin/gh" LRM_DIGEST_ORCA="$SB/bin/orca" LRM_DIGEST_INBOX="$SB/inbox.py"
mkdir -p "$FAKE"
echo "단계: 3 구현" > "$FAKE/stage"
echo '[{"id":"lrm-x.1","status":"open","title":"[impl] 가","assignee":"w1"}]' > "$FAKE/cards"
echo '[{"author":"coord","text":"시작"}]' > "$FAKE/comments"
echo '{"state":"OPEN","isDraft":true,"mergeStateStatus":"BLOCKED","headRefOid":"abcdef1234567","statusCheckRollup":[{"name":"test","conclusion":"FAILURE"},{"name":"lint","conclusion":"SUCCESS"}]}' > "$FAKE/pr"
echo '{"messages":[{"from":"w1","type":"worker_done","body":"구현 끝"}]}' > "$FAKE/msgs"
echo '{"text":"사용자 답: 선택 1"}' > "$FAKE/inbox"
A=(--run r1 --terminal t1 --epic lrm-x --pr 7 --box b1 --key k)

o=$(python3 "$HD" "${A[@]}")
chk "첫 실행: 모든 섹션" 'jq -e ".msgs[0].text==\"구현 끝\" and .inbox[0]==\"사용자 답: 선택 1\" and .stage[0]==\"단계: 3 구현\" and .cards[0].id==\"lrm-x.1\" and .comments.count==1" <<<"$o" >/dev/null' "$o"
chk "PR: 검사 수·실패 이름 요약" 'jq -e ".pr.checks.failure==1 and .pr.failed==[\"test\"] and .pr.head==\"abcdef123\"" <<<"$o" >/dev/null' "$o"
o=$(python3 "$HD" "${A[@]}")
chk "변화 없으면 unchanged 한 줄" '[[ "$o" == unchanged* ]] && [ "$(wc -l <<<"$o")" -eq 1 ]' "$o"
echo '[{"id":"lrm-x.1","status":"closed","title":"[impl] 가","assignee":"w1"}]' > "$FAKE/cards"
o=$(python3 "$HD" "${A[@]}")
chk "바뀐 섹션만 출력" 'jq -e "has(\"cards\") and (has(\"pr\")|not) and (has(\"stage\")|not)" <<<"$o" >/dev/null' "$o"
touch "$FAKE/gh_fail"
o=$(python3 "$HD" "${A[@]}"); rc=$?
chk "조회 실패는 errors 섹션, 종료 0" '[ $rc = 0 ] && jq -e ".errors[0]|test(\"502\")" <<<"$o" >/dev/null' "$o"
rm "$FAKE/gh_fail"
python3 -c 'import json,sys; json.dump([{"id": f"lrm-x.{i}", "status": "open", "title": "가" * 50, "assignee": "w"} for i in range(200)], open(sys.argv[1], "w"))' "$FAKE/cards"
o=$(python3 "$HD" "${A[@]}")
chk "출력 상한 4KB 안, 잘림 표시" '[ "$(printf %s "$o" | wc -c)" -le 4200 ] && jq -e ".truncated" <<<"$o" >/dev/null' "$(printf %s "$o" | wc -c)"
o=$(python3 "$HD" "${A[@]}" --full)
chk "--full: 전부·상한 없음" '[ "$(jq ".cards|length" <<<"$o")" = 200 ] && jq -e "has(\"pr\")" <<<"$o" >/dev/null'
python3 "$HD" --run r1 >/dev/null 2>&1; rc=$?
chk "--run 만 주면 인자 오류 2" '[ $rc = 2 ]'
python3 "$HD" >/dev/null 2>&1; rc=$?
chk "대상 없으면 인자 오류 2" '[ $rc = 2 ]'

echo "----"; echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
