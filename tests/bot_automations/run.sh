#!/usr/bin/env bash
# bot_automations.sh 시험. 가짜 orca 만 씀(실제 등록 없음).
# 사용: tests/bot_automations/run.sh   종료 코드: 0 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
S="$HERE/../../hubs/scripts/bot_automations.sh"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cat > "$T/orca" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
if [ "$1 $2" = "automations list" ]; then echo '{"result":{"automations":[{"name":"Ops 상태 확인"}]}}'; fi
exit 0
EOF
chmod +x "$T/orca"
export FAKE_LOG="$T/log" LRM_ORCA="$T/orca"
fail() { echo "실패: $*"; exit 1; }
out=$(bash "$S" --dry-run) || fail "dry-run 종료 코드"
[ "$(grep -c '^\[dry-run\]' <<<"$out")" = 6 ] || fail "dry-run 6줄 아님: $out"
[ ! -e "$T/log" ] || fail "dry-run 이 orca 를 부름"
out=$(bash "$S" --apply) || fail "apply 종료 코드"
grep -q "건너뜀(이미 있음) Ops 상태 확인" <<<"$out" || fail "중복 건너뜀 없음: $out"
[ "$(grep -c '^automations create' "$T/log")" = 5 ] || fail "등록 5건 아님"
grep -q -- "--results-to chat" "$T/log" || fail "결과 대화방 한정 없음"
grep -q -- "--on github.pr_merged" "$T/log" || fail "이벤트 행이 --on 으로 안 감"
printf 'x\tdaily\n' > "$T/bad.tsv"
bash "$S" --table "$T/bad.tsv" 2>/dev/null; [ $? = 2 ] || fail "칸 부족 종료 코드 2 아님"
echo "통과: bot_automations 4건"
