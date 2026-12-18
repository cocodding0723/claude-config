#!/usr/bin/env bash
# model_for.sh 시험: 실제 표의 역할 줄 형식, 시험용 표로 올림·작성자 제외·한도 대체·오류 종료 코드
# 사용: tests/model_for/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
MF="$HERE/../../hubs/scripts/model_for.sh"
REAL="$HERE/../../hubs/models.tsv"
SB=$(mktemp -d); trap 'rm -rf -- "${SB:?}"' EXIT
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); echo "PASS  $1"; }
ko() { FAIL=$((FAIL + 1)); echo "FAIL  $1 — $2"; }

# 1) 실제 표: 기동 경로가 읽는 역할마다 모델·effort 가 나옴
for r in coord feat-coord plan build review qa doc ops; do
  a=$(bash "$MF" "$r" --args 2>&1); rc=$?
  [[ "$rc" = 0 && "$a" =~ ^(--agent\ codex\ )?--model\ (claude-)?[a-z0-9.-]+\ --effort\ (low|medium|high|xhigh|max)$ ]] && ok "실제 표 $r --args" || ko "실제 표 $r" "rc=$rc $a"
done
up=$(awk -F'\t' '$1=="build" {print $4}' "$REAL")
[ -n "$(awk -F'\t' -v t="${up%%:*}" '$1==t' "$REAL")" ] && ok "실제 표 build 올림 대상 줄 있음(${up%%:*})" || ko "올림 대상" "$up"

# 2) 시험용 표
T="$SB/m.tsv"
printf '# 주석\nbuild\tclaude-sonnet-5-5,claude-opus-5-5\thigh\tbuild-up:size=large,fails=2,reason\t구현\nbuild-up\tclaude-opus-5-5,claude-sonnet-5-5\txhigh\t-\t올림\nreview\tclaude-opus-5-5,claude-fable-5-1,claude-sonnet-5-5\thigh\t-\t리뷰\nold\tclaude-haiku-5-5\t옛 3칸 표\nbadup\tclaude-sonnet-5-5\tlow\tbuild-up:color=red\t조건 오타\n' > "$T"
mf() { LRM_MODELS="$T" bash "$MF" "$@"; }

[ "$(mf build 2>/dev/null)" = claude-sonnet-5-5 ] && ok "기본은 첫 모델" || ko "기본" "$(mf build 2>&1)"
[ "$(mf build --effort)" = high ] && ok "--effort" || ko "--effort" "$(mf build --effort 2>&1)"
[ "$(mf build --args)" = "--model claude-sonnet-5-5 --effort high" ] && ok "--args 조건 없음 → 기본 역할" || ko "--args" "$(mf build --args 2>&1)"
[ "$(mf build --args --size normal --fails 1 2>/dev/null)" = "--model claude-sonnet-5-5 --effort high" ] && ok "조건 미달(normal·실패 1회) → 올리지 않음" || ko "조건 미달" "$(mf build --args --size normal --fails 1 2>&1)"

for c in "--size large" "--fails 2" "--fails 3"; do
  out=$(mf build --args $c 2>"$SB/err")
  [ "$out" = "--model claude-opus-5-5 --effort xhigh" ] && grep -q "^올림: build → build-up" "$SB/err" && ok "올림 $c → build-up + stderr 한 줄" || ko "올림 $c" "$out / $(cat "$SB/err")"
done
out=$(mf build --args --reason "구조 변경 큼" 2>"$SB/err")
[ "$out" = "--model claude-opus-5-5 --effort xhigh" ] && grep -q "사유: 구조 변경 큼" "$SB/err" && ok "올림 --reason: 사유가 stderr 에 남음" || ko "올림 사유" "$out / $(cat "$SB/err")"
[ "$(mf build --all --size large 2>/dev/null)" = "claude-opus-5-5,claude-sonnet-5-5" ] && ok "올림 뒤 --all 은 대상 줄 순서" || ko "올림 --all" "$(mf build --all --size large 2>&1)"
[ "$(mf build --next claude-sonnet-5-5)" = claude-opus-5-5 ] && ok "--next 한도 대체" || ko "--next" "$(mf build --next claude-sonnet-5-5 2>&1)"
mf build --next claude-opus-5-5 >/dev/null 2>&1; rc=$?
[ "$rc" = 3 ] && ok "--next 마지막 → 종료 3" || ko "--next 끝" "rc=$rc"

