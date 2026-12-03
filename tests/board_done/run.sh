#!/usr/bin/env bash
# board-done 시험: 임시 beads 작업판만 씀. 실제 ~/orca/board 는 건드리지 않음.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
REPO=$(cd "$HERE/../.." && pwd -P)
BIN="$REPO/board/bin/board-done"
RUN="$REPO/board/bin/board-run"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/bdone-test.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export BOARD_VERIFY=off  # 자가 검증 게이트는 아래 전용 시험에서만 켬
export BOARD_DIR="$SB/board" LRM_HUB_DIR="$SB/hub" BD_LAST_TOUCHED_FALLBACK=0
mkdir -p "$SB/hub"
mkdir -p "$BOARD_DIR" "$SB/ev" && cd "$BOARD_DIR" && git init -q && bd init --quiet >/dev/null 2>&1 \
  || { echo "bd init 실패"; exit 1; }

# 작업자 브랜치 w 가 있는 임시 저장소(Unity 프로젝트 표지 포함: label 없는 카드가 일반 카드로 판정됨). 증거 줄은 commit=<w 끝> 로 묶음
GR="$SB/repo"; git init -q -b main "$GR" && mkdir -p "$GR/ProjectSettings" && : > "$GR/ProjectSettings/ProjectVersion.txt" && git -C "$GR" add -A && git -C "$GR" -c user.name=t -c user.email=t@t commit -q -m init && git -C "$GR" branch w
HEAD_W=$(git -C "$GR" rev-parse w); sleep 1
BL="branch:w,repo:$GR"
new_card() { bd create "$1" --labels "${2:+$2,}$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
claim() { BD_ACTOR="$2" bd update "$1" --claim --json >/dev/null; sleep 1; }
ev() { bd comments add "$1" "evidence:$2 commit=$HEAD_W" >/dev/null; }
status() { bd show "$1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);print((d[0] if isinstance(d,list) else d)["status"])'; }
# 검수 결정 카드 기록(가짜 Slack 기록): sent <번호> <ts> <1번 선택지>, reply <번호> <ts> <source> <pick>
rid() { python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import board_flow; print(board_flow.review_id(sys.argv[2]))' "$REPO/board/lib" "$1"; }
sent() { printf '{"decision_id":"%s","ts":"%s","form_kind":"decide","options":{"1":"%s","2":"고칠 점 있음"}}\n' "$1" "$2" "$3" >> "$SB/hub/slack-sent.jsonl"; }
reply() { printf '{"type":"button","decision_id":"%s","parent_ts":"%s","action":"pick","pick":%s,"source":"%s"}\n' "$1" "$2" "$4" "$3" >> "$SB/hub/slack-inbox.jsonl"; }
# expect <이름> <기대 종료 코드> <명령...>
expect() {
  local name=$1 want=$2; shift 2
  "$@" >"$SB/out" 2>&1; local got=$?
  [ "$got" = "$want" ] && ok "$name" || ko "$name" "종료 $got(기대 $want): $(head -c 300 "$SB/out")"
}

good_compile() { (cd "$GR" && "$RUN" compile --out "$1" -- echo Compilation succeeded >/dev/null 2>&1); }
good_xml() { printf '<?xml version="1.0"?>\n<test-run id="2" total="3" passed="3" failed="0" result="Passed">\n</test-run>\n' > "$1"; }
map_row() { printf '| PSD 레이어 | 프리팹 노드 경로 | 값(위치·크기·색) | 연결 기능(코드 클래스·메서드) | 데이터 출처 |\n|---|---|---|---|---|\n| 예) a | b | c | d | e |\n| 상단/코인 | Canvas/Coin | (1,2) | %s | 지갑 |\n' "$2" > "$1"; }

# 일반 카드
t=$(new_card "일반" kind:task)
expect "집지 않은 카드 거부" 4 "$BIN" "$t" w1
claim "$t" w1
expect "증거 없음 거부" 6 "$BIN" "$t" w1
expect "작업자 불일치 거부" 5 "$BIN" "$t" w2
touch -t 202001010000 "$SB/ev/old.log"; printf 'x' > "$SB/ev/old.log"; touch -t 202001010000 "$SB/ev/old.log"
ev "$t" "compile=$SB/ev/old.log"
good_xml "$SB/ev/t.xml"; ev "$t" "editmode=$SB/ev/t.xml"
expect "claim 이전 증거 거부" 6 "$BIN" "$t" w1
: > "$SB/ev/empty.log"; ev "$t" "compile=$SB/ev/empty.log"
expect "빈 파일 거부" 6 "$BIN" "$t" w1

t2=$(new_card "일반2"); claim "$t2" w1
printf 'Foo.cs(3,1): error CS1002: ; expected\n' > "$SB/ev/bad.log"; ev "$t2" "compile=$SB/ev/bad.log"
good_xml "$SB/ev/t2.xml"; ev "$t2" "editmode=$SB/ev/t2.xml"
expect "컴파일 오류 로그 거부" 7 "$BIN" "$t2" w1
t3=$(new_card "일반3"); claim "$t3" w1
good_compile "$SB/ev/c3.log"; ev "$t3" "compile=$SB/ev/c3.log"
printf '<test-run total="2" failed="1" result="Failed(Child)"></test-run>\n' > "$SB/ev/f.xml"; ev "$t3" "editmode=$SB/ev/f.xml"
expect "EditMode 실패 거부" 7 "$BIN" "$t3" w1

t4=$(new_card "일반4"); claim "$t4" w1
good_compile "$SB/ev/compile4.log"; ev "$t4" "$SB/ev/compile4.log"
good_xml "$SB/ev/editmode4.xml"; bd update "$t4" --notes "evidence:$SB/ev/editmode4.xml commit=$HEAD_W" >/dev/null
expect "dry-run 통과" 0 "$BIN" "$t4" w1 --dry-run
[ "$(status "$t4")" = in_progress ] && ok "dry-run 은 닫지 않음" || ko "dry-run 은 닫지 않음"
"$BIN" "$t4" w1 --json > "$SB/j" 2>/dev/null
python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));assert d["ok"] and d["closed"] and d["kind"]=="task"' "$SB/j" \
  && ok "종류 추정·notes 증거로 닫힘(--json)" || ko "종류 추정·notes 증거로 닫힘(--json)" "$(cat "$SB/j")"
[ "$(status "$t4")" = closed ] && ok "bd 상태 closed" || ko "bd 상태 closed"
expect "이미 닫힌 카드는 0(반복 안전)" 0 "$BIN" "$t4" w1

# 증거 내용: 형식만 맞춘 로그·끊긴 실행·다른 내용·전부 건너뜀 거부
q=$(new_card "내용"); claim "$q" w1; good_xml "$SB/ev/q.xml"; ev "$q" "editmode=$SB/ev/q.xml"
printf 'Compilation succeeded\n' > "$SB/ev/hand.log"; ev "$q" "compile=$SB/ev/hand.log"
expect "손으로 쓴 한 줄 컴파일 로그 거부" 7 "$BIN" "$q" w1 --dry-run
(cd "$GR" && "$RUN" compile --out "$SB/ev/q1.log" -- false >/dev/null 2>&1); ev "$q" "compile=$SB/ev/q1.log"
expect "board-run 종료 1 로그 거부" 7 "$BIN" "$q" w1 --dry-run
(cd "$GR" && echo x > dirty.txt && "$RUN" compile --out "$SB/ev/q2.log" -- true >/dev/null 2>&1; rm -f dirty.txt); ev "$q" "compile=$SB/ev/q2.log"
expect "브랜치 끝과 다른 내용에서 돌린 로그 거부" 7 "$BIN" "$q" w1 --dry-run
good_compile "$SB/ev/q3.log"; ev "$q" "compile=$SB/ev/q3.log"
printf '<test-run>\n' > "$SB/ev/q.xml"
expect "<test-run> 한 줄 xml 거부" 7 "$BIN" "$q" w1 --dry-run
printf '<test-run total="5" passed="0" failed="0" skipped="5" result="Skipped">\n' > "$SB/ev/q.xml"
expect "전부 건너뛴 xml 거부" 7 "$BIN" "$q" w1 --dry-run
good_xml "$SB/ev/qr.xml"; (cd "$GR" && "$RUN" editmode --result "$SB/ev/qr.xml" --out "$SB/ev/qe.log" -- true >/dev/null 2>&1); ev "$q" "editmode=$SB/ev/qe.log"
expect "board-run editmode --result 로그 통과" 0 "$BIN" "$q" w1 --dry-run
printf '<test-run total="9" passed="9" failed="0">\n' > "$SB/ev/qr.xml"
expect "실행 뒤 바뀐 결과 xml 거부" 7 "$BIN" "$q" w1 --dry-run
# 시험 → 커밋 순서: 커밋 전 작업 트리에서 만든 board-run 로그도 같은 내용으로 커밋하면 인정
git -C "$GR" checkout -q w; echo v > "$GR/pre.txt"
(cd "$GR" && "$RUN" compile --out "$SB/ev/pre.log" -- true >/dev/null 2>&1; "$RUN" editmode --result "$SB/ev/qr.xml" --out "$SB/ev/pre-e.log" -- true >/dev/null 2>&1)
sleep 1; git -C "$GR" add pre.txt; git -C "$GR" -c user.name=t -c user.email=t@t commit -q -m pre; NEWW=$(git -C "$GR" rev-parse w); git -C "$GR" checkout -q main
pc=$(new_card "시험 먼저"); claim "$pc" w1
bd comments add "$pc" "evidence:compile=$SB/ev/pre.log commit=$NEWW" >/dev/null; bd comments add "$pc" "evidence:editmode=$SB/ev/pre-e.log commit=$NEWW" >/dev/null
expect "커밋 전에 만든 board-run 증거도 내용이 같으면 통과" 0 "$BIN" "$pc" w1 --dry-run
# 도구 카드(kind:tool): test 증거
tl=$(new_card "도구" kind:tool); claim "$tl" w1
expect "도구 카드 test 증거 없음 거부" 6 "$BIN" "$tl" w1 --dry-run
git -C "$GR" checkout -q w; (cd "$GR" && "$RUN" test --out "$SB/ev/tl.log" -- true >/dev/null 2>&1); git -C "$GR" checkout -q main
bd comments add "$tl" "evidence:test=$SB/ev/tl.log commit=$NEWW" >/dev/null
expect "도구 카드 test 증거 통과" 0 "$BIN" "$tl" w1 --dry-run
git -C "$GR" branch -f w "$HEAD_W"

# 시안 카드
m=$(new_card "시안" kind:mockup); claim "$m" w1
good_compile "$SB/ev/mc.log"; ev "$m" "compile=$SB/ev/mc.log"
good_xml "$SB/ev/mx.xml"; ev "$m" "editmode=$SB/ev/mx.xml"
expect "시안 카드 대응표 없음 거부" 6 "$BIN" "$m" w1
map_row "$SB/ev/map.md" "미정"; ev "$m" "mapping=$SB/ev/map.md"
printf '{"mismatches":0}\n' > "$SB/ev/pd.json"; ev "$m" "prefab-diff=$SB/ev/pd.json"
expect "연결 기능 빈 칸 거부" 7 "$BIN" "$m" w1
"$BIN" "$m" w1 --json > "$SB/j" 2>/dev/null
grep -q '연결 기능 빈 행 1개: 상단/코인' "$SB/j" && ok "원인에 빈 행 이름" || ko "원인에 빈 행 이름" "$(cat "$SB/j")"
map_row "$SB/ev/map.md" "WalletPresenter.OnCoinChanged"
printf '{"mismatches":[{"node":"Canvas/Coin"}]}\n' > "$SB/ev/pd.json"
expect "프리팹 값 불일치 거부" 7 "$BIN" "$m" w1
printf '{"mismatches":0}\n' > "$SB/ev/pd.json"
expect "시안 카드 닫힘" 0 "$BIN" "$m" w1

# 검수 카드 올리기용 가짜 보고 도구(실제 Slack·보고 대기열을 쓰지 않음): 부른 인자를 calls.jsonl 에, 카드를 hub-reports.jsonl 에 적음. FAKE_REPORT_EXIT 로 실패를 흉내
cat > "$SB/hub/hub_report.py" <<'PY'
import json, os, sys, time
a = sys.argv[1:]
hub = os.environ["LRM_HUB_DIR"]
d = {a[i]: a[i + 1] for i in range(len(a) - 1) if a[i].startswith("--")}
with open(os.path.join(hub, "calls.jsonl"), "a") as f:
    f.write(json.dumps(d, ensure_ascii=False) + "\n")
code = int(os.environ.get("FAKE_REPORT_EXIT", "0"))
if code:
    sys.stderr.write("오류: 가짜 거부\n")
    sys.exit(code)
with open(os.path.join(hub, "hub-reports.jsonl"), "a") as f:
    f.write(json.dumps({"decision_id": d["--decision-id"], "kind": "decide", "text": d["--text"], "at": time.time()}, ensure_ascii=False) + "\n")
PY
calls() { [ -f "$SB/hub/calls.jsonl" ] && wc -l < "$SB/hub/calls.jsonl" | tr -d ' ' || echo 0; }

# epic
e=$(bd create "묶음" -t epic --labels "$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
k=$(bd create "하위" --parent "$e" --labels "$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
expect "epic 을 --epic 없이 거부" 4 "$BIN" "$e" lead
expect "하위 카드 열림 거부" 4 "$BIN" --epic "$e" lead
claim "$k" w1; good_compile "$SB/ev/kc.log"; ev "$k" "compile=$SB/ev/kc.log"; good_xml "$SB/ev/kx.xml"; ev "$k" "editmode=$SB/ev/kx.xml"
"$BIN" "$k" w1 >/dev/null 2>&1
expect "촬영·녹화 없음 거부" 6 "$BIN" --epic "$e" lead
printf 'png' > "$SB/ev/s.png"; printf 'mp4' > "$SB/ev/r.mp4"; ev "$e" "$SB/ev/s.png"; ev "$e" "$SB/ev/r.mp4"
expect "검수 판정 없음 거부" 6 "$BIN" --epic "$e" lead
printf '{"verdict":"pass","reviewer_model":"gpt-6-astra","author_model":"GPT-6-astra"}' > "$SB/ev/rv.json"; ev "$e" "review=$SB/ev/rv.json"
expect "검수 모델 = 구현 모델 거부" 7 "$BIN" --epic "$e" lead
printf '{"verdict":"fail","reviewer_model":"claude-fable-5","author_model":"gpt-6-astra","reasons":"버튼 미연결"}' > "$SB/ev/rv.json"
expect "검수 불합격 판정 거부" 7 "$BIN" --epic "$e" lead
printf '{"verdict":"pass","reviewer_model":"claude-fable-5","author_model":"gpt-6-astra"}' > "$SB/ev/rv.json"
expect "epic 닫힘" 0 "$BIN" --epic "$e" lead
grep -q '경고: 검수 카드를 올리지 못함' "$SB/out" && grep -q -- '--ask-review' "$SB/out" && grep -q 'hub_report.py add' "$SB/out" \
  && ok "허브·작업 공간을 못 얻으면 건너뛰고 경고·다시 올리는 명령·직접 올릴 명령을 출력(종료 0)" || ko "허브 모름 경고" "$(cat "$SB/out")"
[ "$(calls)" = 0 ] && ok "허브를 모르면 보고 도구를 부르지 않음" || ko "허브를 모르는데 보고 도구 호출" "$(calls)"
bd show "$e" --json | grep -q '"stage:review"' && ok "닫힌 epic 은 사용자 검수 대기 label" || ko "검수 대기 label"
expect "--user-ok 원문 없으면 2" 2 "$BIN" --epic "$e" lead --user-ok ""
bd show "$e" --json | grep -q 'review:v1' && ok "검수 대기에 들어갈 때 대조 표시 label 이 붙음" || ko "review:v1 label"
RV=$(rid "$e")
expect "검수 카드 답이 없으면 --user-ok 거부(4)" 4 "$BIN" --epic "$e" lead --user-ok "좋아 반영해"
grep -q "$RV" "$SB/out" && grep -q -- '--user-ok-typed' "$SB/out" && ok "거부 글에 번호와 창에 친 통과 안내가 있음" || ko "거부 안내" "$(cat "$SB/out")"
sent "$RV" 1.1 "통과"; reply "$RV" 1.1 terminal 1
expect "터미널에서 남긴 답은 거부(4)" 4 "$BIN" --epic "$e" lead --user-ok "좋아 반영해"
reply "$RV" 1.1 slack 2
expect "'고칠 점' 답은 거부(4)" 4 "$BIN" --epic "$e" lead --user-ok "좋아 반영해"
reply "$RV" 1.1 slack 1; sent "$RV" 2.2 "통과"
expect "검수 카드를 다시 올리면 옛 카드의 통과는 거부(4)" 4 "$BIN" --epic "$e" lead --user-ok "좋아 반영해"
bd show "$e" --json | grep -q '"stage:ship"' && ko "거부했는데 반영 단계로 넘어감" || ok "거부하면 단계가 그대로"
reply "$RV" 2.2 slack 1
expect "--user-ok 로 검수 대기 해제" 0 "$BIN" --epic "$e" lead --user-ok "좋아 반영해"
bd show "$e" --json | grep -q '"stage:review"' && ko "검수 대기 해제" || ok "검수 대기 label 떼짐"
bd show "$e" --json | grep -q '"stage:ship"' && ok "검수 통과 뒤에는 반영 단계 label" || ko "반영 단계 label"

# 검수 카드 자동 올리기·다시 올리기: 기능 카드(label feature:<slug> + 설명의 허브 줄)에서 허브·작업 공간을 얻어 보고 도구를 하위 프로세스로 부름
rw="$SB/coord-feat-rv-hub"
re_=$(bd create "[LRM-9] 우편함" -t epic --labels "feature:rv,$BL" -d "- 기능 코디네이터 허브: $rw" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
sleep 1; printf 'png' > "$SB/ev/s4.png"; printf 'mp4' > "$SB/ev/r4.mp4"; cp "$SB/ev/rv.json" "$SB/ev/rv4.json"; ev "$re_" "$SB/ev/s4.png"; ev "$re_" "$SB/ev/r4.mp4"; ev "$re_" "review=$SB/ev/rv4.json"
RR=$(rid "$re_")
expect "ask-review: 검수 단계가 아니면 거부(4)" 4 "$BIN" --epic "$re_" lead --ask-review
grep -q 'stage:review' "$SB/out" && grep -q '조치' "$SB/out" && ok "ask-review: 거부에 원인·조치" || ko "ask-review 거부 문구" "$(cat "$SB/out")"
[ "$(calls)" = 0 ] && ok "ask-review: 거부하면 보고 도구를 부르지 않음" || ko "거부했는데 호출" "$(calls)"
expect "epic 닫힘(보고 도구 실패 흉내)" 0 env FAKE_REPORT_EXIT=3 BOARD_FEATURE_CLOSE=off "$BIN" --epic "$re_" lead
grep -q '경고: 검수 카드를 올리지 못함' "$SB/out" && grep -q "board-done --epic $re_ lead --ask-review" "$SB/out" && grep -q '종료 3' "$SB/out" \
  && ok "보고 도구가 실패해도 완료 검사는 종료 0, 경고와 다시 올리는 명령 출력" || ko "보고 도구 실패 경고" "$(cat "$SB/out")"
bd show "$re_" --json | grep -q '"stage:review"' && ok "보고 도구가 실패해도 검수 단계로 넘어감" || ko "검수 단계 label"
expect "ask-review: 실패하면 종료 9" 9 env FAKE_REPORT_EXIT=3 "$BIN" --epic "$re_" lead --ask-review
expect "ask-review --dry-run: 올릴 내용만 출력" 0 "$BIN" --epic "$re_" lead --ask-review --dry-run
grep -q "$RR" "$SB/out" && grep -q '우편함 검수' "$SB/out" && ok "dry-run 에 번호·제목·명령이 보임(티켓 머리표 제거)" || ko "dry-run 출력" "$(cat "$SB/out")"
n0=$(calls)
expect "ask-review: 보고 도구가 성공하면 카드를 올림" 0 "$BIN" --epic "$re_" lead --ask-review --review-note "툴팁 위치를 고침"
python3 - "$SB/hub/calls.jsonl" "$RR" "$rw" <<'PY' && ok "ask-review: 결정 번호·허브·작업 공간·1번 통과·추천 1·메모가 보고 도구 인자로 감" || ko "ask-review 인자" "$(tail -1 "$SB/hub/calls.jsonl")"
import json, sys
d = json.loads(open(sys.argv[1]).read().splitlines()[-1])
assert d["--decision-id"] == sys.argv[2] and d["--hub"] == "feat-rv" and d["--ws"] == sys.argv[3] and d["--card"], d
assert d["--kind"] == "decide" and d["--recommend"] == "1" and d["--options"].startswith("1=통과 =>"), d
t = d["--text"].split("\n")
assert t[0] == "우편함 검수" and t[1].startswith("배경: ") and "확인할 것: 툴팁 위치를 고침" in t, t
PY
expect "ask-review: 답 기다리는 카드가 있으면 올리지 않음(종료 0)" 0 "$BIN" --epic "$re_" lead --ask-review
# 수정 카드 모아 올리기: 지난 검수 카드 뒤 '수정 완료:' 코멘트가 있으면 그 뒤에 만든 다른 모델 검수 1건을 요구하고 고친 것을 한 장에
sleep 1; bd comments add "$re_" "수정 완료: $re_.9 툴팁 글자 잘림" >/dev/null
expect "ask-review: 수정 뒤 검수 증거가 낡으면 거부(7)" 7 "$BIN" --epic "$re_" lead --ask-review --dry-run
grep -q '오래됨' "$SB/out" && grep -q '조치' "$SB/out" && ok "ask-review: 낡은 검수 증거 거부에 원인·조치" || ko "낡은 검수 거부 문구" "$(cat "$SB/out")"
sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv5.json"; ev "$re_" "review=$SB/ev/rv5.json"
expect "ask-review: 새 검수 증거가 있으면 모아 올림" 0 "$BIN" --epic "$re_" lead --ask-review --dry-run
grep -q '고친 것: .*툴팁 글자 잘림' "$SB/out" && ok "ask-review: 고친 것이 검수 카드 본문에 모임" || ko "고친 것 모음" "$(cat "$SB/out")"
grep -q '이미 답을 기다리는' "$SB/out" && [ "$(calls)" = $((n0 + 1)) ] && ok "ask-review: 대기열 카드가 있으면 건너뜀" || ko "중복 카드 방지" "$(cat "$SB/out") calls=$(calls)"
# 고칠 점 답을 받은 뒤 다시 올림: 보낸 카드 기록과 사용자 답이 있어야 '답 기다리는 카드' 가 아님. 제목은 앞 카드 그대로
printf '{"decision_id":"%s","ts":"9.1","at":"%s","form_kind":"decide","options":{"1":"통과","2":"고칠 점 있음"}}\n' "$RR" "$(( $(date +%s) + 60 ))" >> "$SB/hub/slack-sent.jsonl"
reply "$RR" 9.1 slack 2
expect "ask-review: 고칠 점 답 뒤 다시 올림" 0 "$BIN" --epic "$re_" lead --ask-review --json
python3 - "$SB/out" "$SB/hub/calls.jsonl" "$RR" <<'PY' && ok "ask-review: --json 에 번호·제목·올림 여부, 제목은 앞 카드 그대로" || ko "ask-review --json" "$(cat "$SB/out")"
import json, sys
o = json.loads(open(sys.argv[1]).read().splitlines()[-1])
r = o["review_card"]
assert r["id"] == sys.argv[3] and r["posted"] is True and not r["skipped"] and not r["failed"], r
last = json.loads(open(sys.argv[2]).read().splitlines()[-1])
assert last["--text"].split("\n")[0] == r["title"] == "우편함 검수", (last, r)
PY
expect "ask-review: --review-note 만 쓰면 2" 2 "$BIN" --epic "$re_" lead --review-note "x"
expect "ask-review: --user-ok 와 함께 쓰면 2" 2 "$BIN" --epic "$re_" lead --ask-review --user-ok "통과"

# epic 게이트: 직접 닫은 하위 카드·board-merge 기록 없는 병합 거부
ME=$(git -C "$GR" rev-parse w)
de=$(bd create "직접 우회" -t epic --labels "branch:w,repo:$GR,base:main" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
dk=$(bd create "하위" --parent "$de" --labels "$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
BD_ACTOR=w1 bd close "$dk" --reason 직접 --force >/dev/null 2>&1
printf 'png' > "$SB/ev/ds.png"; printf 'mp4' > "$SB/ev/dr.mp4"; cp "$SB/ev/rv.json" "$SB/ev/drv.json"; ev "$de" "$SB/ev/ds.png"; ev "$de" "$SB/ev/dr.mp4"; ev "$de" "review=$SB/ev/drv.json"
expect "bd close 로 직접 닫은 하위 카드가 있으면 epic 거부" 4 "$BIN" --epic "$de" lead --dry-run
bd reopen "$dk" >/dev/null 2>&1; claim "$dk" w1; good_compile "$SB/ev/dkc.log"; ev "$dk" "compile=$SB/ev/dkc.log"; good_xml "$SB/ev/dkx.xml"; ev "$dk" "editmode=$SB/ev/dkx.xml"
"$BIN" "$dk" w1 >/dev/null 2>&1
git -C "$GR" checkout -q -b side main; git -C "$GR" -c user.name=t -c user.email=t@t commit -q --allow-empty -m side
git -C "$GR" checkout -q w; git -C "$GR" -c user.name=t -c user.email=t@t merge -q --no-ff -m direct side; git -C "$GR" checkout -q main
HEAD_W=$(git -C "$GR" rev-parse w)
for f in ds.png dr.mp4; do touch "$SB/ev/$f"; done; touch "$SB/ev/drv.json"
ev "$de" "$SB/ev/ds.png"; ev "$de" "$SB/ev/dr.mp4"; ev "$de" "review=$SB/ev/drv.json"
expect "통합 브랜치에 board-merge 기록 없는 병합이 있으면 epic 거부" 4 "$BIN" --epic "$de" lead --dry-run
bd comments add "$dk" "board-merge: $HEAD_W side → w" >/dev/null
expect "병합이 board-merge 로 기록돼 있으면 epic 통과" 0 "$BIN" --epic "$de" lead --dry-run
git -C "$GR" branch -f w "$ME"; HEAD_W=$ME

# 작업 공간 반납: 카드 repo: 폴더가 없으면 epic repo: 에서 브랜치를 읽음
ge=$(bd create "반납" -t epic --labels "branch:w,repo:$GR" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
gk=$(bd create "반납 하위" --parent "$ge" --labels "branch:w,repo:$SB/gone-ws" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'); claim "$gk" w1
good_compile "$SB/ev/gk.log"; ev "$gk" "compile=$SB/ev/gk.log"; good_xml "$SB/ev/gk.xml"; ev "$gk" "editmode=$SB/ev/gk.xml"
expect "반납된 작업 공간 카드도 epic 저장소로 검사" 0 "$BIN" "$gk" w1 --dry-run

# 커밋 묶기
g=$(new_card "커밋"); claim "$g" w1
good_compile "$SB/ev/g.log"; good_xml "$SB/ev/g.xml"
bd comments add "$g" "evidence:compile=$SB/ev/g.log" >/dev/null; ev "$g" "editmode=$SB/ev/g.xml"
expect "commit= 없는 board-run 로그는 로그에 적힌 커밋으로 통과" 0 "$BIN" "$g" w1 --dry-run
bd comments add "$g" "evidence:compile=$SB/ev/g.log commit=$HEAD_W (error CS 0건, 슬롯 조정 뒤 다시 돌림)" >/dev/null
expect "증거 줄 끝의 괄호 메모는 경로로 읽지 않음" 0 "$BIN" "$g" w1 --dry-run
bd comments add "$g" "evidence:compile=$SB/ev/g.log commit=$HEAD_W (4종 7/7). 사전 점검 통과, 묶음 시험 17/17 통과" >/dev/null
expect "commit= 뒤에 이어 쓴 메모(괄호 밖 글 포함)는 경로로 읽지 않음" 0 "$BIN" "$g" w1 --dry-run
bd comments add "$g" "evidence:compile=$SB/ev/g.log commit=$HEAD_W 메모
evidence:editmode=$SB/ev/g.xml commit=$HEAD_W" >/dev/null
expect "메모가 다음 줄의 증거를 삼키지 않음" 0 "$BIN" "$g" w1 --dry-run
git -C "$GR" -c user.name=t -c user.email=t@t commit -q --allow-empty -m next; git -C "$GR" branch -f w HEAD
expect "commit= 이 없어도 브랜치가 앞으로 가면 로그의 이전 커밋으로 거부" 6 "$BIN" "$g" w1
grep -q '낡은 증거' "$SB/out" && ok "거부 사유는 낡은 증거(형식 아님)" || ko "거부 사유" "$(head -c 300 "$SB/out")"
ev "$g" "compile=$SB/ev/g.log"
expect "브랜치가 앞으로 가면 이전 커밋 증거 거부" 6 "$BIN" "$g" w1
git -C "$GR" branch -f w "$HEAD_W"
h=$(bd create "label 없음" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'); claim "$h" w1
expect "branch:·repo: label 없으면 거부" 6 "$BIN" "$h" w1

# 게이트가 직접 컴파일
git -C "$GR" checkout -q w
gc=$(new_card "게이트 컴파일"); claim "$gc" w1
good_compile "$SB/ev/gc.log"; ev "$gc" "compile=$SB/ev/gc.log"; good_xml "$SB/ev/gc.xml"; ev "$gc" "editmode=$SB/ev/gc.xml"
expect "게이트 컴파일 오류면 작업자 로그가 깨끗해도 거부" 7 env BOARD_COMPILE_CMD='echo "A.cs(1,1): error CS0103: x"' "$BIN" "$gc" w1 --dry-run
expect "게이트 컴파일 명령 실패도 거부" 7 env BOARD_COMPILE_CMD='exit 9' "$BIN" "$gc" w1 --dry-run
expect "게이트 컴파일 통과" 0 env BOARD_COMPILE_CMD='echo Compilation succeeded' "$BIN" "$gc" w1 --dry-run
printf '{"%s": {"compile": "exit 3"}}\n' "$GR" > "$BOARD_DIR/repos.json"
expect "repos.json 저장소 compile 설정으로 게이트 컴파일(실패 거부)" 7 "$BIN" "$gc" w1 --dry-run
printf '{"%s": {"compile": "echo ok"}}\n' "$GR" > "$BOARD_DIR/repos.json"
expect "repos.json 저장소 compile 설정 통과" 0 "$BIN" "$gc" w1 --dry-run
rm -f "$BOARD_DIR/repos.json"
"$BIN" "$gc" w1 --dry-run >"$SB/out" 2>&1; grep -q '게이트 컴파일 설정 없음' "$SB/out" && ok "컴파일 설정 없으면 경고" || ko "컴파일 설정 없음 경고"
ls "$BOARD_DIR"/.evidence/"$gc"-compile-*.log >/dev/null 2>&1 && ok "게이트 컴파일 로그를 작업판에 남김" || ko "게이트 컴파일 로그"

# 기능 코디네이터는 검수와 반영이 끝날 때까지 남음: 닫힘 → 검수 통과(--user-ok) → 반영 끝(--shipped) 순서의 마지막에만 정리 실행
printf '#!/bin/bash\necho "$@" > "%s/fc.args"\n' "$SB" > "$SB/fc.sh"
fe=$(bd create "기능 묶음" -t epic --labels "feature:demo,$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
sleep 1; printf 'png' > "$SB/ev/s2.png"; printf 'mp4' > "$SB/ev/r2.mp4"; cp "$SB/ev/rv.json" "$SB/ev/rv2.json"; ev "$fe" "$SB/ev/s2.png"; ev "$fe" "$SB/ev/r2.mp4"; ev "$fe" "review=$SB/ev/rv2.json"
expect "feature: epic 닫힘" 0 env BOARD_FEATURE_CLOSE="$SB/fc.sh" "$BIN" --epic "$fe" lead
sleep 1.5
[ ! -e "$SB/fc.args" ] && ok "epic 이 닫혀도 코디네이터 정리는 아직 실행하지 않음(검수 답을 받을 세션 유지)" || ko "검수 전 정리 실행됨" "$(cat "$SB/fc.args" 2>/dev/null)"
expect "--shipped 는 검수 통과 전에는 거부(4)" 4 env BOARD_FEATURE_CLOSE="$SB/fc.sh" "$BIN" --epic "$fe" lead --shipped "PR #9 병합"
bd label remove "$fe" review:v1 >/dev/null 2>&1   # 대조 표시가 없는 옛 기능: 막지 않고 경고만
expect "feature: 검수 통과 기록(옛 기능은 대조 없이)" 0 env BOARD_FEATURE_CLOSE="$SB/fc.sh" "$BIN" --epic "$fe" lead --user-ok "통과"
grep -q '옛 기능' "$SB/out" && ok "옛 기능은 확인하지 않았다는 경고를 냄" || ko "옛 기능 경고" "$(cat "$SB/out")"
sleep 1.5
[ ! -e "$SB/fc.args" ] && ok "검수 통과만으로는 정리하지 않음(PR·병합이 남음)" || ko "검수 통과에 정리 실행됨" "$(cat "$SB/fc.args" 2>/dev/null)"
expect "--shipped 근거 없으면 2" 2 env BOARD_FEATURE_CLOSE="$SB/fc.sh" "$BIN" --epic "$fe" lead --shipped ""
expect "feature: 반영 끝 기록" 0 env BOARD_FEATURE_CLOSE="$SB/fc.sh" "$BIN" --epic "$fe" lead --shipped "PR #9 병합(abc1234)"

# 창에 친 검수 통과(--user-ok-typed): 완료 검사 뒤 코디네이터 창에 친 '통과'를 세션 기록에서 읽어 기록. Slack 카드 답을 기다리지 않음
TW="$(cd "$SB" && pwd -P)/coord-feat-typed-hub"; TP="$SB/cfg/projects/$(printf '%s' "$TW" | sed 's/[^A-Za-z0-9]/-/g')"; mkdir -p "$TP"
typed_line() { python3 -c 'import json,sys,datetime;print(json.dumps({"type":"user","timestamp":datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),"message":{"role":"user","content":sys.argv[1]}},ensure_ascii=False))' "$1" >> "$TP/s.jsonl"; }
te=$(bd create "창 통과 기능" -t epic --labels "$BL" -d "- 기능 코디네이터 허브: $TW" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
typed_line "통과"   # 완료 검사 전에 친 글은 세지 않음
sleep 1; printf 'png' > "$SB/ev/s3.png"; printf 'mp4' > "$SB/ev/r3.mp4"; cp "$SB/ev/rv.json" "$SB/ev/rv3.json"; printf 'png' > "$SB/ev/old.png"; touch -t 202001010000 "$SB/ev/old.png"
bd comments add "$te" "evidence:$SB/ev/old.png" >/dev/null; bd comments add "$te" "evidence:$SB/ev/r3.mp4" >/dev/null; bd comments add "$te" "evidence:review=$SB/ev/rv3.json" >/dev/null
expect "commit= 없는 촬영 파일이 브랜치 끝 커밋보다 오래되면 거부" 6 env BOARD_CLAUDE_DIRS="$SB/cfg" "$BIN" --epic "$te" lead --dry-run
bd comments add "$te" "evidence:$SB/ev/s3.png" >/dev/null
expect "typed: epic 닫힘(commit= 없는 촬영·녹화·판정 증거)" 0 env BOARD_CLAUDE_DIRS="$SB/cfg" "$BIN" --epic "$te" lead
grep -q -- '--user-ok-typed' "$SB/out" && ok "typed: 닫을 때 창 입력으로 통과하는 법을 알려 줌" || ko "typed: 안내 줄 없음" "$(cat "$SB/out")"
expect "typed: 완료 검사 뒤에 친 통과가 없으면 4" 4 env BOARD_CLAUDE_DIRS="$SB/cfg" "$BIN" --epic "$te" lead --user-ok-typed
expect "typed: --user-ok 와 같이 쓰면 2" 2 env BOARD_CLAUDE_DIRS="$SB/cfg" "$BIN" --epic "$te" lead --user-ok-typed --user-ok "통과"
sleep 1; typed_line "토스트는 나오나?"; typed_line "통과 ㄱㄱ"
expect "typed: 창에 친 통과로 검수 통과 기록" 0 env BOARD_CLAUDE_DIRS="$SB/cfg" "$BIN" --epic "$te" lead --user-ok-typed
bd show "$te" --json | grep -q '"stage:ship"' && ok "typed: 반영 단계 label" || ko "typed: 반영 단계 label 없음"
bd comments "$te" 2>/dev/null | grep -q 'user-ok: (창에 친 글) 통과 ㄱㄱ' && ok "typed: 사용자 원문을 카드에 남김" || ko "typed: 원문 코멘트 없음" "$(bd comments "$te" 2>&1 | tail -3)"
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$SB/fc.args" ] && break; sleep 0.3; done
[ "$(cat "$SB/fc.args" 2>/dev/null)" = "--slug demo --yes" ] && ok "반영이 끝나면 feature_close --slug --yes 실행" || ko "feature_close 연결" "$(cat "$SB/fc.args" 2>/dev/null)"
bd show "$fe" --json | grep -q '"stage:ship"' && ko "반영 단계 label 남음" || ok "반영이 끝나면 단계 label 을 뗌"
bd comments "$fe" --json | grep -q 'shipped: PR #9 병합(abc1234)' && ok "반영 근거가 코멘트로 남음" || ko "반영 근거 코멘트"

# board-run --card: 성공·커밋된 트리면 증거 커밋을 metadata 에 남기고 heartbeat 갱신. 실패·미커밋은 증거 안 남김. 시험 종료 코드는 그대로
bm=$(new_card "beat 연결"); claim "$bm" wb
meta_of() { bd show "$1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);d=d[0] if isinstance(d,list) else d;print((d.get("metadata") or {}).get(sys.argv[1],""))' "$2"; }
hb_of() { bd show "$1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);d=d[0] if isinstance(d,list) else d;print(d.get("heartbeat_at",""))'; }
git -C "$GR" checkout -q w; h0=$(hb_of "$bm"); sleep 1
(cd "$GR" && "$RUN" test --out "$SB/ev/bm1.log" --card "$bm" --actor wb -- true >/dev/null 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(meta_of "$bm" evidence_test)" = "$HEAD_W" ] && [ "$(hb_of "$bm")" \> "$h0" ] && ok "board-run --card: 성공 시 증거 커밋·heartbeat 기록" || ko "board-run --card 성공" "rc=$rc ev=$(meta_of "$bm" evidence_test)"
bd comments "$bm" 2>/dev/null | tr -d '\n' | tr -s ' ' | grep -q "evidence:test=.*bm1.log commit=$HEAD_W" && ok "board-run --card: 증거 줄을 카드 코멘트에도 남김(옮겨 달 필요 없음)" || ko "board-run --card 증거 줄" "$(bd comments "$bm" 2>&1 | tail -4)"
bf=$(new_card "beat 실패"); claim "$bf" wb
(cd "$GR" && "$RUN" test --out "$SB/ev/bm2.log" --card "$bf" --actor wb -- false >/dev/null 2>&1); rc=$?
[ "$rc" = 1 ] && [ -z "$(meta_of "$bf" evidence_test)" ] && ok "board-run --card: 시험 실패는 증거 안 남기고 종료 코드 유지" || ko "board-run --card 실패" "rc=$rc"
bd comments "$bf" 2>/dev/null | grep -q "evidence:test=" && ko "board-run --card: 실패한 시험의 증거 줄이 남음" || ok "board-run --card: 실패한 시험은 증거 줄도 남기지 않음"
bd2=$(new_card "beat 미커밋"); claim "$bd2" wb
(cd "$GR" && echo x > dirty.txt && "$RUN" test --out "$SB/ev/bm3.log" --card "$bd2" --actor wb -- true >/dev/null 2>&1; rm -f dirty.txt)
[ -z "$(meta_of "$bd2" evidence_test)" ] && ok "board-run --card: 커밋 안 된 트리는 증거 안 남김" || ko "미커밋 증거" ""
(cd "$GR" && "$RUN" test --out "$SB/ev/bm4.log" --card "$bm" -- true >"$SB/out" 2>&1); rc=$?
[ "$rc" = 0 ] && grep -q '경고: --card 에는 --actor' "$SB/out" && ok "board-run --card 만 주면 경고하고 시험은 그대로" || ko "--actor 누락" "rc=$rc"
(cd "$GR" && "$RUN" test --out "$SB/ev/bm5.log" --card "$bm" --actor intruder -- true >"$SB/out" 2>&1); rc=$?
[ "$rc" = 0 ] && grep -q '경고' "$SB/out" && ok "담당 아닌 --actor 는 경고만, 시험 종료 코드 유지" || ko "담당 아님" "rc=$rc $(cat "$SB/out")"
git -C "$GR" checkout -q main

expect "인자 부족은 2" 2 "$BIN" onlyid
expect "--help 는 0" 0 "$BIN" --help
expect "없는 카드는 4" 4 "$BIN" nope-1 w1
expect "작업판 폴더 없음은 3" 3 env BOARD_DIR="$SB/none" "$BIN" x w1

# 검증은 건너뛰지 않음(12-03): --no-capture 없앰. Unity 저장소는 코드만 바뀌어도 캡처·녹화 필요, 도구 저장소의 화면 없는 변경만 자동 생략
gitc() { git -C "$GR" -c user.name=t -c user.email=t@t "$@"; }
gitc checkout -q -b logic main; echo 'class A {}' > "$GR/A.cs"; gitc add -A; gitc commit -q -m logic; HEAD_L=$(git -C "$GR" rev-parse HEAD)
gitc checkout -q -b vis main; mkdir -p "$GR/Assets"; echo p > "$GR/Assets/a.prefab"; gitc add -A; gitc commit -q -m vis; HEAD_V=$(git -C "$GR" rev-parse HEAD); gitc checkout -q main
epic_of() { bd create "$1" -t epic --labels "$2" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
cap_ev() { sleep 1; printf 'png' > "$SB/ev/$1.png"; printf 'mp4' > "$SB/ev/$1.mp4"; bd comments add "$1" "evidence:screenshot=$SB/ev/$1.png commit=$2" >/dev/null; bd comments add "$1" "evidence:recording=$SB/ev/$1.mp4 commit=$2" >/dev/null; }
nc=$(epic_of "화면 파일 변화 없음" "branch:logic,repo:$GR,base:main")
sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv5.json"; bd comments add "$nc" "evidence:review=$SB/ev/rv5.json commit=$HEAD_L" >/dev/null
expect "Unity 기능은 화면 파일 변경이 없어도 캡처 없으면 거부(6)" 6 "$BIN" --epic "$nc" lead --dry-run
expect "--no-capture 는 없앤 옵션(2)" 2 "$BIN" --epic "$nc" lead --no-capture "계산식만 바뀜" --dry-run
grep -q 'board-blocked' "$SB/out" && grep -q '막힘' "$SB/out" && ok "거부 안내가 막힘 처리(board-blocked)를 알려 줌" || ko "막힘 안내" "$(cat "$SB/out")"
cap_ev "$nc" "$HEAD_L"
expect "캡처·녹화를 찍으면 통과" 0 env BOARD_FEATURE_CLOSE=off "$BIN" --epic "$nc" lead

# 지시 장부: 사용자가 코디네이터 창에 직접 친 지시의 처리가 다 적혀야 기능을 닫음(label said:v1 인 기능만)
SAID="$HERE/../../board/bin/board-said"; SDIR="$SB/claude/projects/-w-coord-feat-s-hub"; mkdir -p "$SDIR"
sd=$(bd create "지시 장부" -t epic --labels "branch:logic,repo:$GR,base:main,said:v1" -d $'- 목표: x\n- 기능 코디네이터 허브: /w/coord-feat-s-hub' --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv8.json"; bd comments add "$sd" "evidence:review=$SB/ev/rv8.json commit=$HEAD_L" >/dev/null; cap_ev "$sd" "$HEAD_L"
expect "직접 친 지시가 없으면 통과" 0 env BOARD_CLAUDE_DIRS="$SB/claude" "$BIN" --epic "$sd" lead --dry-run
python3 -c 'import json,datetime,time,sys; open(sys.argv[1],"w").write(json.dumps({"type":"user","timestamp":datetime.datetime.fromtimestamp(time.time()+5,datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),"message":{"role":"user","content":"높이 조금만 더 낮추자"}},ensure_ascii=False)+"\n")' "$SDIR/s.jsonl"
expect "장부에 없는 지시가 있으면 거부(6)" 6 env BOARD_CLAUDE_DIRS="$SB/claude" "$BIN" --epic "$sd" lead --dry-run
grep -q 'board-said' "$SB/out" && ok "거부 안내가 지시 장부 명령을 알려 줌" || ko "장부 안내" "$(cat "$SB/out")"
BOARD_CLAUDE_DIRS="$SB/claude" "$SAID" "$sd" lead --sync >/dev/null 2>&1
expect "장부에 적었어도 처리가 없으면 거부(6)" 6 env BOARD_CLAUDE_DIRS="$SB/claude" "$BIN" --epic "$sd" lead --dry-run
BOARD_CLAUDE_DIRS="$SB/claude" "$SAID" "$sd" lead --mark 1 반영 "카드 x.5" >/dev/null 2>&1
expect "지시마다 처리가 적히면 통과" 0 env BOARD_CLAUDE_DIRS="$SB/claude" "$BIN" --epic "$sd" lead --dry-run

# 잡파일만 다른 tree: 편집기가 만든 .slnx·evidence/ 폴더는 커밋에 없는 새 파일이어도 같은 내용으로 봄. 코드 파일이 섞이면 거부
G2="$SB/repo2"; git init -q -b main "$G2" && printf 'a\n' > "$G2/Code.cs" && printf 's\n' > "$G2/Settings.asset" \
  && git -C "$G2" add -A && git -C "$G2" -c user.name=t -c user.email=t@t commit -q -m init && git -C "$G2" branch n && git -C "$G2" checkout -q n
tcard() { bd create "$1" --labels "kind:tool,branch:n,repo:$G2" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
n1=$(tcard "잡파일"); claim "$n1" wn
mkdir -p "$G2/evidence/c1" && printf 'png' > "$G2/evidence/c1/shot.png" && printf 'x' > "$G2/ws.slnx"
(cd "$G2" && "$RUN" test --out "$SB/ev/n1.log" --card "$n1" --actor wn -- true >/dev/null 2>&1)
[ -n "$(meta_of "$n1" evidence_test)" ] && ok "board-run: 잡파일(.slnx·evidence/)만 있으면 커밋된 내용으로 보고 증거를 카드에 남김" || ko "잡파일인데 증거 안 남김" "$(head -1 "$SB/ev/n1.log")"
expect "잡파일만 다른 증거는 통과" 0 "$BIN" "$n1" wn --dry-run
n2=$(tcard "코드 섞임"); claim "$n2" wn
printf 'b\n' > "$G2/New.cs"
(cd "$G2" && "$RUN" test --out "$SB/ev/n2.log" -- true >/dev/null 2>&1); rm -f "$G2/New.cs"
bd comments add "$n2" "evidence:test=$SB/ev/n2.log" >/dev/null
expect "커밋 안 된 코드 파일이 섞인 증거는 거부" 7 "$BIN" "$n2" wn --dry-run
grep -q '달라진 파일: New.cs' "$SB/out" && ok "거부 안내에 달라진 파일 이름" || ko "달라진 파일 안내 없음" "$(head -c 300 "$SB/out")"
n3=$(tcard "추적 파일 수정"); claim "$n3" wn
printf 'changed-by-tool\n' > "$G2/Settings.asset"
(cd "$G2" && "$RUN" test --out "$SB/ev/n3.log" -- true >/dev/null 2>&1); git -C "$G2" checkout -q -- Settings.asset
bd comments add "$n3" "evidence:test=$SB/ev/n3.log" >/dev/null
expect "추적 파일 수정은 기본으로는 거부" 7 "$BIN" "$n3" wn --dry-run
printf '{"%s": {"evidence_ignore": ["Settings.asset"]}}' "$G2" > "$BOARD_DIR/repos.json"
expect "저장소 설정(evidence_ignore)에 있는 파일의 수정은 통과" 0 "$BIN" "$n3" wn --dry-run
printf 'c\n' > "$G2/Code.cs"
(cd "$G2" && "$RUN" test --out "$SB/ev/n4.log" -- true >/dev/null 2>&1); git -C "$G2" checkout -q -- Code.cs
bd comments add "$n3" "evidence:test=$SB/ev/n4.log" >/dev/null
expect "설정에 없는 코드 수정은 여전히 거부" 7 "$BIN" "$n3" wn --dry-run
rm -f "$BOARD_DIR/repos.json"

# 카드 종류 자동 판정: kind label 이 없으면 브랜치 끝이 Unity 프로젝트인지로 가림. G2 는 표지(ProjectSettings/ProjectVersion.txt)가 없는 도구 저장소
ucard() { bd create "$1" --labels "${2}branch:n,repo:$G2" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
u1=$(ucard "label 없는 도구 저장소 카드" ""); claim "$u1" wn
expect "label 없는 도구 저장소 카드: 증거 없으면 거부" 6 "$BIN" "$u1" wn --dry-run
grep -q 'evidence:test 줄 없음' "$SB/out" && ! grep -q 'editmode\|compile' "$SB/out" && ok "label 없는 도구 저장소 카드: Unity 증거가 아니라 test 증거를 요구" || ko "도구 저장소 요구 증거" "$(head -c 300 "$SB/out")"
(cd "$G2" && "$RUN" test --out "$SB/ev/u1.log" --card "$u1" --actor wn -- true >/dev/null 2>&1)
expect "label 없는 도구 저장소 카드: test 증거로 통과" 0 "$BIN" "$u1" wn --dry-run
u2=$(ucard "kind:task 로 적은 카드" "kind:task,"); claim "$u2" wn
expect "kind:task 를 적으면 도구 저장소여도 일반 카드" 6 "$BIN" "$u2" wn --dry-run
grep -q 'evidence:editmode 줄 없음' "$SB/out" && ok "kind:task: 컴파일·EditMode 증거 요구" || ko "kind:task 요구 증거" "$(head -c 300 "$SB/out")"

# 수정 카드(kind:fix): 검수 단계 기능의 하위 카드. 시험·캡처 증거만 보고 다른 모델 검수는 요구하지 않음. 검수 카드는 올리지 않음
fx_epic=$(epic_of "검수 중 기능" "branch:logic,repo:$GR,base:main,flow:v1,stage:review,size:normal")
fx_pre=$(epic_of "구현 중 기능" "branch:logic,repo:$GR,base:main,flow:v1,stage:build,size:normal")
fx_card() { bd create "$1" --parent "$2" --labels "kind:fix,branch:$3,repo:$GR${4:+,$4}" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
fx_ev() { (git -C "$GR" checkout -q "$2" && cd "$GR" && "$RUN" compile --out "$SB/ev/$1-c.log" -- echo Compilation succeeded >/dev/null 2>&1); git -C "$GR" checkout -q main
  good_xml "$SB/ev/$1-e.xml"; bd comments add "$1" "evidence:compile=$SB/ev/$1-c.log" >/dev/null; bd comments add "$1" "evidence:editmode=$SB/ev/$1-e.xml commit=$3" >/dev/null; }
f1=$(fx_card "툴팁 위치 수정" "$fx_epic" logic "stage:review,size:normal,flow:v1,review:v1"); claim "$f1" wf; fx_ev "$f1" logic "$HEAD_L"
expect "fix: 캡처 없으면 거부(6)" 6 "$BIN" "$f1" wf --dry-run
grep -q 'evidence:screenshot 줄 없음' "$SB/out" && ! grep -q 'evidence:review' "$SB/out" && ok "fix: 캡처는 요구하고 다른 모델 검수는 요구하지 않음" || ko "fix 요구 증거" "$(head -c 300 "$SB/out")"
sleep 1; printf 'png' > "$SB/ev/f1.png"; bd comments add "$f1" "evidence:screenshot=$SB/ev/f1.png commit=$HEAD_L" >/dev/null
n0=$(calls)
expect "fix: review 증거 없이 닫힘" 0 "$BIN" "$f1" wf
grep -q "bd label remove $f1 stage:review" "$SB/out" && grep -q "bd label remove $f1 size:normal" "$SB/out" && ok "fix: 하위 카드의 기능 표시를 경고하고 뗄 명령 안내" || ko "기능 표시 경고" "$(cat "$SB/out")"
left=$(bd show "$f1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);d=d[0] if isinstance(d,list) else d;print(",".join(x for x in d.get("labels") or [] if x.startswith(("stage:","size:")) or x in ("flow:v1","review:v1")))')
[ -z "$left" ] && ok "fix: 닫을 때 물려받은 기능 표시를 뗌" || ko "fix: 물려받은 표시가 남음" "$left"
[ "$(status "$f1")" = closed ] && ok "fix: bd 상태 closed" || ko "fix: 닫히지 않음"
bd comments "$fx_epic" --json | grep -q "수정 완료: $f1 툴팁 위치 수정" && ok "fix: 기능 카드에 수정 완료 코멘트" || ko "fix: 기능 카드 코멘트 없음" "$(bd comments "$fx_epic" 2>&1 | tail -3)"
[ "$(calls)" = "$n0" ] && ok "fix: 검수 카드를 올리지 않음" || ko "fix: 보고 도구 호출됨" "$(calls)"
bd show "$fx_epic" --json | grep -q '"stage:review"' && ok "fix: 기능 단계는 그대로(검수)" || ko "fix: 기능 단계 바뀜"
f2=$(fx_card "검수 전 수정" "$fx_pre" logic); claim "$f2" wf
expect "fix: 기능이 검수 단계가 아니면 거부(2)" 2 "$BIN" "$f2" wf --dry-run
grep -q '거부:' "$SB/out" && grep -q '조치:' "$SB/out" && ok "fix: 거부에 원인·조치" || ko "fix 거부 문구" "$(cat "$SB/out")"
f3=$(bd create "상위 없는 수정" --labels "kind:fix,branch:logic,repo:$GR" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'); claim "$f3" wf
expect "fix: 상위 기능 카드가 없으면 거부(2)" 2 "$BIN" "$f3" wf --dry-run
f4=$(fx_card "로직 수정" "$fx_epic" logic); claim "$f4" wf; fx_ev "$f4" logic "$HEAD_L"
expect "fix: Unity 저장소는 화면 파일 변경이 없어도 캡처 필요(6)" 6 "$BIN" "$f4" wf --dry-run
expect "일반 카드에 --no-capture 는 2" 2 "$BIN" "$u2" wn --no-capture "x" --dry-run

# 작은 기능 빠른 길: review·recording 없이 닫고 반영 단계 + review:batch. 검수는 --review-batch 로 한 장에 모음
labs() { bd show "$1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);d=d[0] if isinstance(d,list) else d;print(",".join(sorted(d.get("labels") or [])))'; }
sm_epic() { bd create "$1" -t epic --labels "feature:$2,size:$3,${4:-$BL}" -d "- 기능 코디네이터 허브: $SB/coord-feat-$2-hub" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
# smbr <브랜치> <파일...>: main 에서 딴 브랜치에 파일을 커밋하고 끝 해시 출력. 작은 기능 다시 판정이 실제 diff 를 봄
smbr() { local b=$1; shift; gitc checkout -q -b "$b" main; for f in "$@"; do mkdir -p "$GR/$(dirname "$f")"; echo "$b" > "$GR/$f"; done; gitc add -A; gitc commit -q -m "$b"; git -C "$GR" rev-parse HEAD; gitc checkout -q main; }
evb() { bd comments add "$1" "evidence:$2 commit=$3" >/dev/null; }
H1=$(smbr sm-a Scripts/Ui/Button.cs); H2=$(smbr sm-b Scripts/Ui/Font.cs Scripts/Ui/FontView.cs)
s1=$(sm_epic "[LRM-1] 버튼 색" sa small "branch:sm-a,repo:$GR,base:main,stage:build"); s2=$(sm_epic "글자 크기" sb small "branch:sm-b,repo:$GR,base:main"); nn=$(sm_epic "보통 기능" sc normal)
sleep 1; printf 'png' > "$SB/ev/sm.png"; evb "$s1" "screenshot=$SB/ev/sm.png" "$H1"; evb "$s2" "screenshot=$SB/ev/sm.png" "$H2"; ev "$nn" "screenshot=$SB/ev/sm.png"

# 작은 기능 다시 판정: size:small 표시만으로는 생략하지 않음. 실제 바뀐 파일이 작음이 아니면 review·recording 을 다시 요구
many_files() { local i; for i in $(seq 1 12); do echo "Scripts/Shop/F$i.cs"; done; }
H3=$(smbr sm-many $(many_files)); H4=$(smbr sm-risk Assets/Save/x.cs)
gitc checkout -q -b sm-mv main; mkdir -p "$GR/Assets/Save"; echo s > "$GR/Assets/Save/Slot.cs"; gitc add -A; gitc commit -q -m s0; RB=$(git -C "$GR" rev-parse HEAD)
mkdir -p "$GR/Scripts"; gitc mv Assets/Save/Slot.cs Scripts/Slot.cs; gitc commit -q -m mv; H5=$(git -C "$GR" rev-parse HEAD); gitc checkout -q main
r1=$(sm_epic "결제 30개" ra small "branch:sm-many,repo:$GR,base:main"); r2=$(sm_epic "저장 1개" rb small "branch:sm-risk,repo:$GR,base:main")
r3=$(sm_epic "기준 없음" rc small "branch:sm-a,repo:$GR"); r4=$(sm_epic "이름 바꾸기" rd small "branch:sm-mv,repo:$GR,base:$RB")
sleep 1; evb "$r1" "screenshot=$SB/ev/sm.png" "$H3"; evb "$r2" "screenshot=$SB/ev/sm.png" "$H4"; evb "$r3" "screenshot=$SB/ev/sm.png" "$H1"; evb "$r4" "screenshot=$SB/ev/sm.png" "$H5"
expect "small 다시 판정: 파일이 많으면 거부(6)" 6 "$BIN" --epic "$r1" lead --dry-run
grep -q 'evidence:review' "$SB/out" && grep -q 'size:small 생략 거부' "$SB/out" && grep -q '파일 12개' "$SB/out" && grep -q '범위를 줄임' "$SB/out" && ok "small 다시 판정: 문구에 판정 이유·조치" || ko "많은 파일 문구" "$(cat "$SB/out")"
expect "small 다시 판정: 위험 경로 1개면 거부(6)" 6 "$BIN" --epic "$r2" lead --dry-run
grep -q '위험 영역' "$SB/out" && grep -q 'evidence:recording' "$SB/out" && ok "small 다시 판정: 위험 영역 이유" || ko "위험 경로 문구" "$(cat "$SB/out")"
expect "small 다시 판정: base: 없으면 거부(6)" 6 "$BIN" --epic "$r3" lead --dry-run
grep -q 'base:' "$SB/out" && ok "small 다시 판정: 기준 없음 이유" || ko "기준 없음 문구" "$(cat "$SB/out")"
expect "small 다시 판정: 이름 바꾸기로 위험 경로를 옮겨도 거부(6)" 6 "$BIN" --epic "$r4" lead --dry-run
grep -q 'assets/save\|Assets/Save' "$SB/out" && ok "small 다시 판정: 옛 이름(위험 경로)을 잡음" || ko "이름 바꾸기 문구" "$(cat "$SB/out")"
BB="$SB/board-broken"; cp -R "$REPO/board" "$BB"; printf 'small_max_files\tx\n' >> "$BB/size_rules.tsv"
expect "size_rules.tsv 깨짐: Fail(3)" 3 "$BB/bin/board-done" --epic "$s1" lead --dry-run
grep -q 'size_rules.tsv' "$SB/out" && grep -q '조치:' "$SB/out" && ok "size_rules.tsv 깨짐: 원인·조치" || ko "규칙 깨짐 문구" "$(cat "$SB/out")"
expect "normal: 검수·녹화 없으면 거부(6)" 6 "$BIN" --epic "$nn" lead
grep -q 'evidence:review' "$SB/out" && grep -q 'evidence:recording' "$SB/out" && ok "normal: review·recording 을 여전히 요구" || ko "normal 요구 증거" "$(cat "$SB/out")"
n0=$(calls)
expect "small: review·recording 없이 닫힘" 0 "$BIN" --epic "$s1" lead
expect "small: 두 번째 기능도 닫힘" 0 "$BIN" --epic "$s2" lead
L=$(labs "$s1")
case ",$L," in *,review:batch,*stage:ship,*) ok "small: 닫으면 stage:ship + review:batch";; *) ko "small 표시" "$L";; esac
case ",$L," in *,stage:review,*) ko "small: 검수 단계로 감" "$L";; *) ok "small: 검수 단계로 가지 않음";; esac
case ",$L," in *,stage:build,*|*,stage:verify,*) ko "small: 옛 단계 남음" "$L";; *) ok "small: 옛 단계 뗌";; esac
[ "$(calls)" = "$n0" ] && ok "small: 검수 카드를 올리지 않음" || ko "small: 보고 도구 호출됨" "$(calls)"
expect "review-batch --dry-run" 0 "$BIN" --review-batch --dry-run
[ "$(calls)" = "$n0" ] && case ",$(labs "$s1")," in *,review:batch,*) true;; *) false;; esac && ok "review-batch --dry-run: 올리지도 표시를 바꾸지도 않음" || ko "dry-run 이 씀" "$(calls) $(labs "$s1")"
expect "--review-batch 와 --epic 을 함께 쓰면 2" 2 "$BIN" --review-batch --epic
expect "review-batch: 한 장으로 올림" 0 "$BIN" --review-batch lead
[ "$(calls)" = $((n0 + 1)) ] && ok "review-batch: 보고 도구 1회" || ko "review-batch 호출 수" "$(calls)"
python3 - "$SB/hub/calls.jsonl" "$s1" "$s2" <<'PY2' && ok "review-batch: 본문에 기능 이름 목록, 결정 카드" || ko "review-batch 인자" "$(tail -1 "$SB/hub/calls.jsonl")"
import json, sys
d = json.loads(open(sys.argv[1]).read().splitlines()[-1])
t = d["--text"]
assert d["--kind"] == "decide" and d["--decision-id"].startswith("D-BTCH"), d
assert "버튼 색" in t and "글자 크기" in t and sys.argv[2] in t and sys.argv[3] in t and "보통 기능" not in t, t
assert t.startswith("작은 기능 2건"), t
assert "`버튼 색`" in t, "기능 이름 백틱 없음: " + t
PY2
for x in "$s1" "$s2"; do L=$(labs "$x"); case ",$L," in *,review:batch,*) ko "review-batch: 표시가 남음" "$L";; *,review:batched,*) ok "review-batch: $x 표시 바뀜";; *) ko "review-batch: batched 없음" "$L";; esac; done
expect "review-batch: 모을 기능이 없으면 0" 0 "$BIN" --review-batch
[ "$(calls)" = $((n0 + 1)) ] && grep -q '모을 기능 없음' "$SB/out" && ok "review-batch: 빈 묶음은 올리지 않음" || ko "빈 묶음" "$(cat "$SB/out")"

# 모아 받기 답 처리: 통과 → 표시 떼고 코멘트, 고칠 점 → stage:review, 답 없음·터미널 대필 → 그대로, --dry-run → 쓰지 않음
bnote() { bd comments "$1" --json | python3 -c 'import json,sys;t=[c.get("text","") for c in json.load(sys.stdin) or [] if c.get("text","").startswith("모아 받기 카드:")];print(t[-1].split()[-1] if t else "")'; }
cmts() { bd comments "$1" --json | python3 -c 'import json,sys;print("\n".join(c.get("text","") for c in json.load(sys.stdin) or []))'; }
BD1=$(bnote "$s1"); BD2=$(bnote "$s2")
[ -n "$BD1" ] && [ "$BD1" = "$BD2" ] && ok "review-batch: 기능 카드에 모아 받기 번호 코멘트" || ko "모아 받기 번호 코멘트" "$BD1/$BD2"
s3=$(sm_epic "아이콘 여백" sd small); s4=$(sm_epic "탭 순서" se small)
for x in "$s3" "$s4"; do bd label add "$x" review:batched >/dev/null; bd label add "$x" stage:ship >/dev/null; done
bd comments add "$s3" "모아 받기 카드: D-BTCHX3" >/dev/null; bd comments add "$s4" "모아 받기 카드: D-BTCHX4" >/dev/null
sent "$BD1" 7.1 "통과"; reply "$BD1" 7.1 terminal 1          # s1·s2: 터미널 대필만
sent D-BTCHX3 7.3 "통과"; reply D-BTCHX3 7.3 slack 1         # s3: 통과
sent D-BTCHX4 7.4 "통과"; reply D-BTCHX4 7.4 slack 2         # s4: 고칠 점 + 스레드 답글
printf '{"type":"thread_reply","decision_id":"D-BTCHX4","parent_ts":"7.4","action":"custom","text":"탭 순서가 반대"}\n' >> "$SB/hub/slack-inbox.jsonl"
expect "batch-answers --dry-run" 0 "$BIN" --review-batch-answers --dry-run --json
case ",$(labs "$s3"),$(labs "$s4")," in *,stage:review,*) ko "dry-run 이 씀" "$(labs "$s4")";; *,review:batched,*review:batched,*) ok "batch-answers --dry-run: 표시를 바꾸지 않음";; *) ko "dry-run 이 씀" "$(labs "$s3")";; esac
python3 -c 'import json,sys;d={a["id"]:a["verdict"] for a in json.load(open(sys.argv[1]))["answers"]};assert d[sys.argv[2]]=="pass" and d[sys.argv[3]]=="fix" and d[sys.argv[4]] is None,d' "$SB/out" "$s3" "$s4" "$s1" && ok "batch-answers --dry-run: 판정 json" || ko "dry-run json" "$(cat "$SB/out")"
expect "batch-answers" 0 "$BIN" --review-batch-answers lead
L=$(labs "$s3"); case ",$L," in *,review:batched,*) ko "통과: 표시가 남음" "$L";; *,stage:ship,*) ok "통과: review:batched 뗌, stage:ship 유지";; *) ko "통과 표시" "$L";; esac
cmts "$s3" | grep -q "user-ok: 모아 받기 D-BTCHX3 통과" && ok "통과: user-ok 코멘트" || ko "통과 코멘트" "$(cmts "$s3")"
L=$(labs "$s4"); case ",$L," in *,review:batched,*|*,stage:ship,*) ko "고칠 점: 표시가 남음" "$L";; *,stage:review,*) ok "고칠 점: stage:review 다시 붙음";; *) ko "고칠 점 표시" "$L";; esac
case ",$L," in *,review:v1,*) ok "고칠 점: review:v1 붙음(스스로 통과 차단)";; *) ko "고칠 점: review:v1 없음" "$L";; esac
cmts "$s4" | grep -q "탭 순서가 반대" && grep -q "kind:fix" "$SB/out" && ok "고칠 점: 답글 코멘트·수정 카드 안내" || ko "고칠 점 코멘트" "$(cmts "$s4"; cat "$SB/out")"
for x in "$s1" "$s2"; do case ",$(labs "$x")," in *,review:batched,*) ok "답 없음·터미널 대필: $x 그대로";; *) ko "터미널 대필을 셈" "$(labs "$x")";; esac; done
expect "--review-batch 와 --review-batch-answers 를 함께 쓰면 2" 2 "$BIN" --review-batch --review-batch-answers

