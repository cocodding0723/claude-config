#!/usr/bin/env bash
# doc-publish-guard: 게시 명령의 .html 이 doc-kit check.py 실패면 거부, 통과·예외 표식·게시 아님은 통과
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; HOOK="$ROOT/claude/hooks/doc-publish-guard.sh"; FIX="$ROOT/tests/doc-kit/fixtures"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
printf '<html><head><title>x</title></head><body><p>손으로 만든 요약</p></body></html>' > "$T/bad.html"
cp "$FIX/sample-ok.html" "$T/ok.html"
printf '<html><head><meta name="doc-kit-not-doc" content="PR 리뷰 퀴즈 게임"></head><body>quiz</body></html>' > "$T/quiz.html"
printf '<html><head><meta name="doc-kit-not-doc" content=""></head><body>x</body></html>' > "$T/noreason.html"
sed -e 's/data-check="ba"/data-x="ba"/' -e '1s/^/<meta name="doc-kit-kind" content="보고서">/' "$FIX/sample-ok.html" > "$T/report.html"
sed '1s/^/<meta name="doc-kit-audience" content="개발자">/' "$FIX/sample-ok.html" > "$T/aud.html"
sed -e 's/data-check="ba"/data-x="ba"/' -e '1s/^/<meta content="보고서" name="doc-kit-kind">/' "$FIX/sample-ok.html" > "$T/report2.html"
printf '<html><head><meta content="PR 리뷰 퀴즈 게임" name="doc-kit-not-doc"></head><body>quiz</body></html>' > "$T/quiz2.html"
python3 "$ROOT/skills/doc-kit/scripts/change_doc.py" design --title "시험 설계" --out "$T/design.html" >/dev/null
sed 's/class="todo"/class="done"/g; s/class="\([^"]*\) todo"/class="\1"/g' "$T/design.html" > "$T/design-ok.html"
mkdir -p "$T/sub" && cp "$T/bad.html" "$T/sub/only.html"
printf '#!/bin/sh\necho "검사기 내부 오류" >&2; exit 1\n' > "$T/crash.py"
pass=0; fail=0
run() { jq -cn --arg c "$1" --arg d "$T" '{tool_input:{command:$c},cwd:$d}' | bash "$HOOK"; }
expect() { # 이름 명령 deny|allow
  out=$(run "$2"); case "$out" in *'"deny"'*) got=deny;; *) got=allow;; esac
  if [ "$got" = "$3" ]; then pass=$((pass + 1)); echo "PASS  $1"; else fail=$((fail + 1)); echo "FAIL  $1 — 기대 $3, 실제 $got $out"; fi
}
expect "item comment --file 손 HTML 거부" "orca bot item comment 774 --text 보고 --file bad.html" deny
expect "bot reply --file= 손 HTML 거부" "orca bot reply --text x --file=$T/bad.html" deny
expect "artifacts share 손 HTML 거부" "cd $T && orca artifacts share ./bad.html --json" deny
expect "artifacts update 손 HTML 거부" "orca artifacts update bad.html" deny
expect "doc-kit 통과 문서는 허용" "orca artifacts share ok.html" allow
expect "doc-kit-not-doc 사유 있으면 허용" "orca bot reply --text x --file quiz.html" allow
expect "content 가 먼저인 doc-kit-not-doc 도 인식" "orca bot reply --text x --file quiz2.html" allow
expect "doc-kit-not-doc 사유 없으면 거부" "orca bot reply --text x --file noreason.html" deny
expect "그림·md 는 검사 안 함" "orca bot item comment 1 --text x --file a.png --file b.md" allow
expect "게시 아님(cat)은 무시" "cat bad.html" allow
expect "없는 파일은 통과(오류는 orca 몫)" "orca artifacts share nope.html" allow
expect "독자 표식은 --audience 로 넘김" "orca artifacts share aud.html" allow
expect "보고서 표식 문서는 --report 로 검사해 허용" "orca artifacts share report.html" allow
expect "여러 줄 명령의 둘째 게시도 검사" "orca status
orca artifacts share bad.html" deny
expect "줄 이음 뒤 게시도 검사" "echo x && \\
orca artifacts share bad.html" deny
expect "구분자 뒤 줄바꿈 뒤 게시도 검사" "orca status &&
orca artifacts share bad.html" deny
expect "# 뒤 게시도 검사" "orca bot item comment 1 --text 항목#774 --file bad.html" deny
expect "\$( ) 안 게시도 검사" "url=\$(orca artifacts share bad.html)" deny
expect "괄호 안 게시도 검사" "(orca artifacts share bad.html)" deny
expect "절대 경로 orca 도 검사" "/usr/local/bin/orca artifacts share bad.html" deny
expect "ORCA_CLI_COMMAND 게시도 검사" "\"\$ORCA_CLI_COMMAND\" artifacts share bad.html" deny
expect "큰따옴표 안 \$( ) 게시도 검사" "echo \"\$(orca artifacts share bad.html)\"" deny
expect "content 가 먼저인 보고서 meta 도 인식" "orca artifacts share report2.html" allow
expect "변경 문서 양식은 change_doc.py check 로, 작성 칸 남으면 거부" "orca artifacts share design.html" deny
expect "변경 문서 양식 작성 끝나면 허용" "orca artifacts share design-ok.html" allow
expect "옵션 값 뒤 파일도 검사" "orca artifacts share --title 보고서 bad.html" deny
expect "cd 뒤 상대 경로를 cd 기준으로 검사" "cd sub && orca artifacts share only.html" deny
out=$(DOC_KIT_CHECK="$T/crash.py" run "orca artifacts share bad.html"); case "$out" in *'"deny"'*) fail=$((fail + 1)); echo "FAIL  검사기 오류 — $out";; *) pass=$((pass + 1)); echo "PASS  검사기 자체 오류는 통과";; esac
out=$(run "orca artifacts share bad.html"); case "$out" in *"doc-kit-not-doc"*"data-check=summary"*) pass=$((pass + 1)); echo "PASS  거부 사유에 실패 항목·예외 방법";; *) fail=$((fail + 1)); echo "FAIL  사유 — $out";; esac

