#!/usr/bin/env bash
# docs_account_guard 시험: 회사 계정 통과, 개인 계정·계정 없음 거부, 읽기 도구·다른 도구 통과
# 사용: tests/docs_account/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
G="$HERE/../../claude/hooks/lib/docs_account_guard.py"
SB=$(mktemp -d); trap 'rm -rf -- "${SB:?}"' EXIT
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); echo "PASS  $1"; }
ko() { FAIL=$((FAIL + 1)); echo "FAIL  $1 — $2"; }
printf '# 표\n@corp.com\nboss@gmail.com\n' > "$SB/t.tsv"
acct() { mkdir -p "$SB/$1"; printf '{"oauthAccount":{"emailAddress":"%s"}}' "$2" > "$SB/$1/.claude.json"; }
acct corp me@corp.com; acct own boss@gmail.com; acct me me@gmail.com; mkdir -p "$SB/none"
run() { printf '{"tool_name":"%s"}' "$2" | CLAUDE_CONFIG_DIR="$SB/$1" DOC_ACCOUNTS="$SB/t.tsv" python3 -I "$G"; }
[ -z "$(run corp mcp__claude_ai_Claude_Docs__batch)" ] && ok "회사 도메인 통과" || ko "회사" ""
[ -z "$(run own Artifact)" ] && ok "표의 주소 통과" || ko "주소" ""
for c in "me mcp__claude_ai_Claude_Docs__batch" "me Artifact" "none mcp__claude_ai_Claude_Docs__update"; do
  run $c | grep -q '"deny"' && ok "거부: $c" || ko "거부 $c" ""
done
for c in "me mcp__claude_ai_Claude_Docs__read" "me mcp__claude_ai_Claude_Docs__guide" "me Bash"; do
  [ -z "$(run $c)" ] && ok "통과(게시 아님): $c" || ko "통과 $c" ""
done
echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
