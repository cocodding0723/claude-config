#!/usr/bin/env bash
# docs-content-guard: Claude Docs 쓰기의 PUML 코드 블록 거부·수정 시각 기록
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; G="$ROOT/claude/hooks/lib/docs_content_guard.py"
export DOC_CHECK_DIR=$(mktemp -d)
pass=0; fail=0
expect() { # 이름 hook-json deny|allow
  out=$(printf '%s' "$2" | python3 -I "$G" pre); case "$out" in *'"deny"'*) got=deny;; *) got=allow;; esac
  if [ "$got" = "$3" ]; then pass=$((pass + 1)); echo "PASS  $1"; else fail=$((fail + 1)); echo "FAIL  $1 — 기대 $3, 실제 $got $out"; fi
}
call() { jq -cn --arg t "$1" --arg c "$2" '{tool_name:("mcp__claude_ai_Claude_Docs__" + $t), tool_input:{container:{kind:"project",id:"1c014704-79f5-42b9-a61f-b62d1fc6b0c8"},payload:{ops:[{op:"insert",source:{as:"markdown",from:{kind:"inline",content:$c}}}]}}}'; }
expect "update 의 plantuml 펜스 거부" "$(call update $'## 구조\n\n```plantuml\nA -> B\n```')" deny
expect "batch 의 @startuml 줄 거부" "$(call batch $'```\n@startuml\nA -> B\n@enduml\n```')" deny
expect "create 의 puml 펜스 거부" "$(call create $'```puml\nA\n```')" deny
expect "글 속 @startuml 낱말은 통과" "$(call update '코드 블록에 @startuml 이 있으면 막는다')" allow
expect "일반 코드 블록 통과" "$(call update $'```diff\n-a\n+b\n```')" allow
expect "다른 도구 무시" "$(call read $'```plantuml\nA\n```')" allow
out=$(call update $'```plantuml\nA\n```' | python3 -I "$G" pre)
case "$out" in *puml_widget.py*) pass=$((pass + 1)); echo "PASS  거부 사유에 puml_widget 명령";; *) fail=$((fail + 1)); echo "FAIL  사유 — $out";; esac
jq -cn '{tool_name:"mcp__claude_ai_Claude_Docs__update", tool_input:{container:{kind:"project",id:"1c014704-79f5-42b9-a61f-b62d1fc6b0c8"}}, tool_response:{frame:{url:"https://claude.ai/artifact/4TaJYhqvaEyt45fiic2fUT"}}}' | python3 -I "$G" post
[ -f "$DOC_CHECK_DIR/4TaJYhqvaEyt45fiic2fUT.write" ] && [ -f "$DOC_CHECK_DIR/1c014704-79f5-42b9-a61f-b62d1fc6b0c8.write" ] \
  && { pass=$((pass + 1)); echo "PASS  post: 주소·slug 로 수정 시각 기록"; } || { fail=$((fail + 1)); echo "FAIL  post 기록 — $(ls "$DOC_CHECK_DIR")"; }
export DOC_CHECK_DIR=$(mktemp -d)
jq -cn '{tool_name:"mcp__claude_ai_Claude_Docs__batch", tool_input:{container:{kind:"project",id:"1c014704-79f5-42b9-a61f-b62d1fc6b0c8"},batch:[{verb:"create",object:"utterance",payload:{}}]}, tool_response:{frame:{url:"https://claude.ai/artifact/4TaJYhqvaEyt45fiic2fUT"}}}' | python3 -I "$G" post
[ -z "$(ls "$DOC_CHECK_DIR")" ] && { pass=$((pass + 1)); echo "PASS  post: 댓글만 다는 호출은 수정으로 안 셈"; } || { fail=$((fail + 1)); echo "FAIL  댓글 — $(ls "$DOC_CHECK_DIR")"; }
jq -cn '{tool_name:"mcp__claude_ai_Claude_Docs__update", tool_input:{container:{kind:"project",id:"1c014704-79f5-42b9-a61f-b62d1fc6b0c8"}}, tool_response:[{type:"text",text:"{\"rev\":9,\"frame\":{\"slug\":\"1c014704-79f5-42b9-a61f-b62d1fc6b0c8\"}}"}]}' | python3 -I "$G" post
[ "$(jq -r .rev "$DOC_CHECK_DIR/1c014704-79f5-42b9-a61f-b62d1fc6b0c8.write" 2>/dev/null)" = 9 ] && { pass=$((pass + 1)); echo "PASS  post: content 배열 응답의 판 번호"; } || { fail=$((fail + 1)); echo "FAIL  content 배열 — $(cat "$DOC_CHECK_DIR"/*.write 2>/dev/null)"; }
echo "통과 $pass · 실패 $fail"; [ "$fail" = 0 ]