# 모아 받기 5건 이상 → 4건씩 나눠 여러 장(결정 카드 8줄 상한)
n5=$(calls); m=""; for i in 1 2 3 4 5; do x=$(sm_epic "묶음 기능 $i" "m$i" small); bd label add "$x" review:batch >/dev/null; m="$m $x"; done
expect "review-batch: 5건은 2장" 0 "$BIN" --review-batch lead
[ "$(calls)" = $((n5 + 2)) ] && ok "review-batch: 5건 → 카드 2장" || ko "나눠 올리기" "$(calls) vs $n5"
for x in $m; do case ",$(labs "$x")," in *,review:batched,*) :;; *) ko "나눠 올린 뒤 표시" "$x $(labs "$x")";; esac; done

# 검수 판정 json 의 위험 영역 상위 모델·1차 모델 기록(함수 단위)
python3 -B "$REPO/tests/board_done/test_review_meta.py" >"$SB/out" 2>&1 && ok "검수 판정: 위험 영역 상위 모델·1차 모델 기록" || ko "검수 판정 함수 시험" "$(tail -5 "$SB/out")"

# 자가 검증(board-verify): 같은 게이트 판정, 불합격이면 만들 명령, 통과면 verified 기록
VERIFY="$REPO/board/bin/board-verify"
comments() { bd comments "$1" --json | python3 -c 'import json,sys;print("\n".join(c.get("text","") for c in json.load(sys.stdin) or []))'; }
v=$(new_card "자가 검증"); claim "$v" w1
expect "verify: 증거 없으면 6" 6 "$VERIFY" "$v" w1
grep -q "만들기: cd $GR && board-run compile --card $v --actor w1 -- <컴파일 명령>" "$SB/out" && ok "verify: 부족한 증거마다 만들 명령 출력" || ko "verify: 만들 명령" "$(cat "$SB/out")"
grep -q "board-run editmode --result" "$SB/out" && ok "verify: editmode 명령에 --result" || ko "verify: editmode 명령" "$(cat "$SB/out")"
comments "$v" | grep -q '^verified:' && ko "verify: 불합격은 기록 안 함" || ok "verify: 불합격은 기록 안 함"
good_compile "$SB/ev/v.log"; ev "$v" "compile=$SB/ev/v.log"; good_xml "$SB/ev/v.xml"; ev "$v" "editmode=$SB/ev/v.xml"
expect "verify: 통과 0" 0 "$VERIFY" "$v" w1
comments "$v" | grep -q "^verified: $HEAD_W tree=" && ok "verify: 브랜치 끝 해시로 기록" || ko "verify: 기록" "$(comments "$v")"
[ "$(status "$v")" = in_progress ] && ok "verify: 닫지 않음" || ko "verify: 닫지 않음" "$(status "$v")"
g=$(new_card "검증 게이트"); claim "$g" w1; good_compile "$SB/ev/g.log"; ev "$g" "compile=$SB/ev/g.log"; good_xml "$SB/ev/g.xml"; ev "$g" "editmode=$SB/ev/g.xml"
expect "게이트: 검증 기록 없으면 dry-run 도 6" 6 env -u BOARD_VERIFY "$BIN" "$g" w1 --dry-run
grep -q "board-verify $g w1" "$SB/out" && ok "게이트: 조치에 board-verify 명령" || ko "게이트: 조치" "$(cat "$SB/out")"
bd comments add "$g" "verified: 0000000000000 tree=x" >/dev/null
expect "게이트: 다른 커밋 기록은 6" 6 env -u BOARD_VERIFY "$BIN" "$g" w1
expect "게이트: BOARD_VERIFY=off 우회 0" 0 "$BIN" "$g" w1 --dry-run
grep -q '"verify_skip"' "$BOARD_DIR/incidents.jsonl" && ok "게이트: 우회는 사건 기록" || ko "게이트: 우회 사건"
env -u BOARD_VERIFY "$VERIFY" "$g" w1 >/dev/null 2>&1
expect "게이트: 검증 뒤 닫힘 0" 0 env -u BOARD_VERIFY "$BIN" "$g" w1
expect "verify: 인자 없으면 2" 2 "$VERIFY"
expect "verify: --help 0" 0 "$VERIFY" --help

