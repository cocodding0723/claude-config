#!/usr/bin/env bash
# docs_skeleton.py: 종류별 Claude Docs 골격 생성·read 결과 검사. 픽스처는 실제 read 결과(XML)를 줄인 것.
set -uo pipefail

REPO=$(cd "$(dirname "$0")/../.." && pwd -P)
S="$REPO/skills/doc-kit/scripts/docs_skeleton.py"
FIX="$REPO/tests/doc-kit/fixtures/docs"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
run() { python3 -I "$S" "$@"; }

for k in report change record decide; do
  out=$(run new --kind "$k" --title "시험 제목" --date 2026-12-16) || { ko "new $k" "종료 코드"; continue; }
  n=$(run kinds | python3 -c "import json,sys;print(len(json.load(sys.stdin)['$k']))")
  printf '%s' "$out" | python3 -c "
import json,sys
d=json.load(sys.stdin); c=d['container']['create']; b=c['doc']['blocks']; md=c['doc']['markdown']
assert d['batch']==[] and c['name']=='시험 제목'
assert b['asof']=={'type':'date','value':'2026-12-16'} and b['me']['type']=='mention'
p=[k for k in b if b[k]['type']=='pending']
assert len(p)==$n, (len(p), $n)
assert all('<?claude block %s?>'%k in md for k in b)
assert md.index('<?claude block s1?>') < md.index('<?claude block s%d?>'%$n)
" && ok "new $k: 제목·날짜·작성자 + pending ${n}개" || ko "new $k" "payload 모양"
done

run new --kind nope --title x >/dev/null 2>&1 && ko "없는 종류" "성공함" || ok "없는 종류는 실패"

run check --kind report "$FIX/report_filled.xml" >/dev/null && ok "채운 보고서 통과" || ko "채운 보고서" "실패함"
python3 -c "import json;print(json.dumps({'verdict':'allow','data':{'xml':open('$FIX/report_filled.xml').read()}}))" \
  | run check --kind report - >/dev/null && ok "read 응답 JSON 그대로 통과" || ko "read JSON" "실패함"

out=$(run check --kind report "$FIX/report_skeleton.xml"); rc=$?
[ $rc = 1 ] && grep -q "pending 블록이 남음" <<<"$out" && ok "pending 남으면 실패" || ko "pending" "$out"

out=$(run check --kind report "$FIX/freeform.xml"); rc=$?
[ $rc = 1 ] && grep -q "'🙋 결정'" <<<"$out" && grep -q "'일람표'" <<<"$out" && ok "자유 형식 문서는 빠진 절로 실패" || ko "자유 형식" "$out"

