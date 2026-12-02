#!/usr/bin/env bash
# 채팅 택1 분기(lib/chat.sh) 시험. 진입점 3개가 CHAT 값에 따라 슬랙 그대로·디스코드 구현으로 넘김·중단 중 하나로 가는지 확인.
# 진입점 사본을 임시 폴더에 두고 디스코드 구현은 인자를 기록하는 가짜로 대체. 실제 Slack·Discord 호출 없음.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
REPO=$(cd "$HERE/../.." && pwd -P)
SCRIPTS=${CHAT_ROUTE_SCRIPTS:-$REPO/hubs/scripts}
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-chatroute.XXXXXX")
trap 'rm -rf "${SB:?}"' EXIT
mkdir -p "$SB/s/lib" "$SB/home/.config/claude-config"
cp "$SCRIPTS/lib/py.sh" "$SCRIPTS/lib/chat.sh" "$SCRIPTS/lib/slack_off.sh" "$SB/s/lib/"
export HOME="$SB/home" LRM_HUB_DIR="$SB/hub"
export LRM_SLACK=on  # 발송 차단 스위치(lib/slack_off.sh)를 켠 상태에서 분기만 봄. 꺼진 상태는 아래 따로 확인
VALS="$HOME/.config/claude-config/values.env"

for pair in slack_notify.sh:discord_notify.py slack_pending.sh:discord_pending.py; do
  ep=${pair%%:*} impl=${pair#*:}
  cp "$SCRIPTS/$ep" "$SB/s/$ep"
  rm -f "$SB/s/$impl"

  # 디스코드인데 구현 없음 → 원인·조치, 종료 코드 2
  printf 'CHAT=discord\n' > "$VALS"
  out=$(bash "$SB/s/$ep" --help 2>&1); rc=$?
  [ "$rc" = 2 ] && echo "$out" | grep -q "$impl 없음" && ok "$ep: 디스코드 구현 없으면 중단" || ko "$ep 구현 없음" "rc=$rc $out"

  # 디스코드 → 같은 인자로 구현에 넘김
  printf 'import sys\nprint("IMPL", *sys.argv[1:])\n' > "$SB/s/$impl"
  out=$(bash "$SB/s/$ep" --once "가 나" 2>&1); rc=$?
  [ "$rc" = 0 ] && [ "$out" = "IMPL --once 가 나" ] && ok "$ep: CHAT=discord 면 인자 그대로 넘김" || ko "$ep 넘김" "rc=$rc $out"

  # 발송 차단(기본) → 디스코드로도 넘기지 않고 성공 종료(12-02: 보고는 Orca 봇 항목으로만)
  out=$(LRM_SLACK= bash "$SB/s/$ep" --once 2>&1); rc=$?
  [ "$rc" = 0 ] && [ "$out" = "ok skipped=slack-off" ] && ok "$ep: 발송 차단이면 디스코드도 보내지 않음" || ko "$ep 발송 차단" "rc=$rc $out"

  # 허용값 밖 → 중단
  out=$(LRM_CHAT=teams bash "$SB/s/$ep" --help 2>&1); rc=$?
  [ "$rc" = 2 ] && echo "$out" | grep -q 'CHAT=teams 은 허용값' && ok "$ep: 허용값 밖이면 중단" || ko "$ep 허용값" "rc=$rc"

  # 값 없음(기본 slack) → 슬랙 본문 실행(도움말에 원래 사용법이 나옴)
  : > "$VALS"
  out=$(bash "$SB/s/$ep" --help 2>&1)
  echo "$out" | grep -q 'IMPL' && ko "$ep 기본 slack" "디스코드로 넘어감" || ok "$ep: CHAT 없으면 슬랙 그대로"
done

# slack_poll.sh: 수집만 디스코드 구현, 회차 뒤처리(접수·기능 답글·메인 전달·보고 전송)는 공통으로 돎
P="$SB/s/slack_poll.sh"; L="$SB/calls.log"; mkdir -p "$SB/hub"
cp "$SCRIPTS/slack_poll.sh" "$P"
printf 'CHAT=discord\n' > "$VALS"
out=$(bash "$P" --once 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$out" | grep -q 'discord_poll.py 없음' && ok "slack_poll.sh: 디스코드 구현 없으면 중단" || ko "poll 구현 없음" "rc=$rc $out"
printf 'import os,sys\nopen(os.environ["CALLS"],"a").write("discord_poll "+" ".join(sys.argv[1:])+"\\n")\n' > "$SB/s/discord_poll.py"
for f in intake.py feedback_route.py report_sender.py; do
  printf 'import os,sys\nopen(os.environ["CALLS"],"a").write("%s "+" ".join(sys.argv[1:])+"\\n")\n' "$f" > "$SB/s/$f"
done
printf '#!/bin/bash\necho "slack_push.sh $*" >> "$CALLS"\n' > "$SB/s/slack_push.sh"
printf '#!/bin/bash\necho "slack_pending.sh" >> "$CALLS"\n' > "$SB/hub/slack_pending.sh"; chmod +x "$SB/hub/slack_pending.sh"
: > "$L"; CALLS="$L" bash "$P" --once --days 3 >/dev/null 2>&1; rc=$?
grep -q '^discord_poll --once --days 3$' "$L" && ok "slack_poll.sh: CHAT=discord 면 수집을 discord_poll.py 로" || ko "poll 수집" "$(cat "$L")"
for f in intake.py feedback_route.py slack_push.sh report_sender.py slack_pending.sh; do
  grep -q "^$f" "$L" && ok "slack_poll.sh(discord): 뒤처리 $f 호출" || ko "뒤처리 $f" "rc=$rc $(cat "$L")"
done
out=$(LRM_CHAT=teams bash "$P" --once 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$out" | grep -q 'CHAT=teams 은 허용값' && ok "slack_poll.sh: 허용값 밖이면 중단" || ko "poll 허용값" "rc=$rc"
: > "$VALS"; out=$(bash "$P" --once 2>&1); rc=$?
echo "$out" | grep -q 'slack-bot' && [ "$rc" = 2 ] && ok "slack_poll.sh: CHAT 없으면 슬랙 그대로(봇 설정 요구)" || ko "poll 기본 slack" "rc=$rc $out"

printf '결과: PASS %d, FAIL %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
