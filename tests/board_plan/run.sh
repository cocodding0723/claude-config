#!/usr/bin/env bash
# board-plan 시험: 임시 beads 작업판만 씀. 겹침 묶음·의존 제안·--apply·순환.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
BIN="$HERE/../../board/bin/board-plan"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/bplan-test.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export BOARD_DIR="$SB/board" BD_LAST_TOUCHED_FALLBACK=0
mkdir -p "$BOARD_DIR" && cd "$BOARD_DIR" && git init -q && bd init --quiet >/dev/null 2>&1 || { echo "bd init 실패"; exit 1; }
R="$SB/r"; git init -q -b dev "$R"
id() { python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])'; }
ep=$(bd create 기능 -t epic --labels "repo:$R" --json | id)
kid() { bd create "$1" --parent "$ep" --labels "$2" --json | id; }
expect() { local name=$1 want=$2; shift 2; "$@" >"$SB/out" 2>&1; local got=$?; [ "$got" = "$want" ] && ok "$name" || ko "$name" "종료 $got(기대 $want): $(head -c 300 "$SB/out")"; }
jq_() { python3 -c "import json,sys;d=json.load(open('$SB/out'));print($1)"; }

a=$(kid a "file:src/a/"); sleep 1; b=$(kid b "file:src/a/x.cs"); c=$(kid c "file:src/c/")
expect "계획 JSON" 0 "$BIN" "$ep" --json
[ "$(jq_ 'len(d["waves"])')" = 2 ] && ok "겹치는 a·b 는 다른 묶음" || ko "묶음 수" "$(cat "$SB/out")"
[ "$(jq_ 'sorted(d["waves"][0])==sorted(["'"$a"'","'"$c"'"])')" = True ] && ok "1차에 a·c" || ko "1차" "$(cat "$SB/out")"
[ "$(jq_ 'd["suggest"][0]["card"]+" "+d["suggest"][0]["after"]')" = "$b $a" ] && ok "b 가 a 뒤로 가는 의존 제안" || ko "제안" "$(cat "$SB/out")"
expect "사람용 표" 0 "$BIN" "$ep"
grep -q "bd dep add $b $a" "$SB/out" && grep -q '^1차:' "$SB/out" && ok "표에 묶음·명령" || ko "표" "$(cat "$SB/out")"
expect "--apply" 0 "$BIN" "$ep" --apply coord --json
[ "$(jq_ 'len(d["suggest"])')" = 0 ] && [ "$(jq_ 'len(d["applied"])')" = 1 ] && ok "의존을 건 뒤 제안 없음" || ko "--apply" "$(cat "$SB/out")"
expect "다시 실행" 0 "$BIN" "$ep" --json
[ "$(jq_ 'len(d["suggest"])')" = 0 ] && ok "반복 안전" || ko "반복" "$(cat "$SB/out")"
# 간접 의존이 있으면 제안 안 함: d 는 c 뒤, e 는 d 뒤, e 는 c 와 겹침
d=$(kid d "file:src/d/"); e=$(kid e "file:src/c/y.cs"); bd dep add "$d" "$c" >/dev/null; bd dep add "$e" "$d" >/dev/null
expect "간접 의존" 0 "$BIN" "$ep" --json
[ "$(jq_ 'len(d["suggest"])')" = 0 ] && ok "간접 의존이 있으면 제안 안 함" || ko "간접" "$(cat "$SB/out")"
bd close "$b" --force >/dev/null 2>&1
expect "닫힌 카드" 0 "$BIN" "$ep" --json
[ "$(jq_ '"'"$b"'" in sum(d["waves"],[])')" = False ] && ok "닫힌 카드는 계획에서 빠짐" || ko "닫힌 카드" "$(cat "$SB/out")"
# 순환은 bd 가 막으므로 계산 함수에 직접 넣어 봄
python3 - "$HERE/../../board/lib" <<'PY' && ok "순환 카드는 묶음 밖(cycle)" || ko "순환" ""
import sys; sys.path.insert(0, sys.argv[1]); import board_sched as s
dep = lambda x: [{"depends_on_id": x, "type": "blocks"}]
out = s.plan([{"id": "x", "dependencies": dep("y")}, {"id": "y", "dependencies": dep("x")}, {"id": "z"}])
assert out["waves"] == [["z"]] and sorted(out["cycle"]) == ["x", "y"], out
PY
t=$(bd create 일 --json | id)
expect "기능 카드 아니면 2" 2 "$BIN" "$t"
expect "카드 없음 2" 2 "$BIN" no-such
expect "--help 0" 0 "$BIN" --help

# 공용 파일: 겹침 판정에서 빼고 통합 카드 분리 제안, 넓은 폴더는 겹침 그대로
printf 'shared\tShared/opts.yaml\nshared\tGen\n' > "$SB/sched.tsv"; export BOARD_SCHEDULE="$SB/sched.tsv"
ep2=$(bd create 기능2 -t epic --labels "repo:$R" --json | id)
k2() { bd create "$1" --parent "$ep2" --labels "$2" --json | id; }
s1=$(k2 s1 "file:Shared/opts.yaml,file:src/s1.cs"); s2=$(k2 s2 "file:Shared/opts.yaml,file:Gen/a.cs,file:src/s2.cs")
expect "공용 파일 계획" 0 "$BIN" "$ep2" --json
[ "$(jq_ 'len(d["suggest"])')" = 0 ] && [ "$(jq_ 'len(d["waves"])')" = 1 ] && ok "공용 파일만 겹치면 같은 묶음" || ko "공용 묶음" "$(cat "$SB/out")"
[ "$(jq_ 'sorted(d["integrate"]["cards"])==sorted(["'"$s1"'","'"$s2"'"])')" = True ] && ok "통합 카드 분리 제안에 두 카드" || ko "통합 제안" "$(cat "$SB/out")"
[ "$(jq_ 'any("공용 파일" in w for w in d["warnings"]["'"$s1"'"])')" = True ] && ok "카드별 공용 파일 경고" || ko "공용 경고" "$(cat "$SB/out")"
s3=$(k2 s3 "file:Shared/"); s4=$(k2 s4 "file:Shared/b.cs")
expect "공용 파일을 품은 폴더" 0 "$BIN" "$ep2" --json
[ "$(jq_ '[(x["card"],x["after"]) for x in d["suggest"]]==[("'"$s4"'","'"$s3"'")]')" = True ] && ok "공용 파일을 품은 넓은 폴더는 겹침 판정 유지" || ko "넓은 폴더" "$(cat "$SB/out")"
[ "$(jq_ 'any("폴더 통째" in w for w in d["warnings"]["'"$s3"'"])')" = True ] && ok "폴더 통째 범위 경고" || ko "폴더 경고" "$(cat "$SB/out")"
expect "사람용 표" 0 "$BIN" "$ep2"
grep -q "통합 카드 분리 제안" "$SB/out" && ok "표에 통합 카드 제안" || ko "표 통합" "$(cat "$SB/out")"
unset BOARD_SCHEDULE
printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
