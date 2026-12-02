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
if [ "$1 $2" = "automations list" ]; then echo '{"result":{"automations":[{"name":"운영 상태 확인"}]}}'; fi
exit 0
EOF
chmod +x "$T/orca"
export FAKE_LOG="$T/log" LRM_ORCA="$T/orca"
fail() { echo "실패: $*"; exit 1; }
out=$(bash "$S" --dry-run) || fail "dry-run 종료 코드"
[ "$(grep -c '^\[dry-run\]' <<<"$out")" = 6 ] || fail "dry-run 6줄 아님: $out"
[ ! -e "$T/log" ] || fail "dry-run 이 orca 를 부름"
out=$(bash "$S" --apply) || fail "apply 종료 코드"
grep -q "건너뜀(이미 있음) 운영 상태 확인" <<<"$out" || fail "중복 건너뜀 없음: $out"
[ "$(grep -c '^automations create' "$T/log")" = 5 ] || fail "등록 5건 아님"
grep -q -- "--results-to chat" "$T/log" || fail "결과 대화방 한정 없음"
grep -q -- "--on github.pr_merged" "$T/log" || fail "이벤트 행이 --on 으로 안 감"
printf 'x\tdaily\n' > "$T/bad.tsv"
bash "$S" --table "$T/bad.tsv" 2>/dev/null; [ $? = 2 ] || fail "칸 부족 종료 코드 2 아님"
printf 'a\tdaily\t07:10\t할 일\tops\ttest -s f\nb\tdaily\t08:00\t할 일\t-\t-\n' > "$T/ext.tsv"; : > "$T/log"
bash "$S" --apply --table "$T/ext.tsv" >/dev/null || fail "5·6칸 apply 종료 코드"
grep -q -- "--name a .*--agent claude --model claude-haiku.*--precheck test -s f --precheck-timeout 600 --runs-in new" "$T/log" || fail "5·6칸 모델·precheck 없음: $(cat "$T/log")"
grep -q -- "--name a .*$("$HERE/../../hubs/scripts/model_for.sh" ops --args)" "$T/log" || fail "5칸 역할의 effort 가 역할표와 다름: $(cat "$T/log")"
grep "name b" "$T/log" | grep -q -- "--model\|--precheck" && fail "'-' 칸이 모델·precheck 로 감"
printf 'x\tdaily\t07:10\t할 일\t없는단계\n' > "$T/bad2.tsv"
bash "$S" --dry-run --table "$T/bad2.tsv" 2>/dev/null; [ $? = 2 ] || fail "없는 단계 종료 코드 2 아님"
: > "$T/log"
bash "$S" --apply --table "$HERE/../../hubs/bot_automations.d/c-cleanup.tsv" >/dev/null || fail "묶음 C apply 종료 코드"
[ "$(grep -c -- '--precheck .*exit 1 --precheck-timeout 600 --runs-in chat' "$T/log")" = 5 ] || fail "묶음 C precheck 5건 아님"
grep -q -- "--trigger daily --time 04:30" "$T/log" || fail "boardgc 04:30 아님"
: > "$T/log"
bash "$S" --apply --bot 개발봇 --table "$HERE/../../hubs/bot_automations.d/f-devbot.tsv" >/dev/null || fail "개발봇 apply 종료 코드"
grep -q -- "--name 기능 보고 옮기기 --bot 개발봇 .*--precheck python3 .*orca_item.py pending --stream feature .*--runs-in new" "$T/log" \
  || fail "개발봇 기능 보고 행이 --bot 개발봇·feature precheck 로 안 감: $(cat "$T/log")"
echo "통과: bot_automations 9건"