[ "$(mf review --args --author claude-opus-5-5)" = "--model claude-fable-5-1 --effort high" ] && ok "--author opus → 다른 계열(fable)" || ko "--author opus" "$(mf review --args --author claude-opus-5-5 2>&1)"
[ "$(mf review --author sonnet)" = claude-opus-5-5 ] && ok "--author 계열 이름만 줘도 됨" || ko "--author sonnet" "$(mf review --author sonnet 2>&1)"
mf build-up --author claude-opus-5-5 --all >/dev/null 2>&1 && [ "$(mf build-up --author claude-opus-5-5 --all)" = claude-sonnet-5-5 ] && ok "--author 뒤 남은 순서" || ko "--author 남은 순서" "$(mf build-up --author claude-opus-5-5 --all 2>&1)"
printf 'solo\tclaude-opus-5-5\thigh\t-\t한 줄\n' >> "$T"
mf solo --author claude-opus-5-5 >/dev/null 2>&1; rc=$?
[ "$rc" = 3 ] && ok "다른 계열이 없으면 종료 3" || ko "다른 계열 없음" "rc=$rc"

# 3) 오류: 종료 2 + 원인·조치
chk2() { local name="$1"; shift; out=$(mf "$@" 2>&1); rc=$?; [ "$rc" = 2 ] && [[ "$out" == 오류:*—* ]] && ok "$name → 종료 2" || ko "$name" "rc=$rc $out"; }
chk2 "없는 역할" nope
chk2 "--size 오타" build --size huge
chk2 "--fails 정수 아님" build --fails two
chk2 "값 없는 --author" review --author
chk2 "알 수 없는 인자" build --fast
chk2 "옛 3칸 표 --effort" old --effort
chk2 "올림 조건 오타" badup --args
[ "$(mf old)" = claude-haiku-5-5 ] && ok "옛 3칸 표도 모델 조회는 됨" || ko "옛 표 모델" "$(mf old 2>&1)"
LRM_MODELS="$SB/none.tsv" bash "$MF" build >/dev/null 2>&1; rc=$?
[ "$rc" = 2 ] && ok "표 없음 → 종료 2" || ko "표 없음" "rc=$rc"

# 4) --list·도움말
mf --list | head -1 | grep -q '^역할	모델 순서	effort	올림$' && [ "$(mf --list | grep -c .)" = 7 ] && ok "--list 머리줄 + 역할 줄(주석 제외)" || ko "--list" "$(mf --list)"
bash "$MF" --help | grep -q -- '--args' && ok "--help 에 --args" || ko "--help" "$(bash "$MF" --help)"

# 5) 링크로 불러도 표를 찾음(설치본 ~/.config/lrm-hubs/model_for.sh)
ln -s "$MF" "$SB/model_for.sh"
[ "$(bash "$SB/model_for.sh" coord --effort)" = "$(awk -F'\t' '$1=="coord" {print $3}' "$REAL")" ] && ok "링크 실행 → 저장소 표" || ko "링크 실행" "$(bash "$SB/model_for.sh" coord --effort 2>&1)"

# 12-03 사용자 결정: 기능 코디네이터는 Sonnet, 계획·검수 역할은 Opus
first() { awk -F'\t' -v r="$1" '$1==r {split($2,a,","); print a[1]}' "$REAL"; }
[ "$(first feat-coord)" = claude-sonnet-5-5 ] && [ "$(first plan)" = claude-opus-5-5 ] && [ "$(first review)" = codex/gpt-6.3-astra ] \
  && ok "기능 코디네이터 Sonnet·계획 Opus·검수 astra(12-18)" || ko "12-03 역할 모델" "$(first feat-coord)/$(first plan)/$(first review)"

