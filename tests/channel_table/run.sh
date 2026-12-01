#!/usr/bin/env bash
# channel_table.py 조회·오류 검사. 임시 폴더(mktemp -d)의 표만 읽고, 실제 Slack·토큰·네트워크는 쓰지 않음.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
MOD="${CHANNEL_TABLE_PY:-$HERE/../../hubs/scripts/channel_table.py}"
GOOD="$HERE/../../hubs/slack-channels.json"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-chantable.XXXXXX")
trap 'rm -rf "${SB:?}"' EXIT

run() { # 인자 전달. 결과: RC, $SB/out, $SB/err (표는 LRM_CHANNELS)
  LRM_CHANNELS="${TABLE:-$GOOD}" python3 "$MOD" "$@" > "$SB/out" 2> "$SB/err"; RC=$?
}
want() { # 이름 기대출력 인자...
  local name=$1 exp=$2; shift 2
  run "$@"
  [ "$RC" = 0 ] && [ "$(cat "$SB/out")" = "$exp" ] && ok "$name" || ko "$name" "rc=$RC out=$(cat "$SB/out") err=$(cat "$SB/err")"
}
fails() { # 이름 stderr패턴 (TABLE 은 호출 전 지정)
  local name=$1 pat=$2; shift 2
  run "$@"
  [ "$RC" = 2 ] && [ ! -s "$SB/out" ] && [ "$(grep -c . "$SB/err")" = 1 ] && grep -q -- "$pat" "$SB/err" \
    && ok "$name" || ko "$name" "rc=$RC out=$(cat "$SB/out") err=$(cat "$SB/err")"
}
mk() { printf '%s' "$2" > "$SB/$1.json"; TABLE="$SB/$1.json"; }

python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' && ok "파이썬 3.10+" || ko "파이썬 버전" "$(python3 -V)"

# ---- 종류별 조회(배포 표) ---------------------------------------------------------------
TABLE=""
want "decide → #orca-decide" C0CMYJP6MDF resolve --kind decide
want "todo → #orca-decide" C0CMYJP6MDF resolve --kind todo
want "warn → #orca-alert" C0CMYJQ6GQ1 resolve --kind warn
for k in progress done doc text; do want "$k → #orca-work" C0CMQF6UPH9 resolve --kind "$k"; done
want "미등록 종류 → default" C0CMQF6UPH9 resolve --kind bogus
want "빈 종류 → default" C0CMQF6UPH9 resolve --kind ""
want "종류 생략 → default" C0CMQF6UPH9 resolve
run list
[ "$RC" = 0 ] && [ "$(cat "$SB/out")" = $'C0CMQF6UPH9\nC0CMYJP6MDF\nC0CMYJQ6GQ1' ] && ok "list → 채널 3개, 줄마다 하나" || ko "list" "$(cat "$SB/out")"
run list; ! grep -q '^D' "$SB/out" && ok "list 에 DM(D…) ID 없음" || ko "list DM" "$(cat "$SB/out")"

# ---- 오류: 전부 stderr 한 줄·종료 코드 2·stdout 없음 ---------------------------------------
TABLE="$SB/none.json"; fails "표 없음" "채널 표 없음"  resolve --kind warn
mk broken '{"channels": '; fails "JSON 깨짐" "읽기 실패" resolve --kind warn
mk badid '{"channels":{"work":"abc"},"kinds":{},"default":"work"}'; fails "채널 ID 형식 오류" "ID 형식 오류" list
mk baddef '{"channels":{"work":"C0CMQF6UPH9"},"kinds":{},"default":"nope"}'; fails "default 가 channels 에 없음" "default 가 channels 에 없음" resolve
mk badkind '{"channels":{"work":"C0CMQF6UPH9"},"kinds":{"warn":"alert"},"default":"work"}'; fails "kinds 가 없는 채널 가리킴" "없는 채널" resolve --kind warn
mk nochan '{"kinds":{},"default":"work"}'; fails "channels 없음" "channels 없음" list
TABLE=""

echo "---- PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = 0 ]
