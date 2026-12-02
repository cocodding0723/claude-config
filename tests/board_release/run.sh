#!/usr/bin/env bash
# board-release·board-claim 자동 해제 시험: 임시 beads 작업판, 가짜 orca. 갱신 시간 기준은 설정 표로 0 시간.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
BIN="$HERE/../../board/bin/board-release"
CLAIM="$HERE/../../board/bin/board-claim"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/brel-test.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export BOARD_DIR="$SB/board" BD_LAST_TOUCHED_FALLBACK=0 BOARD_INCIDENTS="$SB/incidents.jsonl"
mkdir -p "$BOARD_DIR" && cd "$BOARD_DIR" && git init -q && bd init --quiet >/dev/null 2>&1 || { echo "bd init 실패"; exit 1; }
printf 'release_hours\t0\n' > "$SB/sched.tsv"; export BOARD_SCHEDULE="$SB/sched.tsv"
# 가짜 orca: $SB/terms 의 경로마다 연결된 터미널 하나. $SB/orca_fail 이 있으면 실패
cat > "$SB/orca" <<EOS
#!/bin/bash
[ -f "$SB/orca_fail" ] && exit 1
python3 -c 'import json,sys;print(json.dumps({"result":{"truncated":False,"terminals":[{"worktreePath":p.strip(),"connected":True,"orphaned":False} for p in open(sys.argv[1]) if p.strip()]}}))' "$SB/terms"
EOS
chmod +x "$SB/orca"; : > "$SB/terms"; export BOARD_ORCA="$SB/orca"
D=$'## 지시(사용자 원문 + 뒤 지시)\n- 원문: "고쳐줘"'
card() { local i; i=$(bd create "$1" --labels "$2" -d "$D" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'); BD_ACTOR="$3" bd update "$i" --claim >/dev/null; echo "$i"; }
field() { bd show "$1" --json | python3 -c 'import json,sys;d=json.load(sys.stdin);d=d[0] if isinstance(d,list) else d;print(d.get(sys.argv[1]) or "")' "$2"; }
mkdir -p "$SB/ws1" "$SB/ws2" "$SB/gone"

live=$(card live "file:/abs/live/,repo:$SB/ws1" w1); echo "$SB/ws1" > "$SB/terms"
dead=$(card dead "file:/abs/dead/,repo:$SB/ws2" w2)
nolab=$(card nolab "file:/abs/nolab/" w3)
gone=$(card gone "file:/abs/gone/,repo:$SB/gone" w4); rmdir "$SB/gone"
sleep 1
BOARD_SCHEDULE=/dev/null "$BIN" --dry-run --json > "$SB/out" 2>&1
python3 -c 'import json;d=json.load(open("'"$SB/out"'"));assert d["cards"]==[],d' 2>/dev/null && ok "기준 시간(설정 없으면 기본 4시간) 안이면 해제 안 함" || ko "기준 시간" "$(cat "$SB/out")"
touch "$SB/orca_fail"
"$BIN" --json > "$SB/out" 2>&1
python3 -c 'import json;d=json.load(open("'"$SB/out"'"));assert [x["card"] for x in d["cards"]]==["'"$gone"'"],d' && ok "orca 조회 실패면 경로가 사라진 카드만 해제" || ko "orca 실패" "$(cat "$SB/out")"
rm -f "$SB/orca_fail"
"$BIN" --dry-run --json > "$SB/out" 2>&1
python3 -c 'import json;d=json.load(open("'"$SB/out"'"));assert [x["card"] for x in d["cards"]]==["'"$dead"'"],d' && ok "--dry-run: 터미널 없는 카드만 대상" || ko "dry-run" "$(cat "$SB/out")"
[ "$(field "$dead" status)" = in_progress ] && ok "--dry-run 은 바꾸지 않음" || ko "dry-run 변경" ""
"$BIN" sweeper > "$SB/out" 2>&1; rc=$?
[ "$rc" = 0 ] && grep -q "해제: $dead" "$SB/out" && ok "해제 실행" || ko "해제" "rc $rc $(cat "$SB/out")"
[ "$(field "$dead" status)" = open ] && [ -z "$(field "$dead" assignee)" ] && ok "열림·담당 비움" || ko "상태" "$(field "$dead" status) $(field "$dead" assignee)"
[ "$(field "$live" status)" = in_progress ] && ok "터미널 살아 있는 카드는 그대로" || ko "살아 있음" ""
[ "$(field "$nolab" status)" = in_progress ] && ok "경로 label 없는 카드는 모름 → 그대로" || ko "label 없음" ""
grep -q "\"kind\": \"stale_release\".*$dead" "$SB/incidents.jsonl" && ok "사건 기록" || ko "사건 기록" "$(cat "$SB/incidents.jsonl" 2>/dev/null)"
"$BIN" sweeper >/dev/null 2>&1; [ "$(grep -c stale_release "$SB/incidents.jsonl")" = 2 ] && ok "다시 실행해도 같은 카드 중복 해제 없음" || ko "반복" "$(cat "$SB/incidents.jsonl")"

# board-claim: 겹친 카드가 멈춘 조건이면 해제하고 집음, 터미널이 살아 있으면 거부
st=$(card stuck "file:/abs/st/,repo:$SB/ws2" w5); sleep 1
nw=$(bd create new --labels "file:/abs/st/a.cs" -d "$D" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
"$CLAIM" "$nw" w6 >"$SB/out" 2>&1; rc=$?
[ "$rc" = 0 ] && grep -q "자동 해제" "$SB/out" && ok "board-claim 이 멈춘 겹침 카드를 해제하고 집음" || ko "claim 해제" "rc $rc $(cat "$SB/out")"
lv=$(bd create lv --labels "file:/abs/live/x.cs" -d "$D" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
"$CLAIM" "$lv" w7 >/dev/null 2>&1; [ $? = 3 ] && ok "터미널 살아 있는 겹침 카드는 거부(3)" || ko "claim 거부" ""
"$BIN" --help >/dev/null 2>&1 && ok "--help 0" || ko "--help" ""
printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