# 도구 저장소: 화면 파일 변경이 없으면 캡처·녹화를 자동으로 요구하지 않음(옵션 없이)
G3="$SB/repo3"; git init -q -b main "$G3" && printf 'a\n' > "$G3/run.sh" && git -C "$G3" add -A && git -C "$G3" -c user.name=t -c user.email=t@t commit -q -m init
git -C "$G3" checkout -q -b t2 && printf 'b\n' >> "$G3/run.sh" && git -C "$G3" -c user.name=t -c user.email=t@t commit -qam t2; H3=$(git -C "$G3" rev-parse HEAD)
te3=$(epic_of "도구 기능" "branch:t2,repo:$G3,base:main"); sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv9.json"; bd comments add "$te3" "evidence:review=$SB/ev/rv9.json commit=$H3" >/dev/null
expect "도구 저장소 화면 없는 변경은 캡처 없이 통과" 0 "$BIN" --epic "$te3" lead --dry-run
te4=$(epic_of "도구 기능 기준 모름" "branch:t2,repo:$G3"); sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv10.json"; bd comments add "$te4" "evidence:review=$SB/ev/rv10.json commit=$H3" >/dev/null
expect "도구 저장소라도 기준 브랜치를 모르면 캡처 필요(6)" 6 "$BIN" --epic "$te4" lead --dry-run

