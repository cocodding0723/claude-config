#!/usr/bin/env bash
# slack_poll.sh 채널 수집 검증: 채널 표의 채널마다 이력·스레드 답글·반응 수집, DM 열기 0건, 확인 답장·반응은 글이 온 채널,
# 허용 명단 밖 글은 처리 없이 종류만 기록, 표 오류는 DM 폴백 없이 종료 코드 2. 가짜 Slack API(로컬 HTTP)만 쓰고 임시 폴더에서만 읽고 씀.
set -uo pipefail
export LRM_CHAT=slack  # 이 컴퓨터의 values.env CHAT(discord 등)과 무관하게 Slack 수집 경로를 시험
export LRM_PUSH=off  # 메인 전달은 다른 시험이 맡음. 확인 답장은 켜 둔 채 채널 확인

HERE=$(cd "$(dirname "$0")" && pwd -P)
POLL="${CHANNELS_POLL:-$HERE/../../hubs/scripts/slack_poll.sh}"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-channels.XXXXXX")
SRV=""
trap '[ -n "$SRV" ] && { kill "$SRV"; wait "$SRV"; } 2>/dev/null; rm -rf "${SB:?}"' EXIT
FIX="$SB/fix" CL="$SB/calls.log" H="$SB/hub"
mkdir -p "$FIX" "$H"; : > "$CL"
ME=Uuser1; BOT=Ubot1; OTHER=Uother1
WORK=CWORK0001 DECIDE=CDECID001 ALERT=CALERT001
N=$(date +%s)

printf 'SLACK_BOT_TOKEN=fake-token-0123456789\nSLACK_USER_ID=%s\n' "$ME" > "$H/slack-bot.env"
printf '{"file_share_since":%s}' $((N - 60)) > "$H/slack-poll-state.json"
printf '{"channels":{"work":"%s","decide":"%s","alert":"%s"},"kinds":{"decide":"decide","warn":"alert"},"default":"work"}' "$WORK" "$DECIDE" "$ALERT" > "$SB/channels.json"
export LRM_CHANNELS="$SB/channels.json"

# 채널별 이력. work: 사용자 메모 / decide: 기록 있는 봇 카드(사용자 반응·스레드 답글, 명단 밖 답글 포함) / alert: 명단 밖 사용자 글
P=$N.000200 R1=$N.000100 RP=$N.000210
printf '{"at":%s,"channel":"%s","ts":"%s","thread_ts":"","kind":"text","title":"결정 카드","tag":""}\n' "$N" "$DECIDE" "$P" > "$H/slack-sent.jsonl"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","text":"진행 확인"}]}' "$R1" "$ME" > "$FIX/conversations.history.$WORK.json"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","bot_id":"B1","text":"결정 카드","reply_count":2,"latest_reply":"%s","reactions":[{"name":"white_check_mark","users":["%s"],"count":1}]}]}' "$P" "$BOT" "$RP" "$ME" > "$FIX/conversations.history.$DECIDE.json"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","bot_id":"B1","text":"결정 카드"},{"ts":"%s","user":"%s","text":"남의 답글"},{"ts":"%s","user":"%s","text":"내 답글"}]}' "$P" "$BOT" "$N.000205" "$OTHER" "$RP" "$ME" > "$FIX/conversations.replies.$P.json"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","text":"비밀본문마커"}]}' "$N.000300" "$OTHER" > "$FIX/conversations.history.$ALERT.json"

python3 -I "$HERE/fake_slack.py" "$FIX" "$SB/port" "$CL" &
SRV=$!
for _ in $(seq 1 50); do [ -s "$SB/port" ] && break; sleep 0.1; done
[ -s "$SB/port" ] || { ko "가짜 API 기동" "포트 파일 없음"; exit 1; }
API="http://127.0.0.1:$(cat "$SB/port")"
pollh() { LRM_HUB_DIR="$H" SLACK_API_BASE="$API" bash "$POLL" --once > "$SB/$1.out" 2> "$SB/$1.err"; }
calls() { grep -c -- "$1" "$CL" || true; }
inbox() { jq -r "$1" "$H/slack-inbox.jsonl" 2>/dev/null | sort | tr '\n' ' '; }

pollh a; rc=$?
[ "$rc" = 0 ] && ok "채널 3개 수집 종료 코드 0" || ko "종료 코드" "rc=$rc $(cat "$SB/a.err")"
[ "$(calls '^conversations.open')" = 0 ] && ok "DM 열기(conversations.open) 호출 0건" || ko "DM 열기" "$(calls '^conversations.open')건"
for c in $WORK $DECIDE $ALERT; do
  [ "$(calls "^conversations.history.*channel=$c")" = 1 ] && ok "채널 $c 이력 조회 1회" || ko "이력 조회 $c" "$(grep conversations.history "$CL")"
done
[ "$(calls "^conversations.replies.*channel=$DECIDE")" = 1 ] && ok "스레드 답글 조회는 글이 있는 채널에서" || ko "답글 조회" "$(grep conversations.replies "$CL")"
[ "$(inbox '.type + ":" + .channel')" = "note:$WORK reaction:$DECIDE thread_reply:$DECIDE " ] \
  && ok "inbox 3건: 항목의 channel 은 실제 채널 ID(메모·반응·스레드 답글)" || ko "inbox 내용" "$(inbox '.type + ":" + .channel')"
