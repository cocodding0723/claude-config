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
printf '%s' "$md" | run check --kind decide - >/dev/null && ok "markdown 결정 요청 통과" || ko "markdown" "실패함"

# 쉬운 말(12-16 항목 776): report·change 본문의 내부 기호는 실패, 참고 절 안은 허용, 요약 머리말 필수
rep() { printf '## 3줄 요약\n\n1. 무엇: a\n2. 왜: b\n3. 할 일: %s\n\n## 🙋 결정\n\n없음\n\n## 일람표\n\nx\n\n## 구조\n\nx\n\n## 항목 상세\n\n%s\n\n## 참고\n\n%s\n' "$1" "$2" "$3"; }
rep 없음 "본문" "ctx_ab12 fixup P1 $(printf 'a%.0s' {1..40})" | run check --kind report - >/dev/null && ok "참고 절의 내부 기호는 허용" || ko "참고 허용" "실패함"
for bad in "ctx_ab12 지시" "fixup 커밋" "P1 문제" "D-PRDRAFT 결정" "$(printf 'a%.0s' {1..40}) 커밋" "AAA BBB CCC DDD EEE FFF GGG 약어"; do
  out=$(rep 없음 "$bad" "" | run check --kind report -); rc=$?
  [ $rc = 1 ] && grep -q "쉬운 말" <<<"$out" && ok "본문 내부 기호 실패: ${bad:0:12}" || ko "본문 기호 ${bad:0:12}" "$out"
done
out=$(rep 없음 x "" | sed 's/할 일: 없음/그냥 없음/' | run check --kind report -); rc=$?
[ $rc = 1 ] && grep -q "머리말" <<<"$out" && ok "요약 셋째 줄 머리말 없으면 실패" || ko "요약 머리말" "$out"
printf '%s' "$md" | run check --kind decide - >/dev/null && ok "decide 는 쉬운 말 머리말 검사 밖" || ko "decide 범위" "실패함"

printf '\n통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
