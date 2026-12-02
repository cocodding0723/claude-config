#!/usr/bin/env bash
# mem_link.sh 시험. 임시 폴더만 씀. 실제 ~/.claude/projects 는 건드리지 않음
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
S="$HERE/../../hubs/scripts/mem_link.sh"
PASS=0 FAIL=0
chk() { if eval "$2"; then PASS=$((PASS + 1)); echo "PASS  $1"; else FAIL=$((FAIL + 1)); echo "FAIL  $1"; fi; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-mem.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export CLAUDE_PROJECTS_DIR="$SB/proj"
REPO="$SB/main/Repo"; ROOT="$SB/ws"
key() { python3 -c 'import re,sys; print(re.sub(r"[^A-Za-z0-9]", "-", sys.argv[1]), end="")' "$1"; }
MAIN="$CLAUDE_PROJECTS_DIR/$(key "$REPO")/memory"
mkdir -p "$MAIN" "$ROOT"; echo idx > "$MAIN/MEMORY.md"
for n in fresh empty own other same; do mkdir -p "$ROOT/$n"; : > "$ROOT/$n/.git"; done
mkdir -p "$ROOT/notgit"
mem() { echo "$CLAUDE_PROJECTS_DIR/$(key "$ROOT/$1")/memory"; }
mkdir -p "$(mem empty)"
mkdir -p "$(mem own)"; echo mine > "$(mem own)/a.md"
mkdir -p "$(dirname "$(mem other)")"; ln -s /elsewhere "$(mem other)"
mkdir -p "$(dirname "$(mem same)")"; ln -s "$MAIN" "$(mem same)"

out=$(bash "$S" sweep --root "$ROOT" --repo "$REPO")
chk "미리보기는 링크를 만들지 않음" '[ ! -e "$(mem fresh)" ] && [ -d "$(mem empty)" ] && [ ! -L "$(mem empty)" ]'
chk "미리보기 판정 표시" 'echo "$out" | grep -q "^link .*fresh" && echo "$out" | grep -q "^own .*own" && echo "$out" | grep -q "^other .*other" && echo "$out" | grep -q "^same .*same"'
chk "git 아닌 폴더 제외" '! echo "$out" | grep -q notgit'

bash "$S" sweep --root "$ROOT" --repo "$REPO" --apply >/dev/null
chk "새 작업 공간 연결" '[ "$(readlink "$(mem fresh)")" = "$MAIN" ] && [ -f "$(mem fresh)/MEMORY.md" ]'
chk "빈 폴더는 링크로 교체" '[ -L "$(mem empty)" ]'
chk "개별 메모리 보존" '[ ! -L "$(mem own)" ] && [ "$(cat "$(mem own)/a.md")" = mine ]'
chk "다른 링크 보존" '[ "$(readlink "$(mem other)")" = /elsewhere ]'
chk "재실행 무변화" 'bash "$S" sweep --root "$ROOT" --repo "$REPO" --apply | grep -c "^same" | grep -qx 3'

mkdir -p "$ROOT/solo"
bash "$S" link --ws "$ROOT/solo" --repo "$REPO" >/dev/null; rc=$?
chk "link 단건 연결 종료 0" '[ $rc = 0 ] && [ -L "$(mem solo)" ]'
bash "$S" link --ws "$ROOT/own" --repo "$REPO" >/dev/null; rc=$?
chk "link 보존 대상 종료 3" '[ $rc = 3 ]'
j=$(bash "$S" link --ws "$ROOT/solo" --repo "$REPO" --json)
chk "JSON 출력" 'echo "$j" | jq -e ".status == \"same\"" >/dev/null'
bash "$S" link --ws "$ROOT/x" --repo "$SB/nomain" >/dev/null; rc=$?
chk "메인 메모리 없으면 종료 3" '[ $rc = 3 ] && [ ! -e "$(mem x)" ]'
bash "$S" bogus >/dev/null 2>&1; rc=$?
chk "알 수 없는 명령 종료 2" '[ $rc = 2 ]'
echo "통과 $PASS, 실패 $FAIL"; [ "$FAIL" = 0 ]
