#!/usr/bin/env bash
# hub_wait.sh 검증. digest·orca 는 임시 폴더의 가짜 명령.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
HW="$HERE/../../hubs/scripts/hub_wait.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-wait.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
# 가짜 digest: n 번째 호출부터 변화 출력(n 은 $SB/after)
cat > "$SB/digest" <<'D'
#!/bin/sh
c=$(cat "$SB/count" 2>/dev/null || echo 0); c=$((c + 1)); echo $c > "$SB/count"
echo "$*" > "$SB/args"
[ "$c" -ge "$(cat "$SB/after")" ] && echo '{"msgs":[{"text":"끝"}]}' || echo "unchanged 00:00:00"
D
printf '#!/bin/sh\necho "$*" >> "$SB/orca_calls"\n' > "$SB/orca"
chmod +x "$SB/digest" "$SB/orca"
export SB HUB_WAIT_DIGEST="$SB/digest" HUB_WAIT_ORCA="$SB/orca" HUB_WAIT_MIN_GAP=0

echo 1 > "$SB/after"; rm -f "$SB/count"
o=$(bash "$HW" --run r1 --terminal t1 --epic e1); rc=$?
[ "$rc" = 0 ] && [ "$o" = '{"msgs":[{"text":"끝"}]}' ] && ok "변화 즉시 출력" || ko "변화 즉시 출력" "rc=$rc $o"
[ "$(cat "$SB/args")" = "--run r1 --terminal t1 --epic e1" ] && ok "digest 인자 전달" || ko "digest 인자 전달" "$(cat "$SB/args")"

echo 3 > "$SB/after"; rm -f "$SB/count" "$SB/orca_calls"
o=$(bash "$HW" --every 1 --run r1 --terminal t1); rc=$?
[ "$(cat "$SB/count")" = 3 ] && [ "$o" = '{"msgs":[{"text":"끝"}]}' ] && ok "unchanged 동안 계속 대기" || ko "unchanged 동안 계속 대기" "count=$(cat "$SB/count") $o"
grep -q -- "--peek --wait --timeout-ms 1000" "$SB/orca_calls" && ok "orca 는 엿보기 대기(소비 안 함)" || ko "orca 는 엿보기 대기(소비 안 함)" "$(cat "$SB/orca_calls")"

echo 999 > "$SB/after"; rm -f "$SB/count" "$SB/orca_calls"
o=$(bash "$HW" --max-min 0 --epic e1); rc=$?
case "$o" in timeout*) ok "상한 도달 시 timeout" ;; *) ko "상한 도달 시 timeout" "$o" ;; esac
[ ! -f "$SB/orca_calls" ] && ok "run 없으면 orca 대기 안 함" || ko "run 없으면 orca 대기 안 함"

bash "$HW" --max-min x --epic e 2>/dev/null; [ $? = 2 ] && ok "잘못된 --max-min 은 2" || ko "잘못된 --max-min 은 2"
bash "$HW" 2>/dev/null; [ $? = 2 ] && ok "대상 없음은 2" || ko "대상 없음은 2"
bash "$HW" --help | grep -q '사용:' && ok "--help" || ko "--help"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
