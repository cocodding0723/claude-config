#!/usr/bin/env bash
# board-stage 시험: 임시 beads 작업판과 임시 기록 폴더만 씀. 판정 경우는 tests/board_flow 의 표, 여기는 도구가 카드에 실제로 적는 것만 봄.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
BIN="$HERE/../../board/bin/board-stage"
LIB="$HERE/../../board/lib"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/bstage-test.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export BOARD_DIR="$SB/board" LRM_HUB_DIR="$SB/hub" BD_LAST_TOUCHED_FALLBACK=0 LRM_STATE_DOC=off
mkdir -p "$BOARD_DIR" "$LRM_HUB_DIR" && cd "$BOARD_DIR" && git init -q && bd init --quiet >/dev/null 2>&1 || { echo "bd init 실패"; exit 1; }
expect() { local name=$1 want=$2; shift 2; "$@" >"$SB/out" 2>&1; local got=$?; [ "$got" = "$want" ] && ok "$name" || ko "$name" "종료 $got(기대 $want): $(head -c 300 "$SB/out")"; }
labels() { bd show "$1" --json | jq -r '(if type=="array" then .[0] else . end).labels // [] | sort | join(",")'; }
planid() { python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import board_flow; print(board_flow.plan_id(sys.argv[2]))' "$LIB" "$1"; }

E=$(bd create "[LRM-1] 결말 개선" -t epic --labels "feature:end,flow:v1" --json | jq -r .id)
expect "접수 칸이 비면 이해로 못 넘어감(2)" 2 "$BIN" "$E" understand co
grep -q '목표' "$SB/out" && grep -q '확인 방법' "$SB/out" && ok "거부 안내가 비어 있는 칸을 알려 줌" || ko "접수 안내" "$(cat "$SB/out")"
bd update "$E" -d $'- 목표: 마지막 날 시작해도 결말이 열린다\n- 확인 방법: 마지막 날 세이브로 시작해 그 장면이 열리는 캡처\n- 범위 밖: 다른 결말' >/dev/null
expect "크기를 안 정하면 못 넘어감(2)" 2 "$BIN" "$E" understand co
expect "--size 로 크기를 정하며 이해로" 0 "$BIN" "$E" understand co --size normal --note "기획 대조 시작"
[ "$(labels "$E")" = "feature:end,flow:v1,size:normal,stage:understand" ] && ok "카드에 크기와 단계 label 이 붙음" || ko "label" "$(labels "$E")"
bd comments "$E" --json | jq -r '.[].text' | grep -q '단계: 1 이해 — 기획 대조 시작' && ok "단계가 바뀐 것과 한 줄 메모가 코멘트로 남음" || ko "코멘트" "$(bd comments "$E" --json | jq -r '.[].text')"
expect "번호로도 옮김(2 = 설계)" 0 "$BIN" "$E" 2 co
[ "$(labels "$E")" = "feature:end,flow:v1,size:normal,stage:design" ] && ok "단계 label 은 하나만 남음" || ko "단계 하나" "$(labels "$E")"
expect "보통 크기는 계획 승인 없이 구현으로(12-01)" 0 "$BIN" "$E" build co
printf '{"decision_id":"%s","ts":"9.1","form_kind":"decide","options":{"1":"승인","2":"수정 요청"}}\n' "$(planid "$E")" > "$LRM_HUB_DIR/slack-sent.jsonl"
printf '{"type":"button","decision_id":"%s","parent_ts":"9.1","action":"pick","pick":1,"source":"slack"}\n' "$(planid "$E")" > "$LRM_HUB_DIR/slack-inbox.jsonl"
expect "사용자가 승인하면 구현으로" 0 "$BIN" "$E" 구현 co
expect "검수 단계는 손으로 못 옮김(2)" 2 "$BIN" "$E" review co
# 크기를 낮추면 계획 승인을 건너뛰게 되므로 코디네이터 혼자 못 낮춤. 사용자 원문을 함께 줄 때만
expect "보통에서 작음으로 낮추기는 사용자 원문 없이 거부(2)" 2 "$BIN" "$E" build co --size small
grep -q -- '--user-said' "$SB/out" && ok "거부 안내가 낮추는 법을 알려 줌" || ko "낮추기 안내" "$(cat "$SB/out")"
expect "사용자 원문을 함께 주면 낮춤" 0 "$BIN" "$E" build co --size small --user-said "이건 문구만 바꾸는 거라 작게 가자"
bd comments "$E" --json | jq -r '.[].text' | grep -q '크기 변경: 보통 → 작음 (사용자 원문: 이건 문구만 바꾸는 거라 작게 가자)' && ok "크기를 낮춘 근거가 코멘트로 남음" || ko "낮춘 근거" "$(bd comments "$E" --json | jq -r '.[].text' | tail -2)"
expect "작음에서 보통으로 올리기는 그냥 됨" 0 "$BIN" "$E" build co --size normal
# 단계를 옮기면 상태 문서 생성기를 백그라운드로 부름(가짜 생성기가 받은 카드 id 를 적음)
printf 'import sys\nopen(sys.argv[0] + ".kicked", "a").write(sys.argv[1] + "\\n")\n' > "$SB/gen.py"
LRM_STATE_DOC= LRM_STATE_DOC_GEN="$SB/gen.py" expect "단계 이동 뒤 상태 문서 재생성 신호" 0 "$BIN" "$E" build co
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$SB/gen.py.kicked" ] && break; python3 -c 'import time; time.sleep(0.2)'; done
grep -qx "$E" "$SB/gen.py.kicked" 2>/dev/null && ok "생성기가 기능 카드 id 로 불림" || ko "재생성 신호" "$(cat "$SB/gen.py.kicked" 2>/dev/null)"
"$BIN" "$E" >"$SB/out" 2>&1; RC=$?
[ "$RC" = 0 ] && grep -q '3 구현' "$SB/out" && grep -q '보통' "$SB/out" && grep -q '계획 승인: 됨' "$SB/out" && ok "단계만 물으면 지금 단계·크기·계획 승인 여부를 보여 줌" || ko "조회" "rc=$RC $(cat "$SB/out")"
"$BIN" "$E" --json >"$SB/out" 2>&1
[ "$(jq -r '[.stage,.size,(.plan_approved|tostring),.plan_id]|join(",")' "$SB/out")" = "build,normal,true,$(planid "$E")" ] && ok "--json 조회" || ko "json" "$(cat "$SB/out")"
RID=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import board_flow; print(board_flow.review_id(sys.argv[2]))' "$LIB" "$E")
[ "$(jq -r '[.review_id,(.review_passed|tostring)]|join(",")' "$SB/out")" = "$RID,false" ] && ok "조회가 검수 결정 번호와 통과 여부(아직 안 됨)를 보여 줌" || ko "검수 번호 json" "$(cat "$SB/out")"
printf '{"decision_id":"%s","ts":"7.1","form_kind":"decide","options":{"1":"통과","2":"고칠 점 있음"}}\n' "$RID" >> "$LRM_HUB_DIR/slack-sent.jsonl"
printf '{"type":"button","decision_id":"%s","parent_ts":"7.1","action":"pick","pick":1,"source":"slack"}\n' "$RID" >> "$LRM_HUB_DIR/slack-inbox.jsonl"
"$BIN" "$E" --json >"$SB/out" 2>&1
[ "$(jq -r '.review_passed|tostring' "$SB/out")" = "true" ] && ok "사용자가 1번을 누르면 검수 통과로 보임" || ko "검수 통과 json" "$(cat "$SB/out")"
"$BIN" "$E" >"$SB/out" 2>&1; grep -q "검수 통과: 됨 ($RID" "$SB/out" && ok "글 출력에도 검수 결정 번호가 나옴" || ko "검수 번호 글" "$(cat "$SB/out")"
bd label add "$E" stage:review >/dev/null 2>&1; bd label remove "$E" stage:build >/dev/null 2>&1
expect "검수 대기 중인 기능의 단계는 건드리지 않음(2)" 2 "$BIN" "$E" build co
S=$(bd create "[LRM-2] 문구 수정" -t epic --labels "feature:txt,flow:v1" -d $'- 목표: 문구 오타가 고쳐진다\n- 확인 방법: 화면 캡처' --json | jq -r .id)
expect "작은 일은 접수에서 바로 구현으로" 0 "$BIN" "$S" build co --size small
expect "모르는 단계는 2" 2 "$BIN" "$S" coding co
expect "모르는 크기는 2" 2 "$BIN" "$S" build co --size huge
expect "없는 카드는 2" 2 "$BIN" "no-such-card" build co
T=$(bd create "하위 작업" --parent "$S" --json | jq -r .id)
expect "기능 카드가 아니면 2" 2 "$BIN" "$T" build co

# 사용자가 코디네이터 창에 직접 친 승인·건너뛰기: Slack 버튼 없이도 구현으로 넘어감(글 판정 경우는 tests/board_flow/test_said.py)
export BOARD_CLAUDE_DIRS="$SB/claude"; TDIR="$SB/claude/projects/-w-coord-feat-typed-hub"; mkdir -p "$TDIR"
typed() { python3 -c 'import json,sys,datetime,time; print(json.dumps({"type":"user","timestamp":datetime.datetime.fromtimestamp(time.time()+float(sys.argv[1]),datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),"message":{"role":"user","content":sys.argv[2]}},ensure_ascii=False))' "$1" "$2" >> "$TDIR/s.jsonl"; }
Y=$(bd create "[LRM-3] 창에서 승인" -t epic --labels "feature:typed,flow:v1" -d $'- 목표: 창에서 승인한다\n- 확인 방법: 단계가 구현으로 넘어간다\n- 기능 코디네이터 허브: /w/coord-feat-typed-hub' --json | jq -r .id)
expect "창 승인: 설계까지는 그냥 감" 0 "$BIN" "$Y" design co --size normal
typed 5 "작업 빠르게 진행 ㄱㄱ"
expect "보통 크기는 창 승인 없이도 구현으로(12-01)" 0 "$BIN" "$Y" build co
typed 10 "스킵하고 진행"
expect "사용자가 창에 '스킵하고 진행'이라고 치면 구현으로" 0 "$BIN" "$Y" build co
unset BOARD_CLAUDE_DIRS

previous=build
for stage in intake understand design build verify review ship; do
  bd label remove "$S" "stage:$previous" >/dev/null 2>&1
  bd label add "$S" "stage:$stage" >/dev/null 2>&1
  previous=$stage
  "$BIN" "$S" >"$SB/out" 2>&1
  count=$(grep -c '^- ' "$SB/out")
  [ "$count" -ge 2 ] && [ "$count" -le 4 ] && grep -q '다음 할 일:' "$SB/out" && ok "$stage 조회: 다음 할 일 2~4줄" || ko "$stage 안내" "$(cat "$SB/out")"
done
expect "구현으로 이동하면 다음 할 일 출력" 0 "$BIN" "$S" build co
grep -q '다음 할 일:' "$SB/out" && ok "이동 출력에 다음 할 일 포함" || ko "이동 안내" "$(cat "$SB/out")"
ln -s "$BIN" "$SB/stage-link"
"$SB/stage-link" "$Y" >"$SB/out" 2>&1
grep -q '다음 할 일:' "$SB/out" && ok "설치 링크에서도 저장소 TSV 조회" || ko "링크 안내" "$(cat "$SB/out")"
"$BIN" "$Y" --json | jq -e '.stage == "build" and (has("next") | not)' >/dev/null && ok "JSON 조회 스키마 유지" || ko "JSON 오염" ""

mkdir -p "$SB/tool/bin"
cp "$BIN" "$SB/tool/bin/board-stage"
ln -s "$LIB" "$SB/tool/lib"
COPY="$SB/tool/bin/board-stage"
expect "안내 표 없어도 단계 이동 성공(0)" 0 "$COPY" "$S" verify co
[[ "$(labels "$S")" == *stage:verify* ]] && grep -q '^경고:' "$SB/out" && ! grep -q Traceback "$SB/out" && ok "표 없음: 단계 반영·경고만 출력" || ko "표 없음" "$(cat "$SB/out")"
mkdir "$SB/tool/stage_next.tsv"
expect "안내 표 읽기 실패도 조회 성공(0)" 0 "$COPY" "$S"
[ "$(grep -c '^경고:' "$SB/out")" = 1 ] && ! grep -q Traceback "$SB/out" && ok "읽기 실패: 경고 한 줄" || ko "읽기 실패" "$(cat "$SB/out")"
rmdir "$SB/tool/stage_next.tsv"
printf 'verify\t"승인" 답 확인\nverify\t"미완료 안내\n' > "$SB/tool/stage_next.tsv"
expect "안내 표 따옴표 조회 성공(0)" 0 "$COPY" "$S"
grep -qx -- '- "승인" 답 확인' "$SB/out" && grep -qx -- '- "미완료 안내' "$SB/out" && ok "닫힌·열린 따옴표 원문 보존" || ko "따옴표" "$(cat "$SB/out")"

# 큰 기능 이해 확인: 답 없으면 16 + 카드 1장(가짜 보고 도구는 실제처럼 같은 본문 중복 무시), 다시 쳐도 1장, 2번 답 뒤 새 차수 1장, 1번 답 뒤 통과
printf '%s\n' 'import json, os, sys, time' 'a = sys.argv[1:]' \
  'rec = {"decision_id": a[a.index("--decision-id") + 1], "kind": "decide", "text": a[a.index("--text") + 1], "at": time.time()}' \
  'p = os.path.join(os.environ["LRM_HUB_DIR"], "hub-reports.jsonl")' \
  'old = [json.loads(l) for l in open(p)] if os.path.exists(p) else []' \
  'if any(o["text"] == rec["text"] for o in old): print("중복 무시: 같은 내용이 이미 기록됨"); sys.exit(0)' \
  'open(p, "a").write(json.dumps(rec, ensure_ascii=False) + "\n")' > "$SB/fake-report"
export LRM_HUB_REPORT="$SB/fake-report"
L=$(bd create "[LRM-3] 큰 기능" -t epic --labels "feature:big,flow:v1" -d $'- 목표: 큰 것\n- 확인 방법: 시험\n- 기능 코디네이터 허브: /w/coord-feat-big-hub' --json | jq -r .id)
UND=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import board_flow; print(board_flow.understand_id(sys.argv[2]))' "$LIB" "$L")
cards() { grep -c "\"$UND\"" "$LRM_HUB_DIR/hub-reports.jsonl" 2>/dev/null || echo 0; }
expect "큰 기능도 이해로는 그냥 넘어감" 0 "$BIN" "$L" understand co --size large
expect "이해 확인 답 없으면 설계로 못 넘어감(16)" 16 "$BIN" "$L" design co
grep -q "$UND" "$SB/out" && [ "$(cards)" = 1 ] && ok "이해 확인 카드 기록 1건" || ko "카드 1건" "$(cards) $(cat "$SB/out")"
expect "다시 실행해도 16" 16 "$BIN" "$L" design co
[ "$(cards)" = 1 ] && ok "재실행해도 카드 기록 1건" || ko "재발행" "$(cards)"
expect "구현 직행도 16" 16 "$BIN" "$L" build co
printf '{"decision_id":"%s","ts":"7.1","form_kind":"decide","at":%s,"options":{"1":"확인 => 설계","2":"다시 설명"}}\n' "$UND" "$(( $(date +%s) + 1 ))" >> "$LRM_HUB_DIR/slack-sent.jsonl"
printf '{"type":"button","decision_id":"%s","parent_ts":"7.1","action":"pick","pick":2,"source":"slack"}\n' "$UND" >> "$LRM_HUB_DIR/slack-inbox.jsonl"
expect "2번 답 뒤 다시 실행하면 16" 16 "$BIN" "$L" design co
[ "$(cards)" = 2 ] && grep -q "2번째 이해 확인 요청" "$LRM_HUB_DIR/hub-reports.jsonl" && grep -q "이해 확인 카드를 올림" "$SB/out" && ok "2번 답 뒤 새 차수 카드 1건" || ko "재발행" "$(cards) $(cat "$SB/out")"
printf '{"decision_id":"%s","ts":"8.1","form_kind":"decide","at":%s,"options":{"1":"확인 => 설계","2":"다시 설명"}}\n' "$UND" "$(date +%s)" >> "$LRM_HUB_DIR/slack-sent.jsonl"
printf '{"type":"button","decision_id":"%s","parent_ts":"8.1","action":"pick","pick":1,"source":"slack"}\n' "$UND" >> "$LRM_HUB_DIR/slack-inbox.jsonl"
expect "1번 답 뒤 설계로 넘어감" 0 "$BIN" "$L" design co
[ "$(cards)" = 2 ] && ok "통과 때 카드 추가 없음" || ko "통과 재발행" "$(cards)"
"$BIN" "$L" --json > "$SB/out" 2>&1
jq -e --arg u "$UND" '.understand_id == $u and .understand_confirmed == true' "$SB/out" >/dev/null && ok "조회 JSON 에 이해 확인 번호·답" || ko "조회 JSON" "$(cat "$SB/out")"
printf '{"decision_id":"%s","ts":"9.1","form_kind":"decide","at":%s,"options":{"1":"확인 => 설계","2":"다시 설명"}}\n' "$UND" "$(( $(date +%s) + 2 ))" >> "$LRM_HUB_DIR/slack-sent.jsonl"
expect "설계 이상 진행 중 기능은 답이 없어져도 이동 허용" 0 "$BIN" "$L" design co
[ "$(cards)" = 2 ] && ok "면제 때 카드 추가 없음" || ko "면제 재발행" "$(cards)"
unset LRM_HUB_REPORT

# 구현 동시 상한: 같은 프로젝트의 구현 단계 기능이 상한이면 거부(18) + 끝낼 후보, 사용자 원문이면 넘김. 다른 프로젝트는 따로 셈
printf 'build_limit\t1\nbuild_limit:big\t9\n' > "$SB/sched.tsv"; export BOARD_SCHEDULE="$SB/sched.tsv"
D=$'- 목표: 가\n- 확인 방법: 나'
c1=$(bd create 상한1 -t epic --labels "project:cap,size:small" -d "$D" --json | jq -r .id)
c2=$(bd create 상한2 -t epic --labels "project:cap,size:small" -d "$D" --json | jq -r .id)
c3=$(bd create 상한3 -t epic --labels "project:big,size:small" -d "$D" --json | jq -r .id)
expect "상한 안이면 구현으로" 0 "$BIN" "$c1" build co
expect "상한이면 구현 진입 거부(18)" 18 "$BIN" "$c2" build co
grep -q "끝낼 후보" "$SB/out" && grep -q "$c1" "$SB/out" && ok "거부 안내에 끝낼 후보" || ko "끝낼 후보" "$(cat "$SB/out")"
expect "프로젝트별 상한 덮어쓰기" 0 "$BIN" "$c3" build co
expect "사용자 원문이면 상한을 넘김" 0 "$BIN" "$c2" build co --user-said "이건 급하니 같이 가자"
labels "$c2" | grep -q 'cap:over' && bd comments "$c2" --json | jq -r '.[].text' | grep -q '구현 상한 초과 승인: 0.5/1 (사용자 원문: 이건 급하니 같이 가자)' && ok "넘긴 표시·근거가 카드에 남음" || ko "넘긴 기록" "$(labels "$c2")"
expect "검증에서 구현으로 되돌아가기는 세지 않음" 0 "$BIN" "$c1" verify co
expect "되돌아가기" 0 "$BIN" "$c1" build co
unset BOARD_SCHEDULE

# 동적 상한: 표에 고정 줄이 없으면 자원으로 계산. 남은 메모리가 예비(8GB)뿐이면 진행 중 수 그대로(하한 1), 막힌 기능은 세지 않음, 환경 고정값이 우선
printf 'build_min\t1\nbuild_max\t8\nbuild_mb_per\t4096\nbuild_reserve_mb\t8192\n' > "$SB/dyn.tsv"
export BOARD_SCHEDULE="$SB/dyn.tsv" LRM_UNITY_SLOTS=4 LRM_SYSINFO_JSON='{"avail_mb":8192,"swapouts":0,"load":1,"cores":18}'
d1=$(bd create 동적1 -t epic --labels "project:dyn,size:small" -d "$D" --json | jq -r .id)
d2=$(bd create 동적2 -t epic --labels "project:dyn,size:small" -d "$D" --json | jq -r .id)
k1=$(bd create 동적1-작업 --parent "$d1" --json | jq -r .id); bd update "$k1" --status in_progress >/dev/null
expect "동적 상한 1 안이면 구현으로" 0 "$BIN" "$d1" build co
expect "동적 상한에 닿으면 거부(18)" 18 "$BIN" "$d2" build co
grep -q "메모리 8GB→1" "$SB/out" && ok "거부 안내에 상한 근거(메모리·Unity·부하)" || ko "근거" "$(cat "$SB/out")"
bd update "$d1" --status blocked >/dev/null
expect "막힌 기능은 상한에서 빼고 셈" 0 "$BIN" "$d2" build co
d3=$(bd create 동적3 -t epic --labels "project:dyn,size:small" -d "$D" --json | jq -r .id)
LRM_SYSINFO_JSON='{"avail_mb":99999,"swapouts":0,"load":1,"cores":18}' expect "메모리가 넉넉하면 상한이 늘어남" 0 "$BIN" "$d3" build co
bd label remove "$d3" stage:build >/dev/null 2>&1; bd label add "$d3" stage:intake >/dev/null 2>&1
BOARD_BUILD_LIMIT=1 LRM_SYSINFO_JSON='{"avail_mb":99999,"swapouts":0,"load":1,"cores":18}' expect "환경 고정값이 계산보다 우선" 18 "$BIN" "$d3" build co
unset BOARD_SCHEDULE LRM_UNITY_SLOTS LRM_SYSINFO_JSON

printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
