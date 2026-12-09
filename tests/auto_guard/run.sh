#!/usr/bin/env bash
# auto_guard.py 시험. 임시 LRM_HUB_DIR·가짜 점검(파일 유무)만 씀. 실제 outbox·자동화는 건드리지 않음.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
AG="$HERE/../../hubs/scripts/auto_guard.py"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-autoguard.XXXXXX")
trap 'rm -rf "${SB:?}"' EXIT
export LRM_HUB_DIR="$SB/hub" LRM_REPORT_OUTBOX="$SB/hub/hub-reports.jsonl" LRM_GUARD_NOW=1796000000
ID=68bf1b80-0000-0000-0000-000000000000
alerts() { [ -f "$LRM_REPORT_OUTBOX" ] && wc -l < "$LRM_REPORT_OUTBOX" | tr -d ' ' || echo 0; }
tick() { LRM_GUARD_NOW=$((LRM_GUARD_NOW + 3600)); }
gate() { tick; python3 "$AG" gate --id $ID --name 시험 --check "fb=test -f $SB/fb" --check "dir=test -d $SB/dir" --fix "fb=로그인 갱신" >/dev/null 2>&1; RC=$?; }
mkdir -p "$SB/dir"

# A. 같은 이유 3회 → 건너뜀·알림 1회, 4·5회째 알림 없음
gate; [ $RC = 1 ] && [ "$(alerts)" = 0 ] && ok "A1 1회째 건너뜀·알림 없음" || ko A1 "rc=$RC alerts=$(alerts)"
gate; gate; [ $RC = 1 ] && [ "$(alerts)" = 1 ] && ok "A2 3회째 알림 1회" || ko A2 "rc=$RC alerts=$(alerts)"
grep -q "로그인 갱신" "$LRM_REPORT_OUTBOX" && ok "A3 알림에 고칠 방법" || ko A3
gate; gate; [ $RC = 1 ] && [ "$(alerts)" = 1 ] && ok "A4 4·5회째 알림 없음" || ko A4 "alerts=$(alerts)"

# B. 점검 통과 → 실행·기록 초기화·재개 알림 1회
touch "$SB/fb"; gate; [ $RC = 0 ] && [ "$(alerts)" = 2 ] && ok "B1 통과 → 실행·재개 알림" || ko B1 "rc=$RC alerts=$(alerts)"
gate; [ $RC = 0 ] && [ "$(alerts)" = 2 ] && ok "B2 다음 통과는 알림 없음" || ko B2 "alerts=$(alerts)"
[ "$(python3 "$AG" status --id $ID)" = "기록 없음" ] && ok "B3 기록 비움" || ko B3

# C. 이유가 바뀌면 횟수 다시 셈
rm "$SB/fb"; gate; gate; touch "$SB/fb"; rmdir "$SB/dir"; gate
n=$(python3 "$AG" status --id $ID --json | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["reason"],d["n"])')
[ $RC = 1 ] && [ "$n" = "dir 1" ] && [ "$(alerts)" = 2 ] && ok "C1 다른 이유 → 1부터" || ko C1 "$n alerts=$(alerts)"
mkdir "$SB/dir"; gate; [ $RC = 0 ] && [ "$(alerts)" = 2 ] && ok "C2 알리기 전 해소는 재개 알림 없음" || ko C2 "alerts=$(alerts)"

# D. report: 헛돈 3회 → 다음 gate 건너뜀, 점검으로 해소 판단
rep() { tick; python3 "$AG" report --id $ID --name 시험 "$@" >/dev/null 2>&1; }
rm "$SB/fb"; touch "$SB/fb"
rep --noop --reason fb; gate; [ $RC = 0 ] && ok "D1 헛돈 1회 뒤 gate 는 실행" || ko D1
rep --noop --reason fb; rep --noop --reason fb; [ "$(alerts)" = 3 ] && ok "D2 report 3회째 알림" || ko D2 "alerts=$(alerts)"
rep --noop --reason fb; [ "$(alerts)" = 3 ] && ok "D3 4회째 알림 없음" || ko D3
rm "$SB/fb"; gate; [ $RC = 1 ] && [ "$(alerts)" = 3 ] && ok "D4 점검 실패 동안 건너뜀·추가 알림 없음" || ko D4 "rc=$RC alerts=$(alerts)"
touch "$SB/fb"; gate; [ $RC = 0 ] && [ "$(alerts)" = 4 ] && ok "D5 점검 통과 → 재개 알림" || ko D5 "rc=$RC alerts=$(alerts)"

# E. 점검 없는 이유: 정해진 간격마다 한 번만 실행을 열어 봄, 일하면 초기화
rep --noop --reason devices; rep --noop --reason devices; rep --noop --reason devices
gate; [ $RC = 0 ] && ok "E1 첫 확인 회차는 실행" || ko E1 "rc=$RC"
rep --noop --reason devices; gate; [ $RC = 1 ] && ok "E2 간격 안 → 건너뜀" || ko E2 "rc=$RC"
runs=""; for _ in 1 2 3 4 5; do gate; runs="$runs$RC"; done
[ "$runs" = "11101" ] && ok "E3 6시간 뒤에만 다시 열어 봄" || ko E3 "$runs"
rep --worked; [ "$(alerts)" = 6 ] && [ "$(python3 "$AG" status --id $ID)" = "기록 없음" ] && ok "E4 일함 → 초기화·재개 알림" || ko E4 "alerts=$(alerts)"

# F. 인자 오류
python3 "$AG" report --id $ID --noop >/dev/null 2>&1; [ $? = 2 ] && ok "F1 --noop 이유 없음 → 2" || ko F1
python3 "$AG" gate --id $ID --check bad >/dev/null 2>&1; [ $? = 2 ] && ok "F2 --check 형식 → 2" || ko F2

echo "통과 $PASS · 실패 $FAIL"
[ $FAIL = 0 ]