[ "$(jq -r 'select(.type=="thread_reply") | .text' "$H/slack-inbox.jsonl")" = "내 답글" ] && ok "스레드 답글은 허용 명단 사용자 것만 수집" || ko "답글 본문" ""
[ "$(calls "^chat.postMessage.*channel=$WORK&")" -ge 1 ] && [ "$(calls "^chat.postMessage.*channel=$DECIDE&")" -ge 1 ] && ok "확인 답장은 항목이 온 채널(work·decide)에 전송" || ko "확인 답장 채널" "$(grep chat.postMessage "$CL")"
[ "$(calls '^chat.postMessage')" = "$(( $(calls "^chat.postMessage.*channel=$WORK&") + $(calls "^chat.postMessage.*channel=$DECIDE&") ))" ] && ok "명단 밖 글만 있는 alert 채널에는 확인 답장 없음" || ko "alert 답장" "$(grep chat.postMessage "$CL")"
[ "$(calls "^reactions.add.*channel=$WORK&timestamp=$R1")" = 1 ] && [ "$(calls "^reactions.add.*channel=$DECIDE&timestamp=$RP")" = 1 ] && ok "읽음 반응은 글이 있는 채널에 호출" || ko "반응 채널" "$(grep reactions.add "$CL")"
grep -q '허용 명단 밖 글 무시 — message 1건, thread_reply 1건' "$SB/a.err" && ok "명단 밖 글: stderr 에 종류별 개수만" || ko "명단 밖 로그" "$(cat "$SB/a.err")"
! grep -rq "$OTHER\|비밀본문마커\|남의 답글" "$SB/a.err" "$H/slack-poll-state.json" "$H/slack-inbox.jsonl" && ok "명단 밖 사용자 id·본문이 로그·상태·inbox 에 없음" || ko "명단 밖 노출" ""
[ "$(jq -r '.ignored | to_entries | map("\(.key):\(.value)") | sort | join(",")' "$H/slack-poll-state.json")" = "message:1,thread_reply:1" ] && ok "상태에 종류별 누적 개수" || ko "상태 ignored" "$(jq -c .ignored "$H/slack-poll-state.json")"

: > "$CL"; pollh b
[ "$(inbox '.type')" = "note reaction thread_reply " ] && grep -q . "$H/slack-inbox.jsonl" && ok "재실행: inbox 중복 기록 없음" || ko "재실행" "$(inbox '.type')"
! grep -q '허용 명단 밖' "$SB/b.err" && ok "재실행: 같은 명단 밖 글은 다시 세지 않음" || ko "재집계" "$(cat "$SB/b.err")"

# 한 채널 실패 시 나머지는 수집, 종료 코드 1
rm -f "$H/slack-inbox.jsonl"; printf '{"file_share_since":%s}' $((N - 60)) > "$H/slack-poll-state.json"; : > "$CL"
printf '{"ok":false,"error":"channel_not_found"}' > "$FIX/conversations.history.$ALERT.json"
pollh c; rc=$?
[ "$rc" = 1 ] && [ "$(inbox '.type')" = "note reaction thread_reply " ] && grep -q '채널 수집 실패(channel_not_found)' "$SB/c.err" && ok "한 채널 실패: 나머지 채널은 수집, 종료 코드 1" || ko "채널 실패" "rc=$rc $(cat "$SB/c.err")"

# 표 오류: DM 폴백 없이 수집 건너뜀·종료 코드 2
: > "$CL"; LRM_CHANNELS="$SB/none.json" pollh d; rc=$?
[ "$rc" = 2 ] && [ "$(calls '^conversations.')" = 0 ] && grep -q '채널 표 없음' "$SB/d.err" && ok "표 없음: 수집 호출 0건(DM 폴백 없음), 종료 코드 2, 원인 안내" || ko "표 없음" "rc=$rc $(cat "$SB/d.err") / $(cat "$CL")"

# 명단 밖 사용자의 최상위 글에 허용 사용자가 스레드 답글을 단 경우: 글 본문이 title 로 수신함에 들어가지 않음(봇 글 분기는 bot_id 필요)
rm -f "$H/slack-inbox.jsonl"; printf '{"file_share_since":%s}' $((N - 60)) > "$H/slack-poll-state.json"; : > "$CL"
OT=$N.000400
printf '{"ok":true,"messages":[]}' > "$FIX/conversations.history.$WORK.json"; printf '{"ok":true,"messages":[]}' > "$FIX/conversations.history.$DECIDE.json"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","text":"타인글첫줄마커","reply_count":1,"latest_reply":"%s","reply_users":["%s"]}]}' "$OT" "$OTHER" "$N.000410" "$ME" > "$FIX/conversations.history.$ALERT.json"
printf '{"ok":true,"messages":[{"ts":"%s","user":"%s","text":"타인글첫줄마커"},{"ts":"%s","user":"%s","text":"내 답글"}]}' "$OT" "$OTHER" "$N.000410" "$ME" > "$FIX/conversations.replies.$OT.json"
pollh e; rc=$?
[ "$rc" = 0 ] && ! grep -rq '타인글첫줄마커' "$H/slack-inbox.jsonl" "$H/slack-poll-state.json" "$SB/e.err" 2>/dev/null && [ "$(calls '^conversations.replies')" = 0 ] \
  && ok "명단 밖 사용자 글에 단 스레드 답글: 그 글 본문이 title 로 수신함에 안 들어감(답글 조회도 안 함)" || ko "명단 밖 글 title" "rc=$rc $(cat "$H/slack-inbox.jsonl" 2>/dev/null)"

printf '\n결과: PASS %s, FAIL %s\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