short=$(sed 's#<listItem id=.\.123.*</listItem></list>#</list>#' "$FIX/report_filled.xml")
out=$(printf '%s' "$short" | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "3줄 요약이 1줄" <<<"$out" && ok "요약 3줄 미만 실패" || ko "요약 줄 수" "$out"

md=$'## 3줄 요약\n\n1. a\n2. b\n3. c\n\n## 결정1\n\nx\n\n## 근거·용어\n\ny'
out=$(printf '%s' "$md" | run check --kind decide -); rc=$?
[ $rc = 1 ] && grep -q "PUML 도식 0개" <<<"$out" && ok "도식 없는 결정 요청 실패" || ko "도식 없음" "$out"
printf '%s\n\n도식 생략: 숫자 하나만 정하는 결정' "$md" | run check --kind decide - >/dev/null && ok "도식 생략 사유 있으면 통과" || ko "도식 생략" "실패함"
printf '%s\n\n도식 생략:' "$md" | run check --kind decide - >/dev/null && ko "사유 없는 도식 생략" "통과함" || ok "사유 없는 도식 생략은 실패"
printf '%s\n\n<paragraph><text>도식 생략:</text></paragraph><paragraph><text>다음 문단 글자</text></paragraph>' "$md" | run check --kind decide - >/dev/null && ko "다음 블록을 사유로 셈" "통과함" || ok "사유 없는 도식 생략 뒤 블록은 사유 아님"
printf '%s\n\n<paragraph><text>도식 생략:</text><text> 숫자 하나만 정하는 결정</text></paragraph>' "$md" | run check --kind decide - >/dev/null && ok "한 문단 안 사유는 통과" || ko "한 문단 사유" "실패함"
nop=$(sed "s/caption='게시 경로 · PUML'/caption='게시 경로'/" "$FIX/report_filled.xml")
out=$(printf '%s' "$nop" | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "PUML 도식 0개" <<<"$out" && ok "PUML 표식 없는 embed(손 SVG)는 도식 아님" || ko "표식 없는 embed" "$out"
mer=$(sed "s/caption='게시 경로 · PUML'/caption='게시 경로'/; s#</doc>#<codeBlock language='mermaid'>graph TD; A-->B</codeBlock><paragraph>흐름 그림은 HTML 판(/tmp/x.html)에 있다</paragraph></doc>#" "$FIX/report_filled.xml")
printf '%s' "$mer" | run check --kind report - >/dev/null && ko "mermaid·로컬 경로" "통과함" || ok "mermaid·로컬 경로 안내는 도식 아님"
P="$REPO/skills/doc-kit/scripts/puml_widget.py"; SVGF=$(mktemp -t pw).svg
printf '%s' '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><defs/><style>x</style><g class="entity" data-qualified-name="Q"><rect x="1" y="1" width="80" height="30" fill="#F66" style="stroke:#181818;stroke-width:0.5;"/><text x="5" y="20" font-size="14" fill="#000" textLength="40">⚠️ {큐}</text></g><polygon points="1,1,2,2,3,1,1,1" fill="#181818"/></svg>' > "$SVGF"
w=$(python3 -I "$P" x.puml --svg "$SVGF" --title "결론" --caption "이전 구조" --replace s.5 --text "## 구조") || ko "puml_widget" "종료 코드"
printf '%s' "$w" | python3 -c "
import json,sys
b=json.load(sys.stdin)['batch']; c=b[0]['payload']['code']; op=b[1]['payload']['ops'][0]
assert b[0]['engine']=='widget' and c.startswith('export default () => <svg viewBox=\'0 0 760 ')
assert '<style' not in c and '<defs' not in c and '#' not in c.split('aria-label')[1].replace('&#','')
assert \"data-claude-anchor='puml-x'\" in c and 'var(--cds-chart-status-critical)' in c and '&#123;' in c
assert c.count('data-claude-text-id') == 2
assert op['op']=='replace' and op['with']['blocks']['dia']['caption'].endswith('· PUML') and op['with']['from']['content'].startswith('## 구조')
" && ok "puml_widget: 토큰 색·표식·금지 요소 제거·글자 이스케이프" || ko "puml_widget 출력" "$w"
printf '%s' '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><a href="x"><text x="5" y="20" font-size="14">링크 요소</text></a><text x="5" y="60" font-size="14">Title</text><polygon points="1,1,2,2,3,1,1,1" fill="none" style="stroke:#181818;"/><rect x="0" y="0" width="8" height="8" fill="#000000" fill-opacity="0.00000"/><rect x="50" y="50" width="9" height="9" fill="#FFE7E7" style="stroke:none;"/><rect x="70" y="70" width="7" height="7" fill="#181818"/></svg>' > "$SVGF"
w=$(python3 -I "$P" x.puml --svg "$SVGF" --title t --caption c)
printf '%s' "$w" | python3 -c "
import json,sys
c=json.load(sys.stdin)['batch'][0]['payload']['code']
assert '링크 요소' in c and c.count(\"data-claude-text-id='title'\") == 1
assert \"<polygon points='1,1,2,2,3,1,1,1' fill='none' stroke=\" in c
assert \"width='8'\" not in c and \"<rect x='50' y='50' width='9' height='9' fill='var(--cds-chart-status-critical)' fillOpacity='0.12'/>\" in c, c
assert \"<rect x='70' y='70' width='7' height='7' fill='var(--cds-text-primary)'/>\" in c, c
" && ok "puml_widget: 링크 요소 유지·속 빈 화살촉 유지·제목 ID 중복 없음" || ko "puml_widget 링크·화살촉" "$w"
python3 -c "
import sys; sys.path.insert(0, '$REPO/skills/doc-kit/scripts'); from puml_widget import tone
got = {c: tone(c) for c in ('#FFE7E7', '#FFEBE9', '#E3F7E3', '#DAFBE1', '#FEFFDD', '#FFFFAA', '#FFA500', '#181818')}
assert got == {'#FFE7E7': 'critical', '#FFEBE9': 'critical', '#E3F7E3': 'good', '#DAFBE1': 'good', '#FEFFDD': 'note', '#FFFFAA': 'note', '#FFA500': 'warning', '#181818': None}, got
" && ok "puml_widget: 템플릿 옅은 강조색·메모색을 의미 색으로" || ko "puml_widget 색 판정" ""
printf '%s' '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2000 100"><text x="5" y="20" font-size="13">넓음</text></svg>' > "$SVGF"
python3 -I "$P" x.puml --svg "$SVGF" --title t --caption c >/dev/null 2>&1 && ko "넓은 도식" "통과함" || ok "puml_widget: 글자 10.5 미만이면 실패"
rm -f "$SVGF"

# 쉬운 말(12-16 항목 776): report·change 본문의 내부 기호는 실패, 참고 절 안은 허용, 요약 머리말 필수
rep() { printf '## 3줄 요약\n\n1. 무엇: a\n2. 왜: b\n3. 할 일: %s\n\n## 🙋 결정\n\n없음\n\n## 일람표\n\nx\n\n## 구조\n\n도식 생략: 쉬운 말 검사용 입력\n\n## 항목 상세\n\n%s\n\n## 참고\n\n%s\n' "$1" "$2" "$3"; }
rep 없음 "본문" "ctx_ab12 fixup P1 $(printf 'a%.0s' {1..40})" | run check --kind report - >/dev/null && ok "참고 절의 내부 기호는 허용" || ko "참고 허용" "실패함"
for bad in "ctx_ab12 지시" "fixup 커밋" "P1 문제" "D-PRDRAFT 결정" "$(printf 'a%.0s' {1..40}) 커밋" "AAA BBB CCC DDD EEE FFF GGG 약어"; do
  out=$(rep 없음 "$bad" "" | run check --kind report -); rc=$?
  [ $rc = 1 ] && grep -q "쉬운 말" <<<"$out" && ok "본문 내부 기호 실패: ${bad:0:12}" || ko "본문 기호 ${bad:0:12}" "$out"
done
out=$(rep 없음 x "" | sed 's/할 일: 없음/그냥 없음/' | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "머리말" <<<"$out" && ok "요약 셋째 줄 머리말 없으면 실패" || ko "요약 머리말" "$out"
printf '%s\n\n도식 생략: 쉬운 말 검사용 입력' "$md" | run check --kind decide - >/dev/null && ok "decide 는 쉬운 말 머리말 검사 밖" || ko "decide 범위" "실패함"

# 항목 792: PUML 코드 블록 거부·변경 문서 화면 전·후 캡처·검사 기록
export DOC_CHECK_DIR=$(mktemp -d)
chg() { printf '## 3줄 요약\n\n1. 무엇: a\n2. 왜: b\n3. 할 일: 없음\n\n## 먼저 볼 곳\n\nx\n\n## 구조 전·후\n\n<embed caption="이전 구조 · PUML" ref="node/a"/><embed caption="바뀐 구조 · PUML" ref="node/b"/>\n\n## 클래스 변경\n\nx\n\n## 코드 변경\n\nx\n\n## 재사용·신규\n\nx\n\n## 프리팹\n\nx\n\n## 동작·증거\n\n%s\n\n## 미확인·위험\n\nx\n\n## 조정 값\n\n없음\n\n## 🙋 결정\n\n결정 없음\n' "$1"; }
expect_change() { # 이름 증거칸 pass|fail [실패 문구]
  out=$(chg "$2" | run check --kind change -); rc=$?
  if [ "$3" = pass ]; then [ $rc = 0 ] && ok "$1" || ko "$1" "$out"; else [ $rc = 1 ] && grep -q "$4" <<<"$out" && ok "$1" || ko "$1" "$out"; fi
}
expect_change "캡처 없으면 실패" "" fail "화면 캡처 전·후 없음"
expect_change "이전·이후 이미지 통과" "![결산 창 이전](blob/aa) ![결산 창 이후](blob/bb)" pass
expect_change "이전 이미지만이면 후 없음" "<image src='blob/a' alt='이전 화면'/>" fail "화면 캡처 후 없음"
expect_change "PUML 도식 embed 는 캡처 아님" "<embed caption='이전 구조 · PUML' ref='node/c'/><embed caption='이후 구조 · PUML' ref='node/d'/>" fail "화면 캡처"
expect_change "전·후 녹화 하나 통과" "[녹화 전·후](https://x.test/a.mp4)" pass
expect_change "화면 변경 없음 사유 통과" "화면 변경 없음: 번역 키 상수만 바뀜" pass
expect_change "사유 없는 화면 변경 없음 실패" "화면 변경 없음:" fail "화면 캡처"
expect_change "plantuml 코드 블록 실패" "<codeBlock language='plantuml'><text>@startuml</text></codeBlock> 화면 변경 없음: 상수만 바뀜" fail "PUML 이 코드 블록"
expect_change "마크다운 plantuml 펜스 실패" $'```plantuml\nA -> B\n```\n화면 변경 없음: 상수만 바뀜' fail "PUML 이 코드 블록"
fr='"frame":{"slug":"1c014704-79f5-42b9-a61f-b62d1fc6b0c8","url":"https://claude.ai/artifact/4TaJYhqvaEyt45fiic2fUT"}'
chg "화면 변경 없음: 상수만 바뀜" | python3 -c "import json,sys;print(json.dumps({'data':{'xml':sys.stdin.read()},$fr}))" | run check --kind change - >/dev/null
R="$REPO/skills/doc-kit/scripts"
why() { python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;print(d.why('$1'))"; }
[ -z "$(why 4TaJYhqvaEyt45fiic2fUT)" ] && ok "read 응답 frame 으로 통과 기록" || ko "통과 기록" "$(why 4TaJYhqvaEyt45fiic2fUT)"
python3 -I -c "import sys,time;sys.path.insert(0,'$R');import doc_record as d;time.sleep(0.01);d.mark_write(['1c014704-79f5-42b9-a61f-b62d1fc6b0c8'])"
grep -q "판 뒤에 수정됨" <<<"$(why 4TaJYhqvaEyt45fiic2fUT)" && ok "slug 로 수정 표시되면 주소 키도 재검사 요구" || ko "수정 뒤" "$(why 4TaJYhqvaEyt45fiic2fUT)"
chg "" | run check --kind change --doc https://claude.ai/artifact/4TaJYhqvaEyt45fiic2fUT --doc 1c014704-79f5-42b9-a61f-b62d1fc6b0c8 - >/dev/null
grep -q "검사 실패" <<<"$(why 4TaJYhqvaEyt45fiic2fUT)" && ok "--doc 로 실패 기록" || ko "실패 기록" "$(why 4TaJYhqvaEyt45fiic2fUT)"
wout=$(chg "" | run check --kind change --doc https://claude.ai/artifact/onlyshortid01 -); grep -q "WARN" <<<"$wout" && [ -z "$(why onlyshortid01)" ] && ok "slug 모르면 기록 안 남김(경고)" || ko "slug 없음" ""
[ -z "$(why zzzzzzzzzzzz)" ] && ok "Claude Docs 로 안 쓴 문서(HTML 아티팩트)는 기록 요구 없음" || ko "HTML 예외" "$(why zzzzzzzzzzzz)"
python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;d.mark_write(['wrotebutnocheck'])"
grep -q "기록 없음" <<<"$(why wrotebutnocheck)" && ok "Claude Docs 로 쓴 문서는 기록 없으면 사유" || ko "기록 없음" "$(why wrotebutnocheck)"
python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;d.save(['revdoc0001'],[],'change',7);d.mark_write(['revdoc0001'],9)"
python3 -I -c "import sys,time;sys.path.insert(0,'$R');import doc_record as d;time.sleep(0.01);d.save(['revdoc0001'],[],'change',7)"
grep -q "판 뒤에 수정됨" <<<"$(why revdoc0001)" && ok "수정 전 read 파일로 재검사해도 판 번호로 거부" || ko "판 번호" "$(why revdoc0001)"
python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;d.save(['kinddoc001'],[],'record',3)"
grep -q "kind record" <<<"$(why kinddoc001)" && ok "다른 종류로 검사한 기록은 불인정" || ko "종류" "$(why kinddoc001)"
[ "$(python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;print(d.rev(\"<doc node='a' rev='12'>\"))")" = 12 ] && ok "read XML 의 판 번호" || ko "판 번호 읽기" ""

# 오너 점검(12-16 항목 792): 커밋 범위·해시 나열·로컬 경로·세션 ID·빈 칸·영상 없는 녹화
for bad in "origin/dev..HEAD 범위" "a1b2c3d e4f5a6b 커밋" "/Users/me/x.md 파일" "~/.scratch/a 파일" "orca_session_id:e7ba 세션" "스모크 — 진행 중" "결과: 미정" $'결과\n\n?'; do
  out=$(rep 없음 "$bad" "" | run check --kind report -); rc=$?
  [ $rc = 1 ] && grep -Eq "쉬운 말|빈 칸" <<<"$out" && ok "본문 거부: ${bad:0:14}" || ko "본문 거부 ${bad:0:14}" "$out"
done
rep 없음 "결정할 것: A 로 할까?" "" | run check --kind report - >/dev/null && ok "문장 속 물음표는 통과" || ko "문장 물음표" "실패함"
out=$(rep 없음 "<table><row><cell><paragraph>결과</paragraph></cell><cell><paragraph>미정</paragraph></cell></row></table>" "" | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "빈 칸" <<<"$out" && ok "XML 칸 전체 '미정' 실패" || ko "XML 빈 칸" "$out"
rep 없음 "[관련 문서](https://claude.ai/artifact/1c014704-79f5-42b9-a61f-b62d1fc6b0c8) https://x.test/a/1c014704-79f5-42b9-a61f-b62d1fc6b0c9" "" | run check --kind report - >/dev/null && ok "링크 주소 속 UUID 는 세션 번호 아님" || ko "링크 UUID" "실패함"
[ "$(python3 -I -c "import sys;sys.path.insert(0,'$R');import doc_record as d;print(d.doc_rev(\"<doc node='a' rev='7'><text>\\\"rev\\\": 900</text></doc>\"))")" = 7 ] && ok "본문 속 rev 숫자는 판 번호 아님" || ko "doc_rev" ""
rep 없음 "전투 진행 중 앱을 내리면 보상이 사라지던 문제" "" | run check --kind report - >/dev/null && ok "문장 속 '진행 중'은 통과" || ko "문장 진행 중" "실패함"
expect_change "'버전'은 이전 캡처 아님" "![새 버전 이후 화면](blob/a)" fail "화면 캡처 전 없음"
out=$(rep 없음 "에디터 녹화로 확인" "" | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "영상이 없음" <<<"$out" && ok "영상 없는 녹화 언급 실패" || ko "녹화 언급" "$out"
rep 없음 "[에디터 녹화](https://x.test/a.mp4)" "" | run check --kind report - >/dev/null && ok "녹화 영상 링크 있으면 통과" || ko "녹화 링크" "실패함"
rep 없음 "녹화 없음 — 화면 변경 없음" "" | run check --kind report - >/dev/null && ok "녹화 없음 사유는 통과" || ko "녹화 없음" "실패함"

# HTML 게시본도 같은 규칙(content_check)
cc() { python3 -I -c "import sys;sys.path.insert(0,'$R');import content_check as c;print('|'.join(c.fails(sys.stdin.read(),'$1')))"; }
grep -q "화면 캡처" <<<"$(printf '<p>무엇: a</p>' | cc change)" && ok "HTML 변경 문서 캡처 없으면 실패" || ko "HTML 캡처" ""
[ -z "$(printf '<img src="a.png" alt="이전 화면"><img src="b.png" alt="이후 화면">' | cc change)" ] && ok "HTML 이전·이후 img 통과" || ko "HTML img" "$(printf '<img alt="이전 화면"><img alt="이후 화면">' | cc change)"
[ -z "$(printf '<video src="r.mp4" controls></video><p>전·후 녹화</p>' | cc change)" ] && ok "HTML video 뒤 '전·후' 설명 통과" || ko "video 설명" "$(printf '<video src="r.mp4" controls></video><p>전·후 녹화</p>' | cc change)"
[ -z "$(printf '<p>화면 변경 없음: 상수만 바뀜</p><code>public string SessionId</code>' | cc change)" ] && ok "코드 이름 SessionId 는 세션 번호 아님" || ko "SessionId" ""
grep -q "화면 캡처" <<<"$(printf '<p>화면 변경 없음:</p><p>버튼 위치를 옮겼다</p>' | cc change)" && ok "HTML 사유 없는 화면 변경 없음 실패" || ko "HTML 사유" ""
[ -z "$(printf '<p>무엇: a</p><p>/Users/me/a.md</p>' | cc "")" ] && ok "기록·구조안 HTML 은 쉬운 말 검사 밖" || ko "종류 밖" ""
[ -z "$(printf '<p>화면 변경 없음: 상수만 바뀜</p><h2>참고</h2><ul><li>/Users/me/a.md</li><li>a1b2c3d e4f5a6b</li></ul>' | cc change)" ] && ok "HTML 참고 절 안 경로·해시 허용" || ko "HTML 참고 절" "$(printf '<p>화면 변경 없음: 상수만 바뀜</p><h2>참고</h2><ul><li>/Users/me/a.md</li></ul>' | cc change)"
[ -z "$(printf '<p>화면 변경 없음: 상수만 바뀜</p><code class="language-csharp">HP MP ATK DEF SPD CRI EXP</code>' | cc change)" ] && ok "사실 칸 코드 이름은 약어 검사 밖" || ko "사실 칸 약어" ""
grep -q "화면 캡처" <<<"$(printf '<img src="before.svg" alt="이전 구조"><img src="after.svg" alt="이후 구조">' | cc change)" && ok "SVG 구조 도식은 화면 캡처 아님" || ko "SVG 도식" ""
grep -q "로컬 경로" <<<"$(printf '<p>화면 변경 없음: 상수만 바뀜</p><p>/Users/me/a.md</p>' | cc change)" && ok "HTML 본문 로컬 경로 실패" || ko "HTML 경로" ""
[ -z "$(printf '<p>화면 변경 없음: 상수만 바뀜</p><details><summary>참고</summary>/Users/me/a.md</details>' | cc change)" ] && ok "HTML 참고(details) 안 경로는 허용" || ko "HTML details" ""

printf '\n통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
