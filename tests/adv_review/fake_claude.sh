#!/bin/bash
# 가짜 claude. --model 을 기록. FAKE_FAIL_MODEL 과 같으면 실패. '정리 검수자' 면 정리 권고, '검증한다' 면 검증, 아니면 리뷰 응답
m=""; while [ $# -gt 0 ]; do [ "$1" = --model ] && m="$2"; shift; done
echo "$m" >> "${FAKE_DIR:?}/models.log"
echo "${CLAUDE_CONFIG_DIR:-<없음>}" >> "$FAKE_DIR/claude.config"
{ [ "$m" = "${FAKE_FAIL_MODEL:-}" ] || [ "${FAKE_FAIL_MODEL:-}" = all ]; } && { echo "rate limit" >&2; exit 1; }
in=$(cat)
if printf '%s' "$in" | grep -q "구조 리뷰어"; then printf '%s' "$in" > "$FAKE_DIR/struct.in"; echo '{"structure":[{"file":"A.cs","line":1,"rule":"MVP","title":"View 에 규칙","suggest":"Presenter 로 옮김"}]}'
elif printf '%s' "$in" | grep -q "정리 검수자"; then printf '%s' "$in" > "$FAKE_DIR/tidy.in"; echo '{"tidy":[{"file":"A.cs","line":4,"rule":"이름","title":"동사 사전 위반","suggest":"GetX 로 개명"}]}'
elif printf '%s' "$in" | grep -q "검증한다"; then echo '{"verdicts":[{"index":0,"verdict":"CONFIRMED","reason":"널 경로 실재"},{"index":1,"verdict":"REJECTED","reason":"이미 막음"}]}'
else echo '결과: {"findings":[{"file":"a.cs","line":3,"severity":"high","title":"널 참조","scenario":"x 가 null","fix":"검사 추가"},{"file":"b.cs","line":9,"severity":"low","title":"가짜","scenario":"-","fix":"-"}]}'; fi