# 화면 작업(label play:화면)은 baseline 과의 이미지 비교 결과(evidence:diff)를 요구
sc=$(epic_of "화면 맞추기" "branch:logic,repo:$GR,base:main,play:화면"); sleep 1; cp "$SB/ev/rv.json" "$SB/ev/rv11.json"
bd comments add "$sc" "evidence:review=$SB/ev/rv11.json commit=$HEAD_L" >/dev/null; cap_ev "$sc" "$HEAD_L"
expect "화면 작업은 비교 결과 없으면 거부(6)" 6 "$BIN" --epic "$sc" lead --dry-run
grep -q 'image_diff' "$SB/out" && ok "화면: 조치가 image_diff 명령을 알려 줌" || ko "화면 조치" "$(cat "$SB/out")"
printf '{"x":1}' > "$SB/ev/bad-diff.json"; bd comments add "$sc" "evidence:diff=$SB/ev/bad-diff.json commit=$HEAD_L" >/dev/null
expect "화면: 비교 결과 형식이 틀리면 거부(7)" 7 "$BIN" --epic "$sc" lead --dry-run
printf '{"changed_regions": 1, "boxes": [[0,0,4,4]]}' > "$SB/ev/diff.json"; bd comments add "$sc" "evidence:diff=$SB/ev/diff.json commit=$HEAD_L" >/dev/null
expect "화면: 비교 결과가 있으면 통과" 0 "$BIN" --epic "$sc" lead --dry-run

