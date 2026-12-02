#!/bin/bash
# 가짜 claude. --model 값을 FAKE_DIR/claude.log 에 기록하고 FAKE_DIR/plan-<모델> 내용(fail|bad|empty|extra|ok)대로 동작
# 호출 인자는 FAKE_DIR/claude.args 에 인자당 한 줄로 기록(빈 인자는 '<빈값>')
for a in "$@"; do printf '%s\n' "${a:-<빈값>}" >> "${FAKE_DIR:?}/claude.args"; done; echo "---" >> "$FAKE_DIR/claude.args"
echo "${CLAUDE_CONFIG_DIR:-<없음>}" >> "$FAKE_DIR/claude.config"
m=""; allow=""; while [ $# -gt 0 ]; do [ "$1" = --model ] && m="$2"; [ "$1" = --allowedTools ] && allow="$2"; shift; done
stdin=$(cat)
# 회의록 단계(프롬프트에 결과 줄 표시): FAKE_CONF=fail 이면 실행 실패, 아니면 페이지 없음·쓰기 성공. 단계별 허용 도구는 conf.log 에 기록
if [[ "$stdin" == *"@@result@@"* ]]; then
  echo "$allow" >> "$FAKE_DIR/conf.log"
  [ "${FAKE_CONF:-}" = fail ] && { echo "mcp down" >&2; exit 1; }
  case "$allow" in
    *searchConfluence*) echo '@@result@@{"spaceId": "S1", "page": null}' ;;
    *) echo '@@result@@{"status": "ok"}' ;;
  esac
  exit 0
fi
printf '%s' "$stdin" > "${FAKE_DIR:?}/claude.stdin"  # 받은 프롬프트(재료 포함)를 시험이 검사
echo "$m" >> "${FAKE_DIR:?}/claude.log"
N="${FAKE_NAME:?}"
case "$(cat "$FAKE_DIR/plan-$m" 2>/dev/null || echo ok)" in
  noatl) printf '# %s\n\n- **주제 A**\n    - 일 하나\n- **막힌 것**: 없음\n\n(참고: 설명 문장)\n@@atlassian-unavailable@@\n' "$N" ;;
  secret) printf '# %s\n\n- **LRM-123 D-PRIVATE token=FAKE_TEST_SECRET**\n    - 일 하나\n' "$N" ;;
  idtopic) printf '# %s\n\n- **LRM-123 D-PRIVATE 정리** (진행 중)\n    - [LRM-123](https://x/LRM-123) 일 하나\n' "$N" ;;
  authfail) echo "401 Authorization: Bearer FAKE_TEST_SECRET_12345 invalid" >&2; exit 1 ;;
  fail) echo "usage limit reached" >&2; exit 1 ;;
  empty) exit 0 ;;
  bad) echo "초안을 못 씁니다" ;;
  extra) printf '머리말\n# %s\n\n- **주제 A** (진행 중)\n    - 일 하나\n\n# 타인\n\n- 남의 칸\n' "$N" ;;
  *) printf '# %s\n\n- **주제 A** (진행 중)\n    - [LRM-1](https://x/LRM-1) 일 하나\n    - 오늘: 확인\n- **막힌 것**: 없음\n' "$N" ;;
esac