# 6) 난이도(12-07 결정): 시험용 난이도 표
D="$SB/d.tsv"
printf '# 주석\nbuild\tclaude-haiku-5-5:low\t-\tclaude-opus-5-5:high\nreview\tclaude-sonnet-5-5:high\t-\tclaude-opus-5-5:xhigh\nbad\tnocolon\t-\t-\n' > "$D"
printf 'bad\tclaude-sonnet-5-5\tlow\t-\t칸 오류\n' >> "$T"
md() { LRM_MODELS="$T" LRM_MODEL_DIFFICULTY="$D" bash "$MF" "$@"; }
[ "$(md build --args --difficulty easy)" = "--model claude-haiku-5-5 --effort low" ] && ok "easy → 난이도 칸" || ko "easy" "$(md build --args --difficulty easy 2>&1)"
[ "$(md build --args --difficulty normal)" = "--model claude-sonnet-5-5 --effort high" ] && ok "normal → 역할 줄 그대로" || ko "normal" "$(md build --args --difficulty normal 2>&1)"
[ "$(md build --args)" = "$(md build --args --difficulty normal)" ] && ok "난이도 생략 = normal" || ko "생략" "$(md build --args 2>&1)"
[ "$(md build --all --difficulty easy)" = "claude-haiku-5-5,claude-sonnet-5-5,claude-opus-5-5" ] && ok "난이도 모델 앞 + 역할 순서 이어 씀(한도 대체)" || ko "easy --all" "$(md build --all --difficulty easy 2>&1)"
[ "$(md build --args --difficulty easy --size large 2>/dev/null)" = "--model claude-opus-5-5 --effort xhigh" ] && ok "올림이 난이도보다 우선" || ko "올림 우선" "$(md build --args --difficulty easy --size large 2>&1)"
[ "$(md review --args --difficulty easy --author claude-sonnet-5-5)" = "--model claude-opus-5-5 --effort high" ] && ok "검수 easy 라도 작성자 계열은 건너뜀" || ko "검수 작성자" "$(md review --args --difficulty easy --author claude-sonnet-5-5 2>&1)"
[ "$(md review --args --difficulty hard --author claude-sonnet-5-5)" = "--model claude-opus-5-5 --effort xhigh" ] && ok "검수 hard → Opus xhigh" || ko "검수 hard" "$(md review --args --difficulty hard 2>&1)"
md build --difficulty extreme >/dev/null 2>&1; rc=$?; [ "$rc" = 2 ] && ok "난이도 값 오류 → 종료 2" || ko "난이도 값" "rc=$rc"
md bad --difficulty easy >/dev/null 2>&1; rc=$?; [ "$rc" = 2 ] && ok "난이도 칸 형식 오류 → 종료 2" || ko "칸 형식" "rc=$rc"
# 실제 난이도 표: 역할마다 세 난이도가 형식에 맞고, 기능 코디네이터 hard=Opus·easy=Sonnet
for r in coord feat-coord plan build review qa doc ops; do for d in easy normal hard; do
  a=$(bash "$MF" "$r" --args --difficulty "$d" 2>&1); rc=$?
  [[ "$rc" = 0 && "$a" =~ ^(--agent\ codex\ )?--model\ (claude-)?[a-z0-9.-]+\ --effort\ (low|medium|high|xhigh|max)$ ]] || ko "실제 난이도 표 $r $d" "rc=$rc $a"
done; done; ok "실제 난이도 표 역할 8 × 난이도 3 형식"
[[ "$(bash "$MF" feat-coord --difficulty hard)" = claude-opus-* && "$(bash "$MF" feat-coord --difficulty easy)" = claude-sonnet-* ]] \
  && ok "기능 코디네이터 hard Opus·easy Sonnet(12-07)" || ko "12-07 feat-coord" "$(bash "$MF" feat-coord --difficulty hard)"
# 12-18 오너 결정(항목 889): 에이전트/모델 칸
[ "$(bash "$MF" qa)" = claude-haiku-5-5 ] && ok "qa 기본 Haiku(12-18)" || ko "qa" "$(bash "$MF" qa)"
[ "$(bash "$MF" image --args)" = "--agent codex --model gpt-6.2-sol --effort medium" ] && ok "image → codex" || ko "image" "$(bash "$MF" image --args 2>&1)"
[ "$(bash "$MF" quick --args)" = "--agent copilot --model auto" ] && ok "quick → copilot, effort 생략" || ko "quick" "$(bash "$MF" quick --args 2>&1)"
[ "$(bash "$MF" build --agent)" = claude ] && [ "$(bash "$MF" image --agent)" = codex ] && ok "--agent" || ko "--agent" ""
[ "$(bash "$MF" review --args)" = "--agent codex --model gpt-6.3-astra --effort high" ] && ok "review 기본 Codex astra" || ko "review 기본" "$(bash "$MF" review --args 2>&1)"
[ "$(bash "$MF" review --args --author codex/gpt-6.3-astra)" = "--model claude-fable-5-1 --effort high" ] && ok "--author astra → fable" || ko "--author astra" "$(bash "$MF" review --args --author codex/gpt-6.3-astra 2>&1)"
[ "$(bash "$MF" review --args --author claude-fable-5-1)" = "--agent codex --model gpt-6.3-astra --effort high" ] && ok "--author fable → astra" || ko "--author fable" "$(bash "$MF" review --args --author claude-fable-5-1 2>&1)"
echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