# 증거 막힘: board-blocked 가 해결 카드·막힘 표시·결정 요청을 만들고, 해결 카드가 닫히기 전에는 완료 검사가 닫지 않음
BLK="$HERE/../../board/bin/board-blocked"
bw="$SB/coord-feat-bk-hub"
be=$(bd create "[LRM-7] 녹화" -t epic --labels "feature:bk,$BL" -d "- 기능 코디네이터 허브: $bw" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
bk=$(bd create "녹화 카드" --parent "$be" --labels "$BL" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'); claim "$bk" w1
expect "blocked: 로그 없으면 거부(2)" 2 "$BLK" "$bk" w1 --cause "녹화 중 메모리 초과" --log "$SB/none.log" --fix "배치모드로 다시"
printf 'Unity RSS 8.1GB > 상한 8GB, 녹화 중단\n' > "$SB/rec.log"
n0=$(calls)
expect "blocked: 기록함" 0 "$BLK" "$bk" w1 --cause "녹화 중 메모리 초과" --log "$SB/rec.log" --fix "배치모드로 다시 찍기"
bd show "$bk" --json | grep -q '"blocked:evidence"' && ok "blocked: 막힘 표시" || ko "blocked: 표시 없음"
fixc=$(bd list --label "unblocks:$bk" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["id"])')
[ -n "$fixc" ] && ok "blocked: 해결 카드 열림" || ko "blocked: 해결 카드 없음"
[ "$(calls)" = $((n0 + 1)) ] && tail -1 "$SB/hub/calls.jsonl" | grep -q '원인: 녹화 중 메모리 초과' && tail -1 "$SB/hub/calls.jsonl" | grep -q '8GB' && tail -1 "$SB/hub/calls.jsonl" | grep -q '푸는 방법' \
  && ok "blocked: 결정 요청에 원인·로그 근거·푸는 방법" || ko "blocked: 결정 요청" "$(tail -1 "$SB/hub/calls.jsonl")"
good_compile "$SB/ev/bk.log"; ev "$bk" "compile=$SB/ev/bk.log"; good_xml "$SB/ev/bk.xml"; ev "$bk" "editmode=$SB/ev/bk.xml"
expect "blocked: 해결 카드가 열려 있으면 증거가 있어도 닫지 않음(4)" 4 "$BIN" "$bk" w1 --dry-run
bd close "$fixc" >/dev/null 2>&1
expect "blocked: 해결 카드가 닫히면 평소 검사" 0 "$BIN" "$bk" w1
bd show "$bk" --json | grep -q '"blocked:evidence"' && ko "blocked: 닫을 때 표시 남음" || ok "blocked: 닫을 때 막힘 표시 뗌"

echo "통과 $PASS, 실패 $FAIL"; [ "$FAIL" = 0 ]
