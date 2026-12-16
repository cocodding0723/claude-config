#!/usr/bin/env bash
# docs-skeleton-guard: Claude Docs batch 새 문서가 docs_skeleton.py new 골격이면 통과, 손 골격이면 거부
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; G="$ROOT/claude/hooks/lib/docs_skeleton_guard.py"; S="$ROOT/skills/doc-kit/scripts/docs_skeleton.py"
pass=0; fail=0
expect() { # 이름 hook-json deny|allow
  out=$(printf '%s' "$2" | python3 -I "$G"); case "$out" in *'"deny"'*) got=deny;; *) got=allow;; esac
  if [ "$got" = "$3" ]; then pass=$((pass + 1)); echo "PASS  $1"; else fail=$((fail + 1)); echo "FAIL  $1 — 기대 $3, 실제 $got $out"; fi
}
wrap() { jq -c --arg op "${2:-}" '{tool_name:"mcp__claude_ai_Claude_Docs__batch", tool_input:(. + (if $op != "" then {opId:$op} else {} end))}' <<< "$1"; }
for k in report change record decide; do
  expect "골격 $k 통과" "$(wrap "$(python3 -I "$S" new --kind $k --title 시험)")" allow
done
hand='{"container":{"kind":"project","create":{"name":"손 문서","doc":{"blocks":{"s1":{"type":"pending","intent":"요약"}},"markdown":"# 손\n\n<?claude block s1?>"}}},"batch":[]}'
expect "손 골격 거부" "$(wrap "$hand")" deny
edited=$(python3 -I "$S" new --kind change --title 시험 | jq -c 'del(.container.create.doc.blocks.s2)')
expect "골격에서 절 하나 뺀 것 거부" "$(wrap "$edited")" deny
expect "자유 문서 opId 사유 있으면 통과" "$(wrap "$hand" "doc-kit-free:사용자 요청 회의 메모")" allow
expect "자유 문서 opId 사유 없으면 거부" "$(wrap "$hand" "doc-kit-free:")" deny
expect "기존 문서 편집(create 없음)은 무시" '{"tool_name":"mcp__claude_ai_Claude_Docs__batch","tool_input":{"container":{"kind":"project","id":"abc"},"batch":[{"op":"replace"}]}}' allow
expect "다른 도구는 무시" "$(jq -c '.tool_name="mcp__claude_ai_Claude_Docs__update"' <<< "$(wrap "$hand")")" allow
out=$(wrap "$hand" | python3 -I "$G"); case "$out" in *"docs_skeleton.py new --kind report|change|record|decide"*) pass=$((pass + 1)); echo "PASS  거부 사유에 고칠 명령";; *) fail=$((fail + 1)); echo "FAIL  사유 — $out";; esac
echo "통과 $pass · 실패 $fail"; [ "$fail" = 0 ]