# 아티팩트 도구(claude-artifacts) 게시도 같은 검사(12-16 항목 792)
L="$ROOT/claude/hooks/lib/doc_publish_guard.py"
mcp() { # 이름 hook-json deny|allow
  out=$(printf '%s' "$2" | python3 -I "$L"); case "$out" in *'"deny"'*) got=deny;; *) got=allow;; esac
  if [ "$got" = "$3" ]; then pass=$((pass + 1)); echo "PASS  $1"; else fail=$((fail + 1)); echo "FAIL  $1 — 기대 $3, 실제 $got $out"; fi
}
mcp "publish_files 통과 문서 허용" "$(jq -cn --arg p "$T/design-ok.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$p}]}}')" allow
mcp "publish_files 작성 칸 남은 문서 거부" "$(jq -cn --arg p "$T/design.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$p}]}}')" deny
mcp "publish_version 손 HTML 거부" "$(jq -cn '{tool_name:"mcp__claude-artifacts__publish_version",tool_input:{content:"<!DOCTYPE html><p>손 문서</p>"}}')" deny
mcp "publish_version 문서 아님 표식 허용" "$(jq -cn '{tool_name:"mcp__claude-artifacts__publish_version",tool_input:{content:"<!DOCTYPE html><head><meta name=\"doc-kit-not-doc\" content=\"퀴즈 게임 화면\"></head>"}}')" allow
{ cat "$T/design-ok.html"; printf '<pre>@startuml\nA -> B\n@enduml</pre>'; } > "$T/design-puml.html"
mcp "publish_files PUML 코드 블록 거부" "$(jq -cn --arg p "$T/design-puml.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$p}]}}')" deny
M='<meta name="claude:viewport-fit-sides" content="1">'
printf '%s<div data-needs-video><p>개요</p><a href="proof.html">증거</a></div>' "$M" > "$T/index.html"
printf '<!DOCTYPE html>%s<p>증거</p><img src="a.png" alt="이전 화면"><img src="b.png" alt="이후 화면"><video src="r.mp4"></video>' "$M" > "$T/proof.html"
mcp "publish_files 변경 문서 묶음은 함께 검사(녹화·캡처가 상세 장에만 있어도 통과)" "$(jq -cn --arg a "$T/index.html" --arg b "$T/proof.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$a},{as:"proof.html",path:$b}]}}')" allow
mcp "publish_files 묶음에 캡처 없으면 거부" "$(jq -cn --arg a "$T/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$a}]}}')" deny
mcp "재게시 patch 로 개요만 올리면 묶음 검사 건너뜀" "$(jq -cn --arg a "$T/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{slug:"s1",base_version:"v1",files:[{as:"index.html",path:$a}]}}')" allow
mcp "재게시 replace 면 묶음 검사" "$(jq -cn --arg a "$T/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{slug:"s1",base_version:"v1",mode:"replace",files:[{as:"index.html",path:$a}]}}')" deny
mkdir -p "$T/one"; printf '%s<div data-needs-video><p>한 장</p></div>' "$M" > "$T/one/index.html"
mcp "한 장 문서는 재게시라도 묶음 검사" "$(jq -cn --arg a "$T/one/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{slug:"s1",base_version:"v1",files:[{as:"index.html",path:$a}]}}')" deny
printf '%s<div data-needs-video><p>개요</p><a href="https://x.test/a.html">밖</a></div>' "$M" > "$T/one/index.html"
mcp "외부 .html 링크는 상세 장 아님(묶음 검사 유지)" "$(jq -cn --arg a "$T/one/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{slug:"s1",base_version:"v1",files:[{as:"index.html",path:$a}]}}')" deny
printf '<!-- class="todo" 안내 -->%s<p>무엇</p>' "$M" > "$T/one/index.html"
mcp "주석 속 todo 가 캡처 검사를 끄지 않음" "$(jq -cn --arg a "$T/one/index.html" '{tool_name:"mcp__claude-artifacts__publish_files",tool_input:{files:[{as:"index.html",path:$a}]}}')" deny
mcp "publish_version 변경 문서(doctype·캡처 있음) 허용" "$(jq -cn --arg m "$M" '{tool_name:"mcp__claude-artifacts__publish_version",tool_input:{content:("<!DOCTYPE html>" + $m + "<p>a</p><img src=\"a.png\" alt=\"이전 화면\"><img src=\"b.png\" alt=\"이후 화면\">")}}')" allow
expect "orca 경로 개요는 링크한 상세 장과 함께 검사" "orca artifacts share $T/index.html" allow
echo "통과 $pass · 실패 $fail"; [ "$fail" = 0 ]
