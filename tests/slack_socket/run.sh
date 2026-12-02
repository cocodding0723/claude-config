#!/usr/bin/env bash
# slack_socket.py 연결 감시 검증. slack_sdk 는 가짜 모듈(driver.py)로 대체해 실제 Slack·토큰·네트워크 없이 시험함.
# 감시 간격·임계는 환경 변수로 줄여 시험함(코드에 시험 전용 분기 없음). 임시 폴더(mktemp -d) 안에서만 읽고 쓰며 종료 시 정리함.
# SOCK_SCRIPT=<경로> 를 주면 그 수신기로 시험함(변이 검증용).
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
SOCK=${SOCK_SCRIPT:-$HERE/../../hubs/scripts/slack_socket.py}
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-slacksock.XXXXXX")
cleanup() {
  local f
  for f in "$SB"/*/pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; done
  wait 2>/dev/null
  rm -rf "${SB:?}"
}
trap cleanup EXIT

# 토큰·ID 는 소스에 통째로 두지 않고 실행 때 조립함
APPTOK="xapp""-1-FAKEAPPTOKEN0123456789"
BOTTOK="fake-bot-token-9876543210"
ME=Uuser1
LEAK=LEAK_DETAIL_SENTINEL
CH_WORK=CWORK0001 CH_DECIDE=CDECID001 CH_ALERT=CALERT001  # 채널 표의 가짜 채널 ID
LOGRE='^[0-9]{2}-[0-9]{2} [0-9:]{8} \[socket\] '

# start 이름 시나리오JSON [VAR=값 ...]: 수신기를 백그라운드로 띄움. 기본 감시 간격 0.1초·끊김 0.6초·정기 재연결 끔·생존 기록 사실상 끔
start() {
  local name=$1 scen=$2; shift 2
  local d="$SB/$name"
  mkdir -p "$d/hub"
  printf 'SLACK_APP_TOKEN=%s\nSLACK_BOT_TOKEN=%s\nSLACK_USER_ID=%s\n' "${APP_OVERRIDE-$APPTOK}" "$BOTTOK" "${USER_OVERRIDE-$ME}" > "$d/hub/slack-bot.env"
  # 채널 표. TABLE_OVERRIDE 가 있으면 그 내용(깨진 표 시험), 빈 값이면 표 파일을 만들지 않음
  if [ "${TABLE_OVERRIDE+x}" ]; then [ -z "$TABLE_OVERRIDE" ] || printf '%s' "$TABLE_OVERRIDE" > "$d/hub/slack-channels.json"
  else printf '{"channels":{"work":"%s","decide":"%s","alert":"%s"},"kinds":{"decide":"decide","warn":"alert"},"default":"work"}' "$CH_WORK" "$CH_DECIDE" "$CH_ALERT" > "$d/hub/slack-channels.json"; fi
  cp "$HERE/fake_poll.sh" "$d/hub/slack_poll.sh"
  printf '%s' "$scen" > "$d/scen.json"
  : > "$d/calls"
  env LRM_HUB_DIR="$d/hub" LRM_LEDGER="$d/hub/no-ledger.tsv" FAKE_SCENARIO="$d/scen.json" FAKE_CALLS="$d/calls" \
    LRM_SOCKET_CHECK_S=0.1 LRM_SOCKET_DOWN_S=0.6 LRM_SOCKET_REFRESH_S=0 LRM_SOCKET_ALIVE_S=600 LRM_SOCKET_DEBOUNCE_S=0.1 LRM_SOCKET_RETRY_S=0.2 \
    "$@" python3 -I "$HERE/driver.py" "$SOCK" > "$d/out" 2>&1 &
  echo $! > "$d/pid"
}
stop() { local d="$SB/$1"; kill "$(cat "$d/pid")" 2>/dev/null; wait "$(cat "$d/pid")" 2>/dev/null; }
# waitfor 이름 파일 정규식 [초]: 파일에 정규식이 나올 때까지 대기. 나오면 0
waitfor() {
  local f="$SB/$1/$2" i max=$(( ${4:-6} * 20 ))
  for ((i = 0; i < max; i++)); do grep -Eq "$3" "$f" && return 0; sleep 0.05; done
  return 1
}
# waitexit 이름 [초]: 프로세스 종료를 기다려 종료 코드를 RC 에 담음. 시간 초과면 1
waitexit() {
  local pid i max=$(( ${2:-8} * 20 )); pid=$(cat "$SB/$1/pid")
  for ((i = 0; i < max; i++)); do
    kill -0 "$pid" 2>/dev/null || { wait "$pid"; RC=$?; return 0; }
    sleep 0.05
  done
  RC=timeout; return 1
}
count() { grep -Ec "$3" "$SB/$1/$2" || true; }  # 이름 파일 정규식 → 줄 수
# retired_order 이름 연결번호: 그 클라이언트의 정리 호출을 기록 순서대로 한 줄에 담음
retired_order() { awk -v n="$2" '$3 == n && $2 ~ /^(close|disconnect|terminate|runner_shutdown)$/ { printf "%s ", $2 }' "$SB/$1/calls"; }
at() { awk -v n="$2" -v w="$3" '$2 == w && $3 == n { print $1; exit }' "$SB/$1/calls"; }  # 이름 연결번호 동작 → 시각

# ---- 1. 시작: 연결됨·시작 수집 -------------------------------------------------------------
start s1 '{}'
waitfor s1 out '시작 → 수집 rc=0 \{"ok":1\}' && grep -Eq "${LOGRE}연결됨\$" "$SB/s1/out" && ok "시작: '연결됨' 뒤 '시작 → 수집' 로그(기존 문구)" || ko "시작 로그" "$(head -c 200 "$SB/s1/out")"
stop s1

# ---- 2. 끊김이 임계(0.6초) 이상 → 재연결 ----------------------------------------------------
# 연결 직후 0.2초에 끊기고 복구되지 않음. 임계 전에는 재연결하지 않고, 임계 뒤 새 클라이언트로 한 번 재연결해야 함
start s2 '{"lifetimes":[[0.2,null]]}' LRM_SOCKET_ALIVE_S=0.25
waitfor s2 calls ' connect 2 ok' && waitfor s2 out '재연결 → 수집 rc=0' && ok "끊김 임계 뒤 재연결 호출·'재연결 → 수집'" || ko "끊김 재연결" "$(tr '\n' ' ' < "$SB/s2/calls" | cut -c1-160)"
t1=$(at s2 1 connect); t2=$(at s2 2 connect)
awk -v a="${t1:-0}" -v b="${t2:-0}" 'BEGIN { exit !(b > 0 && b - a >= 0.75) }' && ok "임계 이전(끊김 0.2초+임계 0.6초 미만)에는 재연결하지 않음" || ko "임계 이전 재연결" "간격 $(awk -v a="${t1:-0}" -v b="${t2:-0}" 'BEGIN { print b - a }')초"
grep -Eq "${LOGRE}재연결됨\$" "$SB/s2/out" && [ "$(count s2 out '재연결됨$')" = 1 ] && ok "'재연결됨' 로그 한 번" || ko "재연결됨 로그" "$(count s2 out '재연결됨$')건"
[ "$(count s2 calls ' new ')" = 2 ] && [ "$(count s2 calls ' close 1$')" = 1 ] && [ "$(count s2 calls ' close 2$')" = 0 ] && ok "새 클라이언트를 만들고 옛 클라이언트만 닫음(close 재사용 안 함)" || ko "클라이언트 교체" "$(tr '\n' ' ' < "$SB/s2/calls" | cut -c1-200)"
[ "$(retired_order s2 1)" = "close disconnect terminate runner_shutdown " ] && [ -z "$(retired_order s2 2)" ] && ok "교체 성공: 옛 클라이언트만 close → disconnect → runner 종료 순서로 정리(새 클라이언트는 그대로)" || ko "교체 정리 순서" "$(retired_order s2 1)"
waitfor s2 out '생존 연결=아니오' && waitfor s2 out '생존 연결=예 마지막이벤트=없음 재연결=1회' && ok "생존 줄: 끊긴 동안 '아니오', 재연결 뒤 '예·재연결=1회'" || ko "생존 줄 상태" "$(grep '생존' "$SB/s2/out" | head -3 | tr '\n' '|')"
! grep -q '시간 초과' "$SB/s2/out" && ok "정상 경로: runner 정리가 상한 안에 끝나 '시간 초과' 로그 없음" || ko "정상 경로 시간 초과" "$(grep '시간 초과' "$SB/s2/out" | head -1)"
stop s2

# ---- 3. 임계보다 짧은 끊김은 SDK 자체 복구에 맡기고 재연결됨·수집만 ---------------------------------
start s3 '{"lifetimes":[[0.2,0.5]]}' LRM_SOCKET_DOWN_S=1.5
waitfor s3 out '재연결됨$' && waitfor s3 out '재연결 → 수집 rc=0' || ko "자체 복구 감지" "$(head -c 200 "$SB/s3/out")"
sleep 0.4
[ "$(count s3 calls ' connect ')" = 1 ] && ok "임계 안에 복구되면 재연결 호출 없이 '재연결됨'·'재연결 → 수집'만" || ko "불필요한 재연결" "$(tr '\n' ' ' < "$SB/s3/calls" | cut -c1-200)"
stop s3

# ---- 4. 재연결 연속 5회 실패 → 종료 코드 3 ----------------------------------------------------
start s4 '{"lifetimes":[[0.2,null]],"connect":["ok"],"default":"fail"}'
waitexit s4 8
[ "${RC:-}" = 3 ] && ok "재연결 5연속 실패 → 종료 코드 3" || ko "5연속 실패 종료" "rc=${RC:-}"
[ "$(count s4 calls ' connect [0-9]+ fail')" = 5 ] && grep -q '재연결 실패 FakeNetError 1/5' "$SB/s4/out" && grep -q '재연결 실패 FakeNetError 5/5' "$SB/s4/out" && ok "실패 5회까지만 시도·로그에 종류 이름과 횟수만" || ko "실패 횟수 로그" "$(grep -c '재연결 실패' "$SB/s4/out")건"
! grep -q "$LEAK" "$SB/s4/out" && ok "실패 로그에 예외 본문 없음(종류 이름만)" || ko "예외 본문 유출" ""
# 4회 실패 뒤 성공하면 연속이 끊겨, 두 번째 끊김에서 다시 4회 실패해도 종료하지 않음
start s4b '{"lifetimes":[[0.2,null],[0.2,null]],"connect":["ok","fail","fail","fail","fail","ok","fail","fail","fail","fail","ok"]}'
waitfor s4b calls ' connect 11 ok' 10 && sleep 0.4 && kill -0 "$(cat "$SB/s4b/pid")" 2>/dev/null && [ "$(count s4b out '재연결됨$')" = 2 ] && ok "실패 4회→성공을 두 번 반복: 연속 횟수가 초기화돼 종료하지 않음" || ko "연속 실패 초기화" "$(tail -3 "$SB/s4b/out" | tr '\n' '|')"
stop s4b
# 예외 없이 연결 안 되는 실패(실제 SDK 의 웹소켓 단계 실패)도 실패로 집계해 5연속에서 종료함
start s11 '{"lifetimes":[[0.2,null]],"connect":["ok"],"default":"silent"}'
waitexit s11 8
[ "${RC:-}" = 3 ] && [ "$(count s11 out '재연결됨$')" = 0 ] && ok "연결 안 됨(예외 없음) 5연속 → 종료 코드 3·'재연결됨' 로그 0건" || ko "silent 5연속 종료" "rc=${RC:-} 재연결됨 $(count s11 out '재연결됨$')건"
[ "$(count s11 calls ' connect [0-9]+ silent')" = 5 ] && grep -q '재연결 실패 ConnectionError 1/5' "$SB/s11/out" && grep -q '재연결 실패 ConnectionError 5/5' "$SB/s11/out" && ok "silent 연결도 실패 횟수·종류 이름(ConnectionError)으로 기록" || ko "silent 실패 로그" "$(grep -c '재연결 실패' "$SB/s11/out")건"
[ "$(count s11 calls ' runner_shutdown ')" = "$(count s11 calls ' new ')" ] && ok "실패한 새 클라이언트와 종료 직전 클라이언트까지 모두 runner 정리(생성 $(count s11 calls ' new ')개)" || ko "실패 경로 정리" "생성 $(count s11 calls ' new ') runner 종료 $(count s11 calls ' runner_shutdown ')"
# SDK 자체 복구 때 실패 횟수 초기화: 4회 실패 → 자체 복구 → 다시 끊겨 1회 실패해도 합산 5가 되지 않아 종료하지 않음
start s16 '{"lifetimes":[[0.2,2.6,3.0,null]],"connect":["ok","fail","fail","fail","fail","fail","ok"]}' LRM_SOCKET_CHECK_S=0.4 LRM_SOCKET_DOWN_S=0.5
waitfor s16 calls ' connect 7 ok' 10 && sleep 0.5 && kill -0 "$(cat "$SB/s16/pid")" 2>/dev/null && [ "$(count s16 out '재연결됨$')" = 2 ] && ok "SDK 자체 복구 때 연속 실패 횟수 초기화(4회 실패→복구→1회 실패는 종료 아님)" || ko "자체 복구 초기화" "$(tail -3 "$SB/s16/out" | tr '\n' '|')"
stop s16

# ---- 5. 정기 재연결, 0 이면 끔 ---------------------------------------------------------------
start s5 '{}' LRM_SOCKET_REFRESH_S=0.6
waitfor s5 out '정기 재연결 → 수집 rc=0' && grep -Eq "${LOGRE}정기 재연결\$" "$SB/s5/out" && ok "정기 재연결: 로그 '정기 재연결'·수집" || ko "정기 재연결" "$(head -c 200 "$SB/s5/out")"
[ "$(count s5 calls ' connect 2 ok')" -ge 1 ] && [ "$(count s5 calls ' close 1$')" = 1 ] && ok "정기 재연결: 새 클라이언트 연결 뒤 옛 클라이언트 닫음" || ko "정기 재연결 호출" "$(tr '\n' ' ' < "$SB/s5/calls" | cut -c1-200)"
sleep 1.5
n=$(count s5 calls ' connect ')
[ "$n" -ge 2 ] && [ "$n" -le 8 ] && ok "정기 재연결 주기 유지: 주기(0.6초)마다 한 번씩, 점검(0.1초)마다 재연결하지 않음 (연결 ${n}회)" || ko "정기 재연결 폭주" "연결 ${n}회"
! grep -Eq "${LOGRE}재연결됨\$" "$SB/s5/out" && ok "정기 재연결은 '재연결됨'(끊김 복구) 로그를 섞지 않음" || ko "로그 혼동" ""
stop s5
start s6 '{}' LRM_SOCKET_REFRESH_S=0
sleep 1.6
[ "$(count s6 calls ' connect ')" = 1 ] && ! grep -q '정기 재연결' "$SB/s6/out" && ok "LRM_SOCKET_REFRESH_S=0: 정기 재연결 끔" || ko "정기 재연결 끔" "$(tr '\n' ' ' < "$SB/s6/calls" | cut -c1-200)"
stop s6
start s6b '{"connect":["ok","fail","ok"]}' LRM_SOCKET_REFRESH_S=0.5
waitfor s6b out '정기 재연결 실패 FakeNetError$' && sleep 0.3 && ! grep -q '재연결 실패 FakeNetError [0-9]/' "$SB/s6b/out" && kill -0 "$(cat "$SB/s6b/pid")" 2>/dev/null && ok "정기 재연결 실패: 옛 연결 유지·종료하지 않음" || ko "정기 재연결 실패" "$(tail -3 "$SB/s6b/out" | tr '\n' '|')"
stop s6b

# ---- 6. 생존 로그 형식·주기 ------------------------------------------------------------------
# 1.3초에 이벤트 1건(봇 글이라 수집은 안 함, 수신 시각만 갱신). 그 전에는 '없음', 뒤에는 '0분 전'
EV_BOT='{"at":1.3,"type":"events_api","envelope_id":"eb","payload":{"event":{"type":"message","channel_type":"im","bot_id":"Bbot1"}}}'
start s7 "{\"events\":[$EV_BOT]}" LRM_SOCKET_ALIVE_S=0.5
sleep 2.6
n=$(count s7 out '생존 ')
[ "$n" -ge 2 ] && [ "$n" -le 5 ] && ok "생존 줄은 주기(0.5초)마다 한 줄씩, 매 점검마다 찍지 않음 (2.6초 동안 ${n}줄)" || ko "생존 줄 주기" "${n}줄"
bad=$(grep '생존' "$SB/s7/out" | grep -Evc "${LOGRE}생존 연결=(예|아니오) 마지막이벤트=(없음|[0-9]+분 전) 재연결=[0-9]+회\$" || true)
[ "$n" -ge 1 ] && [ "$bad" = 0 ] && ok "생존 줄 형식 '생존 연결=예|아니오 마지막이벤트=N분 전 재연결=n회' 고정(다른 값 없음)" || ko "생존 줄 형식" "$(grep '생존' "$SB/s7/out" | head -2 | tr '\n' '|')"
grep -q '생존 연결=예 마지막이벤트=없음 재연결=0회' "$SB/s7/out" && grep -q '생존 연결=예 마지막이벤트=0분 전 재연결=0회' "$SB/s7/out" && ok "마지막 이벤트: 수신 전 '없음', 수신 뒤 '0분 전'(봇 이벤트도 수신으로 침)" || ko "마지막 이벤트 표시" "$(grep '생존' "$SB/s7/out" | tr '\n' '|' | cut -c1-240)"
stop s7

# ---- 7. 기존 이벤트 처리 불변 ----------------------------------------------------------------
ev() { # 시각 id 종류(message|reaction_added) 사용자 채널유형 [bot_id]. 채널 ID 는 CH(기본 work 채널), 스레드 답글은 THREAD=1
  local extra=""; [ -n "${6:-}" ] && extra=",\"bot_id\":\"$6\""; [ -n "${THREAD:-}" ] && extra="$extra,\"thread_ts\":\"1.0\""
  printf '{"at":%s,"type":"events_api","envelope_id":"%s","payload":{"event":{"type":"%s","user":"%s","channel":"%s","channel_type":"%s"%s}}}' "$1" "$2" "$3" "$4" "${CH:-$CH_WORK}" "$5" "$extra"
}
EVS="$(ev 0.4 e1 message $ME channel),$(ev 1.0 e2 reaction_added $ME channel),$(ev 1.6 e3 message $ME channel Bbot1),$(ev 2.2 e4 message Uother9 channel),$(CH=DDM0000001 ev 2.8 e5 message $ME im)"
EVS="$EVS,{\"at\":3.4,\"type\":\"hello\",\"envelope_id\":\"e6\"}"
start s8 "{\"events\":[$EVS]}"
sleep 4.0
[ "$(count s8 out '채널글 → 수집 rc=0')" = 1 ] && [ "$(count s8 out '반응 → 수집 rc=0')" = 1 ] && ok "표 안 채널의 본인 글 → '채널글 → 수집', 본인 반응 → '반응 → 수집'" || ko "채널 글·반응 수집" "$(grep -c '수집' "$SB/s8/out")건"
[ "$(wc -l < "$SB/s8/hub/poll.calls" | tr -d ' ')" = 3 ] && ok "봇 자신·타인·표 밖 채널(DM 포함) 글·비 이벤트는 수집을 일으키지 않음(수집 3회=시작+채널 글+반응)" || ko "무시해야 할 이벤트" "수집 $(wc -l < "$SB/s8/hub/poll.calls" | tr -d ' ')회"
grep -q '무시 message/- channel_type=channel — 다른 사용자' "$SB/s8/out" && grep -q '무시 message/- channel_type=im$' "$SB/s8/out" && [ "$(count s8 out '무시 ')" = 2 ] && ! grep -q "Uother9\|DDM0000001" "$SB/s8/out" \
  && ok "명단 밖 사용자·표 밖 채널은 무시 사유 1줄씩(채널 종류만, 봇 자신 글은 기록 안 함, 사용자·채널 id 없음)" || ko "무시 기록" "$(grep '무시' "$SB/s8/out" | tr '\n' '|')"
[ "$(count s8 calls ' ack ')" = 6 ] && ok "모든 요청에 응답(ack) 전송" || ko "ack" "$(count s8 calls ' ack ')건"
stop s8
# 채널 이벤트: 비공개 채널(group)·스레드 답글 통과, 표 밖 채널·명단 밖 사용자 무시(채널 종류만 기록)
EVC="$(CH=$CH_DECIDE THREAD=1 ev 0.4 g1 message $ME group),$(CH=$CH_ALERT ev 1.0 g2 message $ME channel),$(CH=$CH_DECIDE ev 1.6 g3 message Uother9 group),$(CH=CXOTHER001 ev 2.2 g4 message $ME channel)"
start s8b "{\"events\":[$EVC]}"
sleep 3.4
[ "$(count s8b out '채널글\(스레드\) → 수집 rc=0')" = 1 ] && [ "$(count s8b out '채널글 → 수집 rc=0')" = 1 ] && [ "$(wc -l < "$SB/s8b/hub/poll.calls" | tr -d ' ')" = 3 ] \
  && ok "비공개 채널(group)의 스레드 답글·다른 표 채널 글 → 수집(시작+2회)" || ko "채널 이벤트 통과" "$(grep -E '수집|무시' "$SB/s8b/out" | tr '\n' '|')"
[ "$(count s8b out '무시 message/- channel_type=group — 다른 사용자$')" = 1 ] && [ "$(count s8b out '무시 message/- channel_type=channel$')" = 1 ] && ! grep -q "Uother9\|CXOTHER001\|$CH_DECIDE" "$SB/s8b/out" \
  && ok "명단 밖 사용자·표 밖 채널은 처리 없이 한 줄 로그(채널 종류만, id 없음)" || ko "무시 로그" "$(grep '무시' "$SB/s8b/out" | tr '\n' '|')"
stop s8b
# 채널 표를 못 읽으면 DM 으로 되돌리지 않고 종료 코드 2(연결 시도 전)
TABLE_OVERRIDE='' start s8c '{}'
waitexit s8c 4
[ "${RC:-}" = 2 ] && grep -q '채널 표 없음' "$SB/s8c/out" && ! grep -q '연결됨' "$SB/s8c/out" && ! grep -q ' connect ' "$SB/s8c/calls" && ok "표 없음 → 종료 코드 2·원인 안내, 연결·수집 시도 없음" || ko "표 없음" "rc=${RC:-} $(tail -2 "$SB/s8c/out" | tr '\n' '|')"
USER_OVERRIDE='' start s8e '{}'
waitexit s8e 4
[ "${RC:-}" = 2 ] && grep -q 'SLACK_USER_ID 없음' "$SB/s8e/out" && ! grep -q '연결됨' "$SB/s8e/out" && ! grep -q ' connect ' "$SB/s8e/calls" && ok "SLACK_USER_ID 비어 있음 → 종료 코드 2·안내, 연결 시도 없음(허용 명단이 열리지 않음)" || ko "사용자 ID 없음" "rc=${RC:-} $(tail -2 "$SB/s8e/out" | tr '\n' '|')"
TABLE_OVERRIDE='{"channels":' start s8d '{}'
waitexit s8d 4
[ "${RC:-}" = 2 ] && grep -q '채널 표 읽기 실패' "$SB/s8d/out" && ! grep -q '연결됨' "$SB/s8d/out" && ok "표 JSON 깨짐 → 종료 코드 2·원인 안내" || ko "표 깨짐" "rc=${RC:-} $(tail -2 "$SB/s8d/out" | tr '\n' '|')"
# 재연결로 만든 새 클라이언트(2번)가 받은 이벤트도 처리·응답해야 함(리스너 누락 검출)
start s15 "{\"lifetimes\":[[0.2,null]],\"events_client\":2,\"events\":[$(ev 0.3 en message $ME channel)]}"
waitfor s15 out '채널글 → 수집 rc=0' 8 && waitfor s15 calls ' ack 2 en' && ok "새 클라이언트에 리스너가 붙어 이벤트 처리·ack(채널글 → 수집)" || ko "새 클라이언트 리스너" "$(tr '\n' ' ' < "$SB/s15/calls" | cut -c1-200)"
stop s15
# runner 정리가 예외를 내도 재연결은 계속되고 로그에는 종류 이름만 남음
start s14 '{"lifetimes":[[0.2,null]],"runner_error":true}'
waitfor s14 out '재연결 → 수집 rc=0' && grep -q '정리 runner 실패 FakeNetError' "$SB/s14/out" && kill -0 "$(cat "$SB/s14/pid")" 2>/dev/null && ok "runner 정리 예외는 삼키고 종류 이름만 로그" || ko "정리 예외 처리" "$(tail -3 "$SB/s14/out" | tr '\n' '|')"
stop s14

# runner 종료가 영구 대기해도(SDK join 상한 없음) 정리는 상한(0.5초) 안에 돌아와 감시를 이어감. 상한이 없으면 재연결 로그가 안 나와 대기 시간 초과로 실패
start s17 '{"lifetimes":[[0.2,null]],"runner_hang":true}' LRM_SOCKET_RETIRE_TIMEOUT_S=0.5 LRM_SOCKET_ALIVE_S=0.25
waitfor s17 out '재연결 → 수집 rc=0' 3 && waitfor s17 out '생존 연결=예 마지막이벤트=없음 재연결=1회' 3 && kill -0 "$(cat "$SB/s17/pid")" 2>/dev/null && ok "runner 종료가 영구 대기해도 상한 안에 정리가 돌아와 재연결·생존 기록이 이어짐" || ko "runner 정리 상한" "$(tail -3 "$SB/s17/out" | tr '\n' '|')"
[ "$(count s17 out '정리 runner 시간 초과 0\.5초$')" = 1 ] && grep -Eq "${LOGRE}정리 runner 시간 초과 0\.5초\$" "$SB/s17/out" && ok "시간 초과 로그 한 줄('정리 runner 시간 초과 0.5초')" || ko "시간 초과 로그" "$(grep -c '시간 초과' "$SB/s17/out")건 $(grep '시간 초과' "$SB/s17/out" | head -1)"
stop s17

# ---- 7b. 수집 잠금 중이면 짧게 재시도 -----------------------------------------------------------
# 시작 수집이 잠금(skipped=locked)을 2회 받아도 재시도로 3번째에 끝남. 재시도 간격은 0.2초로 줄여 시험
start sl1 '{}' FAKE_POLL_LOCKED_N=2
waitfor sl1 out '시작 → 수집 rc=0 \{"ok":1\}' 4
[ "$(wc -l < "$SB/sl1/hub/poll.calls" | tr -d ' ')" = 3 ] && [ "$(count sl1 out '시작 → 수집 rc=0 .*locked')" = 2 ] && ok "잠금 2회 → 재시도로 3번째 수집 완료(이벤트 유실 없음)" || ko "잠금 재시도" "수집 $(wc -l < "$SB/sl1/hub/poll.calls" 2>/dev/null | tr -d ' ')회 $(grep -c locked "$SB/sl1/out")"
sleep 0.6
[ "$(wc -l < "$SB/sl1/hub/poll.calls" | tr -d ' ')" = 3 ] && ok "성공 뒤 재시도 중단" || ko "성공 뒤 재시도" "수집 $(wc -l < "$SB/sl1/hub/poll.calls" | tr -d ' ')회"
stop sl1
# 항상 잠금: 상한(2회)까지만 재시도하고 포기 로그. 총 수집 3회
start sl2 '{}' FAKE_POLL_LOCKED_N=99 LRM_SOCKET_RETRY_MAX=2
waitfor sl2 out '잠금 재시도 2회 초과, 주기 수집에 맡김' 4
sleep 0.6
[ "$(wc -l < "$SB/sl2/hub/poll.calls" | tr -d ' ')" = 3 ] && [ "$(count sl2 out '잠금 재시도 2회 초과')" = 1 ] && ok "상한 초과 → 포기·로그 1줄, 더는 재시도 안 함(수집 3회)" || ko "재시도 상한" "수집 $(wc -l < "$SB/sl2/hub/poll.calls" 2>/dev/null | tr -d ' ')회"
stop sl2
# 재시도 대기 중 새 이벤트: 기존 대기를 대체해 수집이 누적되지 않음. 시작 수집(잠금) 0.1초 뒤 0.5초에 채널글 → 이후 잠금 풀림
start sl3 "{\"events\":[$(ev 0.5 e1 message $ME channel)]}" FAKE_POLL_LOCKED_N=3 LRM_SOCKET_RETRY_S=0.6
waitfor sl3 out '채널글 → 수집 rc=0 \{"ok":1\}' 6
sleep 1.5
[ "$(wc -l < "$SB/sl3/hub/poll.calls" | tr -d ' ')" -le 5 ] && [ "$(count sl3 out '수집 rc=0 \{"ok":1\}')" = 1 ] && ok "재시도 대기 중 새 이벤트는 대기를 대체(타이머 1개, 성공 1회)" || ko "재시도·이벤트 합침" "수집 $(wc -l < "$SB/sl3/hub/poll.calls" | tr -d ' ')회 $(grep -c '수집' "$SB/sl3/out")줄"
stop sl3
# JSON 파싱 실패(잠금 아님)는 재시도하지 않음
start sl4 '{}' FAKE_POLL_RAW='not json locked'
waitfor sl4 out '시작 → 수집 rc=0 not json' 3
sleep 0.8
[ "$(wc -l < "$SB/sl4/hub/poll.calls" | tr -d ' ')" = 1 ] && ok "stdout 이 JSON 이 아니면 재시도 안 함" || ko "파싱 실패 재시도" "수집 $(wc -l < "$SB/sl4/hub/poll.calls" | tr -d ' ')회"
stop sl4

# 수집 실행 중 새 이벤트가 이미 수집을 예약했으면 잠금 응답 뒤 재시도를 예약하지 않음(예약하면 이벤트 수집이 재시도 간격만큼 밀림).
# 묶음 1초·수집 0.8초·재시도 간격 3초: 시작 수집(1.0~1.8초) 중 1.3초에 채널글 → 이벤트 수집은 2.3초. 재시도가 대체하면 '채널글' 수집이 4.8초 이후라 시간 초과
start sl5 "{\"events\":[$(ev 1.3 e1 message $ME channel)]}" FAKE_POLL_LOCKED_N=1 FAKE_POLL_SLEEP=0.8 LRM_SOCKET_DEBOUNCE_S=1.0 LRM_SOCKET_RETRY_S=3.0
waitfor sl5 out '채널글 → 수집 rc=0 \{"ok":1\}' 4 && [ "$(wc -l < "$SB/sl5/hub/poll.calls" | tr -d ' ')" = 2 ] && ok "수집 실행 중 새 이벤트가 있으면 재시도 예약 안 함(이벤트 수집이 간격에 안 밀림)" || ko "실행 중 이벤트·재시도" "수집 $(wc -l < "$SB/sl5/hub/poll.calls" 2>/dev/null | tr -d ' ')회 $(grep -c '수집' "$SB/sl5/out")줄"
stop sl5
# 재시도 0 = 끔: 잠금이어도 재시도 없이 포기
start sl6 '{}' FAKE_POLL_LOCKED_N=99 LRM_SOCKET_RETRY_MAX=0
waitfor sl6 out '잠금 재시도 0회 초과, 주기 수집에 맡김' 3
sleep 0.6
[ "$(wc -l < "$SB/sl6/hub/poll.calls" | tr -d ' ')" = 1 ] && ok "LRM_SOCKET_RETRY_MAX=0 → 재시도 끔(수집 1회)" || ko "재시도 끔" "수집 $(wc -l < "$SB/sl6/hub/poll.calls" 2>/dev/null | tr -d ' ')회"
stop sl6
# LRM_SOCKET_RETRY_MAX 파싱: 정수만 허용, 0 은 끔, 음수·소수·inf·문자열은 기본값(100)
for v in 0 7 -1 0.5 inf nan abc ""; do
  case $v in 0) w=0 ;; 7) w=7 ;; *) w=100 ;; esac
  got=$(env -i PATH="$PATH" LRM_SOCKET_RETRY_MAX="$v" python3 -I "$HERE/driver.py" --defaults "$SOCK" 2>&1 | grep -o 'retry_max=[0-9]*')
  [ "$got" = "retry_max=$w" ] && ok "LRM_SOCKET_RETRY_MAX='$v' → $w" || ko "RETRY_MAX 파싱 '$v'" "$got"
done

# ---- 8. 설정 오류·첫 연결 실패(기존 종료 코드 2) ---------------------------------------------------
APP_OVERRIDE="notoken" start s9 '{}'
waitexit s9 4
[ "${RC:-}" = 2 ] && grep -q 'SLACK_APP_TOKEN(xapp-) 또는 SLACK_BOT_TOKEN 없음' "$SB/s9/out" && ok "xapp- 토큰 없음 → 종료 코드 2·안내 한 줄" || ko "토큰 없음" "rc=${RC:-}"
start s10 '{"connect":["fail"]}'
waitexit s10 4
[ "${RC:-}" = 2 ] && grep -q '연결 실패 FakeNetError — SLACK_APP_TOKEN·네트워크 확인' "$SB/s10/out" && ! grep -q "$LEAK" "$SB/s10/out" && ok "첫 연결 실패 → 종료 코드 2·종류 이름만" || ko "첫 연결 실패" "rc=${RC:-}"
start s12 '{"connect":["silent"]}'
waitexit s12 4
[ "${RC:-}" = 2 ] && grep -q '연결 실패 ConnectionError — SLACK_APP_TOKEN·네트워크 확인' "$SB/s12/out" && ! grep -Eq "${LOGRE}연결됨\$" "$SB/s12/out" && [ ! -e "$SB/s12/hub/poll.calls" ] && ok "첫 연결이 예외 없이 안 붙음 → 종료 코드 2·'연결됨'·수집 없음" || ko "첫 연결 silent" "rc=${RC:-} $(head -c 160 "$SB/s12/out")"
[ "$(count s12 calls ' runner_shutdown 1$')" = 1 ] && ok "첫 연결 실패 때도 클라이언트 정리" || ko "첫 연결 실패 정리" "$(tr '\n' ' ' < "$SB/s12/calls" | cut -c1-200)"

# 기본 주기(환경 변수 없음): 감시 30초·끊김 60초·정기 재연결 6시간·생존 10분·묶음 2초·잠금 재시도 3초×100회·runner 정리 상한 5초
want='Timing(check_s=30.0, down_s=60.0, refresh_s=21600.0, alive_s=600.0, debounce_s=2.0, retry_s=3.0, retry_max=100) retire_timeout_s=5.0'
got=$(env -i PATH="$PATH" python3 -I "$HERE/driver.py" --defaults "$SOCK" 2>&1)
[ "$got" = "$want" ] && ok "Timing.from_env 기본값 30·60·21600·600·2초·재시도 3초×100회·정리 상한 5초" || ko "기본값" "$got"

# ---- 10. 결정 카드 버튼(interactive) -----------------------------------------------------------
# 가짜 orca: 받은 인자를 orca.calls 에 남김. 메인 터미널 핸들은 main.env 에서 읽음
cat > "$SB/fake_orca.sh" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >> "$FAKE_ORCA_LOG"
case "$*" in  # 전송 전 메인 확인(terminal show)에는 정상 메인 터미널로 응답
  "terminal show"*) printf '{"ok":true,"result":{"terminal":{"handle":"term-main","connected":true,"writable":true,"worktreePath":"/fake/main","agentIdentity":"claude"}}}\n' ;;
  "terminal list"*) printf '{"ok":true,"result":{"terminals":[{"handle":"term-hub1","title":"알파","worktreePath":"/x/coord-alpha-hub","agentIdentity":"claude","connected":true,"writable":true,"orphaned":false,"lastOutputAt":1}]}}\n' ;;
  "orchestration worker-list"*) printf '{"ok":true,"result":{"workers":[]}}\n' ;;
  "terminal send --terminal term-hub1"*) [ -z "${FAKE_HUB_FAIL:-}" ] || { printf '{"ok":false,"error":{"code":"terminal_handle_stale"}}\n'; exit 1; } ;;
esac
SH
chmod +x "$SB/fake_orca.sh"
MSG='{"ts":"1794383274.541929","text":"주제","attachments":[{"color":"#F2994A","blocks":[{"type":"section","text":{"type":"mrkdwn","text":"*시험 결정*\n배경"}},{"type":"actions","block_id":"lrm_decide:D-T1","elements":[]}]}]}'
act() { # 시각 id 사용자 action_id value 글자
  printf '{"at":%s,"type":"interactive","envelope_id":"%s","payload":{"type":"block_actions","user":{"id":"%s"},"trigger_id":"trg1","channel":{"id":"Dch1"},"message":%s,"actions":[{"block_id":"lrm_decide:D-T1","action_id":"%s","value":"%s","text":{"type":"plain_text","text":"%s"}}]}}' "$1" "$2" "$3" "$MSG" "$4" "$5" "$6"
}
SUB='{"at":0.9,"type":"interactive","envelope_id":"i3","payload":{"type":"view_submission","user":{"id":"'$ME'"},"view":{"callback_id":"lrm_custom","private_metadata":"{\"did\":\"D-T2\",\"channel\":\"Dch1\",\"ts\":\"1794383274.999999\"}","state":{"values":{"answer":{"text":{"value":"둘 다  섞어서"}}}}}}}'
EVB="$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안'),$(act 0.6 i2 $ME custom 'D-T1|custom' '직접 입력'),$SUB,$(act 1.2 i4 Uother9 pick_1 'D-T1|1' '1. A')"
mkdir -p "$SB/s20/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s20/hub/main.env"
start s20 "{\"events\":[$EVB],\"history\":[$MSG]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s20/orca.calls"
waitfor s20 out '결정 D-T1 버튼 답 기록 · 받을 세션 없음 → 메인 확인 카드' 4 && ok "세션 없는 답 → 로그에 '받을 세션 없음' 명시" || ko "세션 없음 로그" "$(cut -c1-160 "$SB/s20/out" 2>/dev/null | tail -3)"
sleep 0.8
[ "$(count s20 calls ' ack 1 i[1-4]')" = 4 ] && ok "버튼·모달 요청 모두 ack" || ko "버튼 ack" "$(count s20 calls ' ack 1 i')"
grep -q 'web chat_update .*✅ 2. B 안 선택됨' "$SB/s20/calls" && ! grep -q 'web chat_update .*"type": "actions"' "$SB/s20/calls" && ok "선택 → 카드를 '✅ 선택됨'으로 갱신·버튼 제거" || ko "카드 갱신" "$(grep 'web chat_update' "$SB/s20/calls" | head -1 | cut -c1-200)"
grep -q 'web views_open .*"callback_id": "lrm_custom"' "$SB/s20/calls" && ok "'직접 입력' → 모달 열기" || ko "모달" ""
grep -q '결정 D-T1 = 선택 2(B 안) (버튼) (1794383274.541929)' "$SB/s20/hub/hub-inbox/main.jsonl" && grep -q '결정 D-T2 답(자유 글): 둘 다 섞어서 (1794383274.999999)' "$SB/s20/hub/hub-inbox/main.jsonl" && ! grep -q 'terminal send' "$SB/s20/orca.calls" && ok "선택·직접 입력 모두 메인 받은 편지함에 기록(결정 번호 머리줄, 터미널 send 없음)" || ko "메인 전달" "$(cat "$SB/s20/hub/hub-inbox/main.jsonl" 2>/dev/null | cut -c1-200)"
[ "$(grep -c '"type": "button"' "$SB/s20/hub/slack-inbox.jsonl")" = 2 ] && grep -q '"pick": 2' "$SB/s20/hub/slack-inbox.jsonl" && [ "$(grep -c 1794383274.541929 "$SB/s20/hub/slack-done.txt")" = 1 ] && [ "$(grep -c 1794383274.999999 "$SB/s20/hub/slack-done.txt")" = 1 ] && ok "inbox 기록 2건·done 처리" || ko "기록" "$(wc -l < "$SB/s20/hub/slack-inbox.jsonl" 2>/dev/null)"
! grep -q '= 1. A' "$SB/s20/hub/hub-inbox/main.jsonl" && ok "다른 사용자 클릭은 무시" || ko "남의 클릭" ""
stop s20

# 직접 입력이 질문이면 답으로 기록하지 않음: 카드 버튼 유지·안내 한 줄·원문은 kind=question 으로 전달. 이어서 버튼을 누르면 정상 답
qsub() { printf '{"at":%s,"type":"interactive","envelope_id":"%s","payload":{"type":"view_submission","user":{"id":"%s"},"view":{"callback_id":"lrm_custom","private_metadata":"{\\"did\\":\\"D-T1\\",\\"channel\\":\\"Dch1\\",\\"ts\\":\\"1794383274.541929\\"}","state":{"values":{"answer":{"text":{"value":"%s"}}}}}}}' "$1" "$2" "$ME" "$3"; }
mkdir -p "$SB/s30/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s30/hub/main.env"
start s30 "{\"events\":[$(qsub 0.4 q1 '이건 왜 필요한가요?'),$(act 1.4 q2 $ME pick_2 'D-T1|2' '2. B 안')],\"history\":[$MSG]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s30/orca.calls"
waitfor s30 out '결정 D-T1 질문 받음' 4 && waitfor s30 out '결정 D-T1 버튼 답 기록' 4 && sleep 0.5
q=$(grep -m1 'web chat_update' "$SB/s30/calls")
printf '%s' "$q" | grep -q '💬 질문 받음 ([0-9][0-9]-[0-9][0-9] [0-9][0-9]:[0-9][0-9]) — 답을 받은 뒤 버튼으로 고르세요' && printf '%s' "$q" | grep -q '"type": "actions"' && ok "질문 → 카드에 '💬 질문 받음' 한 줄, 버튼 유지" || ko "질문 카드" "$(printf '%s' "$q" | cut -c1-240)"
grep -q '"kind":"question"' "$SB/s30/hub/hub-inbox/main.jsonl" && grep -q '결정 D-T1 질문(직접 입력, 답 아님·카드 버튼은 열려 있음): 이건 왜 필요한가요?' "$SB/s30/hub/hub-inbox/main.jsonl" && ok "질문 원문은 kind=question 으로 전달(답 머리 아님)" || ko "질문 전달" "$(cut -c1-200 "$SB/s30/hub/hub-inbox/main.jsonl" 2>/dev/null)"
[ "$(grep -c '"type": "button"' "$SB/s30/hub/slack-inbox.jsonl")" = 1 ] && grep -q '"pick": 2' "$SB/s30/hub/slack-inbox.jsonl" && ! grep -q '"action": "custom"' "$SB/s30/hub/slack-inbox.jsonl" && [ "$(grep -c '"kind":"answer"' "$SB/s30/hub/hub-inbox/main.jsonl")" = 1 ] && ok "질문은 claim 없음 — 뒤이은 버튼 클릭이 첫 답으로 기록" || ko "질문 후 답" "$(cat "$SB/s30/hub/slack-inbox.jsonl" 2>/dev/null | cut -c1-200)"
[ "$(grep -c '"state": "main"' "$SB/s30/hub/answer-delivery.jsonl")" = 1 ] && ok "질문은 전달 기록(answer-delivery)을 남기지 않음" || ko "질문 전달 기록" "$(cat "$SB/s30/hub/answer-delivery.jsonl")"
stop s30

# 멈춤 버튼: 답 아님(claim 없음·버튼 유지), decide-tier.jsonl 에 hold 기록, 작업자에게 기다리라고 전달. 이어서 버튼을 누르면 정상 답
mkdir -p "$SB/s35/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s35/hub/main.env"
start s35 "{\"events\":[$(act 0.4 h1 $ME hold 'D-T1|hold' '내가 볼게(멈춤)'),$(act 1.4 h2 $ME pick_2 'D-T1|2' '2. B 안')],\"history\":[$MSG]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s35/orca.calls"
waitfor s35 out '결정 D-T1 멈춤 받음' 4 && waitfor s35 out '결정 D-T1 버튼 답 기록' 4 && sleep 0.5
grep -m1 'web chat_update' "$SB/s35/calls" | grep -q '⏸ 멈춤' && grep -m1 'web chat_update' "$SB/s35/calls" | grep -q '"type": "actions"' && ok "멈춤 → 카드에 '⏸ 멈춤' 한 줄, 버튼 유지" || ko "멈춤 카드" "$(grep -m1 'web chat_update' "$SB/s35/calls" | cut -c1-200)"
grep -q '"kind": "hold", "decision_id": "D-T1"' "$SB/s35/hub/decide-tier.jsonl" && ok "멈춤 기록(decide-tier.jsonl hold)" || ko "멈춤 기록" "$(cat "$SB/s35/hub/decide-tier.jsonl" 2>/dev/null)"
grep -q '결정 D-T1 멈춤: 사용자가' "$SB/s35/hub/hub-inbox/main.jsonl" && [ "$(grep -c '"type": "button"' "$SB/s35/hub/slack-inbox.jsonl")" = 1 ] && grep -q '"pick": 2' "$SB/s35/hub/slack-inbox.jsonl" \
  && ok "멈춤은 작업자 쪽에 전달되고 답으로 치지 않음 — 뒤이은 버튼이 첫 답" || ko "멈춤 전달" "$(cut -c1-200 "$SB/s35/hub/hub-inbox/main.jsonl" 2>/dev/null)"
stop s35

# 작업 스레드 안의 카드: 스레드 답글은 채널 이력(conversations.history)에 안 나옴. 카드 원문을 스레드에서 읽어야 직접 입력 뒤에도 본문이 남음
TMSG='{"ts":"1794383300.000200","thread_ts":"1794383300.000100","text":"주제","attachments":[{"color":"#F2994A","blocks":[{"type":"section","text":{"type":"mrkdwn","text":"*스레드 결정*\n스레드 배경"}},{"type":"actions","block_id":"lrm_decide:D-T7","elements":[]}]}]}'
tact() { MSG="$TMSG" act "$1" "$2" "$3" "$4" "$5" "$6" | sed 's/D-T1/D-T7/g'; }
tsub() { printf '{"at":%s,"type":"interactive","envelope_id":"%s","payload":{"type":"view_submission","user":{"id":"%s"},"view":{"callback_id":"lrm_custom","private_metadata":"{\\"did\\":\\"%s\\",\\"channel\\":\\"Dch1\\",\\"ts\\":\\"%s\\",\\"thread_ts\\":\\"1794383300.000100\\"}","state":{"values":{"answer":{"text":{"value":"%s"}}}}}}}' "$1" "$2" "$ME" "$3" "$4" "$5"; }
mkdir -p "$SB/s50/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s50/hub/main.env"
start s50 "{\"events\":[$(tact 0.4 t1 $ME custom 'D-T7|custom' '직접 입력'),$(tsub 0.8 t2 D-T7 1794383300.000200 '둘을 합쳐서')],\"history\":[$MSG],\"replies\":[$TMSG]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s50/orca.calls"
waitfor s50 calls 'web chat_update' 4 && sleep 0.5
grep 'web views_open' "$SB/s50/calls" | grep -q 'thread_ts.*1794383300.000100' && ok "스레드 카드의 '직접 입력' → 모달이 스레드 번호를 기억" || ko "스레드 모달" "$(grep 'web views_open' "$SB/s50/calls" | cut -c1-200)"
grep 'web chat_update' "$SB/s50/calls" | grep '1794383300.000200' | grep -q '스레드 배경' && grep 'web chat_update' "$SB/s50/calls" | grep -q '직접 입력: 둘을 합쳐서 선택됨' && ok "스레드 카드에 직접 입력으로 답해도 카드 본문이 남음" || ko "스레드 카드 본문" "$(grep 'web chat_update' "$SB/s50/calls" | cut -c1-260)"
grep -q '결정 D-T7 답(자유 글): 둘을 합쳐서' "$SB/s50/hub/hub-inbox/main.jsonl" && ok "스레드 카드의 직접 입력 답도 전달" || ko "스레드 답 전달" "$(cut -c1-200 "$SB/s50/hub/hub-inbox/main.jsonl" 2>/dev/null)"
stop s50
# 카드 원문을 어디서도 못 읽으면 카드를 빈 내용으로 덮어쓰지 않음(본문이 지워짐). 답 기록·전달은 그대로
mkdir -p "$SB/s51/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s51/hub/main.env"
start s51 "{\"events\":[$(tsub 0.4 u1 D-T8 1794383300.000900 '원문 없는 카드')],\"history\":[$MSG],\"replies\":[]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s51/orca.calls"
waitfor s51 hub/hub-inbox/main.jsonl 'D-T8' 4 && sleep 0.3
! grep -q 'web chat_update' "$SB/s51/calls" && grep -q '결정 D-T8 답(자유 글): 원문 없는 카드' "$SB/s51/hub/hub-inbox/main.jsonl" && ok "카드 원문을 못 읽으면 카드는 그대로 두고 답만 기록·전달" || ko "원문 없는 카드" "$(grep 'web chat_update' "$SB/s51/calls" | cut -c1-200)"
stop s51

# 같은 결정에 먼저 온 답만 인정: Slack 끼리 겹침, 문서 사이트가 먼저 답한 경우 모두 기록·전달 없이 카드에 사유만 남김
mkdir -p "$SB/s22/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s22/hub/main.env"
printf '%s\n' '{"type":"button","parent_ts":"1794383274.541929","decision_id":"D-T3","kind":"decide","action":"pick","pick":1,"source":"docsite"}' > "$SB/s22/hub/slack-inbox.jsonl"
act3() { act "$1" "$2" "$3" "$4" "$5" "$6" | sed 's/D-T1/D-T3/g'; }
start s22 "{\"events\":[$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안'),$(act 0.6 i2 $ME pick_1 'D-T1|1' '1. A 안'),$(act3 0.8 i3 $ME pick_1 'D-T3|1' '1. A 안')]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s22/orca.calls"
waitfor s22 out '결정 D-T3 버튼 답 무시' 4 && sleep 0.5
[ "$(grep -c '"decision_id": "D-T1"' "$SB/s22/hub/slack-inbox.jsonl")" = 1 ] && grep -q '"pick": 2' "$SB/s22/hub/slack-inbox.jsonl" && [ "$(grep -c 'D-T1 = ' "$SB/s22/hub/hub-inbox/main.jsonl")" = 1 ] && ! grep -q 'D-T1 = 선택 1' "$SB/s22/hub/hub-inbox/main.jsonl" && ok "Slack 끼리 겹치면 먼저 온 답만 기록·메인 전달" || ko "Slack 중복" "$(cat "$SB/s22/hub/hub-inbox/main.jsonl" 2>/dev/null | cut -c1-160)"
grep -q '이미 Slack 에서 답함' "$SB/s22/calls" && grep -q '이미 문서 사이트에서 답함' "$SB/s22/calls" && ok "늦은 답은 카드에 '이미 Slack/문서 사이트에서 답함' 표시" || ko "늦은 답 표시" "$(grep 'chat_update' "$SB/s22/calls" | cut -c1-160)"
! grep -q 'D-T3' "$SB/s22/hub/hub-inbox/main.jsonl" && [ "$(grep -c '"decision_id": "D-T3"' "$SB/s22/hub/slack-inbox.jsonl")" = 0 ] && ok "문서 사이트가 먼저 답한 결정은 기록·전달 추가 없음" || ko "문서 사이트 선답" ""
stop s22

# 결정을 올린 허브가 기록(hub-reports)에 있으면 허브 코디네이터에 직접 전달 + 메인엔 참고 한 줄. 허브 전송이 실패하면 메인에 대리 전달
for n in s23 s24; do
  mkdir -p "$SB/$n/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/$n/hub/main.env"
  printf 'alpha\t알파\t-\t-\t-\n' > "$SB/$n/hub/hubs.tsv"
  printf '{"decision_id":"D-T1","hub":"alpha"}\n' > "$SB/$n/hub/hub-reports.jsonl"
done
start s23 "{\"events\":[$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안')]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s23/orca.calls" HUB_PROC_TABLE="$SB/none"
waitfor s23 out '결정 D-T1 버튼 답 기록 · 허브 alpha 전달 성공' 6
grep -q -- '--terminal term-hub1 --text 사용자 원문: 결정 D-T1 = 선택 2(B 안) (버튼) (출처: Slack)' "$SB/s23/orca.calls" && grep -q '"text":"\[Slack→메인 참고\] alpha 허브에 직접 전달함' "$SB/s23/hub/hub-inbox/main.jsonl" && ! grep -q -- '--terminal term-main' "$SB/s23/orca.calls" && ! grep -q '"text":"\[Slack→메인\] 결정' "$SB/s23/hub/hub-inbox/main.jsonl" && ok "허브 기록 있음 → 허브에 '사용자 원문: … (출처: Slack)' 직접 전달·메인엔 참고 한 줄만" || ko "허브 직접 전달" "$(cut -c1-140 "$SB/s23/orca.calls" 2>/dev/null)"
stop s23
start s24 "{\"events\":[$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안')]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s24/orca.calls" HUB_PROC_TABLE="$SB/none" FAKE_HUB_FAIL=1
waitfor s24 out '결정 D-T1 버튼 답 기록 · 세션에 닿지 않음 → 메인 대리 기록' 6 && ok "세션 전달 실패 → 로그에 '세션에 닿지 않음' 명시" || ko "세션 실패 로그" "$(cut -c1-160 "$SB/s24/out" 2>/dev/null | tail -3)"
grep -q '"text":"\[Slack→메인\] (alpha 허브에 전달하지 못해 대리 전달: terminal_handle_stale) 사용자 원문: 결정 D-T1 = 선택 2(B 안) (버튼) (출처: Slack)' "$SB/s24/hub/hub-inbox/main.jsonl" && ! grep -q -- '--terminal term-main' "$SB/s24/orca.calls" && [ "$(grep -c -- '--terminal term-hub1 --text' "$SB/s24/orca.calls")" = 1 ] && ok "허브 전송 실패 → 메인에 원문 대리 전달(허브 재전송 없음)" || ko "대리 전달" "$(cut -c1-160 "$SB/s24/orca.calls" 2>/dev/null)"
stop s24

# 메인 전달 실패(받은 편지함 쓰기 실패) → 카드 스레드에 warn 경고
printf '#!/bin/sh\nexit 1\n' > "$SB/bad_orca.sh"; chmod +x "$SB/bad_orca.sh"
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "$FAKE_NOTIFY_LOG"\n' > "$SB/fake_notify.sh"; chmod +x "$SB/fake_notify.sh"
mkdir -p "$SB/s21/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s21/hub/main.env"; : > "$SB/s21/hub/hub-inbox"  # 편지함 폴더 자리를 파일로 막음
start s21 "{\"events\":[$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안')]}" LRM_ORCA="$SB/bad_orca.sh" LRM_NOTIFY="$SB/fake_notify.sh" FAKE_NOTIFY_LOG="$SB/s21/notify.calls"
waitfor s21 out '메인 전달 실패' 4 && waitfor s21 notify.calls 'thread 1794383274.541929 메인 전달 실패' 4 && grep -q -- '--kind warn' "$SB/s21/notify.calls" && ok "메인 전달 실패 → 카드 스레드에 warn" || ko "전달 실패 경고" "$(cat "$SB/s21/notify.calls" 2>/dev/null)"
stop s21

# 먼저 온 답이 전달 전에 끊겼으면(전달 기록은 오래된 pending 뿐) 늦은 클릭이 그 답 원문을 1회 다시 전달함. 전달은 버튼 처리 스레드 밖
mkdir -p "$SB/s26/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s26/hub/main.env"
printf '%s\n' '{"type":"button","parent_ts":"1794383274.541929","decision_id":"D-T1","kind":"decide","option_text":"2. B 안","action":"pick","pick":2,"source":"slack"}' > "$SB/s26/hub/slack-inbox.jsonl"
printf '%s\n' '{"decision_id":"D-T1","parent_ts":"1794383274.541929","state":"pending","ok":null,"at":1}' > "$SB/s26/hub/answer-delivery.jsonl"
start s26 "{\"events\":[$(act 0.4 i1 $ME pick_1 'D-T1|1' '1. A 안'),$(act 0.8 i2 $ME pick_1 'D-T1|1' '1. A 안')]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s26/orca.calls"
waitfor s26 out '원문 다시 전달' 4 && waitfor s26 out '결정 D-T1 버튼 답 기록 · 받을 세션 없음 → 메인 확인 카드' 4 && sleep 0.5
[ "$(grep -c 'D-T1 = 선택 2(B 안)' "$SB/s26/hub/hub-inbox/main.jsonl")" = 1 ] && ! grep -q 'D-T1 = 선택 1' "$SB/s26/hub/hub-inbox/main.jsonl" && grep -q '이전 답의 전달 기록이 없어 다시 전달함' "$SB/s26/calls" && ok "전달 기록 없는 이전 답 → 늦은 클릭이 원문을 1회만 다시 전달·안내" || ko "재전달" "$(cut -c1-160 "$SB/s26/hub/hub-inbox/main.jsonl" 2>/dev/null)"
stop s26

# 전달 중 예외(허브 보고 기록이 깨짐) → 스레드가 조용히 죽지 않고 종류만 로그 + 카드 스레드 경고. 본문·traceback 은 남기지 않음
mkdir -p "$SB/s27/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s27/hub/main.env"; printf 'alpha\t알파\t-\t-\t-\n' > "$SB/s27/hub/hubs.tsv"
printf '%s\n' '{"decision_id":"D-T1","hub":["alpha"]}' > "$SB/s27/hub/hub-reports.jsonl"
start s27 "{\"events\":[$(act 0.4 i1 $ME pick_2 'D-T1|2' '2. B 안')]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s27/orca.calls" LRM_NOTIFY="$SB/fake_notify.sh" FAKE_NOTIFY_LOG="$SB/s27/notify.calls" HUB_PROC_TABLE="$SB/none"
waitfor s27 out '결정 D-T1 전달 예외 TypeError' 4 && waitfor s27 notify.calls '전달 예외' 4 && grep -q -- '--kind warn' "$SB/s27/notify.calls" && ! grep -q 'Traceback' "$SB/s27/out" && ok "전달 예외 → 종류만 로그(traceback 없음)·카드 스레드 warn, 답 기록은 유지" || ko "전달 예외" "$(tail -c 300 "$SB/s27/out")"
[ "$(grep -c '"decision_id": "D-T1"' "$SB/s27/hub/slack-inbox.jsonl")" = 1 ] && ok "예외 뒤에도 inbox 답 기록 1건 유지(재전달 대상으로 남음)" || ko "예외 뒤 기록" ""
stop s27

# 문서 사이트에서 답한 결정의 Slack 카드를 감시 회차가 닫음(버튼 제거 + '문서 사이트' 표기). 한 번만, 이미 닫힌 카드는 갱신 없음
mkdir -p "$SB/s28/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s28/hub/main.env"
printf '%s\n' '{"type":"button","parent_ts":"1794383274.541929","channel":"Dch1","title":"시험 결정","decision_id":"D-T1","kind":"decide","option_text":"2. B 안","action":"pick","pick":2,"source":"docsite","received_at":1794383300}' > "$SB/s28/hub/slack-inbox.jsonl"
start s28 "{\"history\":[$MSG]}" LRM_SOCKET_CHECK_S=0.3 LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s28/orca.calls"
waitfor s28 out '결정 D-T1 문서 사이트 답 — Slack 카드 닫음' 5 && sleep 1
[ "$(grep -c 'web chat_update' "$SB/s28/calls")" = 1 ] && grep -q 'web chat_update .*✅ 2. B 안 선택됨 — 문서 사이트' "$SB/s28/calls" && ! grep -q 'web chat_update .*"type": "actions"' "$SB/s28/calls" && [ "$(grep -c 1794383274.541929 "$SB/s28/hub/docsite-card-closed.txt")" = 1 ] && ok "문서 사이트 답 → Slack 카드 1회만 닫음(버튼 제거·표기)·기록" || ko "카드 닫기" "$(grep 'web ' "$SB/s28/calls" | cut -c1-160)"
[ ! -s "$SB/s28/orca.calls" ] && ok "카드 닫기는 허브·메인 전달을 하지 않음" || ko "카드 닫기 전달" "$(cat "$SB/s28/orca.calls")"
stop s28
mkdir -p "$SB/s29/hub"; cp "$SB/s28/hub/slack-inbox.jsonl" "$SB/s29/hub/"; printf '1794383274.541929\n' > "$SB/s29/hub/docsite-card-closed.txt"
start s29 "{\"history\":[$MSG]}" LRM_SOCKET_CHECK_S=0.3 LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s29/orca.calls"
sleep 1.5; [ "$(grep -c 'web ' "$SB/s29/calls")" = 0 ] && ok "이미 닫은 카드는 Slack 을 다시 부르지 않음" || ko "재닫기" "$(grep 'web ' "$SB/s29/calls" | cut -c1-120)"
stop s29

# ---- 8-1. 작업판에서 보낸 결정 카드: 버튼 답 → 그 카드에만 기록(board-answer), 허브·메인 받은 편지함 없음 ----
BD="$SB/board"; mkdir -p "$BD"
(cd "$BD" && git init -q && bd init --prefix t -q >/dev/null 2>&1) || ko "임시 작업판" ""
SCR="$HERE/../../hubs/scripts"
DOC="$SB/doc.html"  # board-ask 결정 카드 필수 칸인 HTML 설명서(시험용 최소본)
printf '<h2>배경</h2><p>%s</p><svg><rect/><rect/><rect/></svg><h2>선택지별 결과</h2><ul><li>가</li><li>나</li></ul><h2>추천 이유</h2><p>%s</p>' "$(printf '배경설명입니다%.0s' 1 2 3 4 5 6 7 8 9 10 11 12)" "$(printf '추천이유입니다%.0s' 1 2 3 4)" > "$DOC"
CARD=$(BOARD_DIR="$BD" LRM_HUB_DIR="$SB/none" "$SCR/board-ask" --runnable no "색 정할까?" --options "파랑 => 차분|빨강 => 강렬" --recommend 파랑 --background "시안 두 벌이라 하나로 맞춤" --terms 없음 --doc "$DOC")
DID=$(python3 -I -c 'import sys;sys.path.insert(0,sys.argv[1]);import board_slack;print(board_slack.decision_id(sys.argv[2]))' "$SCR" "$CARD")
(cd "$BD" && bd label add "$CARD" "slack:$DID" >/dev/null)
QCARD=$(BOARD_DIR="$BD" LRM_HUB_DIR="$SB/none" "$SCR/board-ask" --runnable no "글꼴 정할까?" --options "A => 둥근|B => 각진" --recommend A --background "제목 글꼴 두 후보" --terms 없음 --doc "$DOC")
QDID=$(python3 -I -c 'import sys;sys.path.insert(0,sys.argv[1]);import board_slack;print(board_slack.decision_id(sys.argv[2]))' "$SCR" "$QCARD")
(cd "$BD" && bd label add "$QCARD" "slack:$QDID" >/dev/null)
bact() { act "$1" "$2" "$ME" "$3" "$DID|$4" "$5" | sed "s/D-T1/$DID/g"; }
bq() { qsub "$1" "$2" "$3" | sed -e "s/D-T1/$QDID/g" -e 's/1794383274.541929/1794383274.777777/'; }
mkdir -p "$SB/s40/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s40/hub/main.env"
start s40 "{\"events\":[$(bact 0.4 b1 pick_2 2 '2. 빨강'),$(bq 0.6 b2 '빨강은 왜 강렬한가요?')],\"history\":[$MSG]}" BOARD_DIR="$BD" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s40/orca.calls"
waitfor s40 out "결정 $DID 버튼 답 → 작업판 카드 기록" 6 && waitfor s40 out "결정 $QDID 질문 → 작업판 카드 기록" 6
st=$(cd "$BD" && bd show "$CARD" --json | jq -r 'if type=="array" then .[0] else . end | .status')
cm=$(cd "$BD" && bd comments "$CARD" --json | jq -r '.[].text')
[ "$st" = closed ] && printf '%s' "$cm" | grep -q "사용자 답: 결정 $DID = 선택 2(빨강) (버튼)" && ok "버튼 답 → 작업판 카드에 원문 코멘트 + 닫음" || ko "작업판 답" "st=$st $cm $(tail -3 "$SB/s40/out")"
qst=$(cd "$BD" && bd show "$QCARD" --json | jq -r 'if type=="array" then .[0] else . end | .status')
(cd "$BD" && bd comments "$QCARD" --json | jq -r '.[].text') | grep -q '빨강은 왜 강렬한가요?' && [ "$qst" = open ] && ok "직접 입력 질문 → 카드 코멘트만, 카드는 열림" || ko "작업판 질문" "qst=$qst"
[ ! -s "$SB/s40/hub/hub-inbox/main.jsonl" ] && [ ! -s "$SB/s40/orca.calls" ] && ok "작업판 카드 답은 메인 받은 편지함·허브 전송 없음" || ko "메인 경유" "$(cat "$SB/s40/hub/hub-inbox/main.jsonl" 2>/dev/null | cut -c1-160)"
grep -q "\"state\": \"board\"" "$SB/s40/hub/answer-delivery.jsonl" && ok "전달 기록 state=board" || ko "전달 기록" "$(cat "$SB/s40/hub/answer-delivery.jsonl" 2>/dev/null)"
stop s40

# ---- 8b. 같은 event_id 재전송은 한 번만 처리 ----------------------------------------------------
evid() { # 시각 envelope event_id
  printf '{"at":%s,"type":"events_api","envelope_id":"%s","payload":{"event_id":"%s","event":{"type":"message","user":"%s","channel":"%s","channel_type":"channel"}}}' "$1" "$2" "$3" "$ME" "$CH_WORK"
}
start s50 "{\"events\":[$(evid 0.4 x1 Ev1),$(evid 1.0 x2 Ev1),$(evid 1.6 x3 Ev2)]}"
sleep 2.4
[ "$(count s50 out '채널글 → 수집 rc=0')" = 2 ] && [ "$(count s50 out '중복 이벤트 무시$')" = 1 ] && ok "같은 event_id 두 번 → 처리 1번·'중복 이벤트 무시' 1줄, 다른 id 는 처리" || ko "중복 제거" "$(grep -E '수집|중복' "$SB/s50/out" | tr '\n' '|')"
[ "$(count s50 calls ' ack 1 x2$')" = 1 ] && ok "중복 이벤트도 ack 함(재전송 반복 방지)" || ko "중복 ack" "$(grep ack "$SB/s50/calls" | tr '\n' ' ')"
[ -s "$SB/s50/hub/state/events.db" ] && ! grep -q Ev1 "$SB/s50/out" && ok "기록은 hub/state/events.db, 로그에 event_id 없음" || ko "기록 위치·로그" ""
stop s50

# ---- 8c. 이벤트 큐: 도착 순서 처리·ack 즉시·직렬 처리 ------------------------------------------------
evk() { # 시각 envelope event_id 종류(dm|thread|react) [lag 초]: 종류별 이벤트(수집 사유 문구로 처리 순서를 구분). lag 은 SDK 풀 스케줄링 지연 모사
  local ev lag=${5:-0}
  case "$4" in
    dm) ev="{\"type\":\"message\",\"user\":\"$ME\",\"channel\":\"$CH_WORK\",\"channel_type\":\"channel\"}" ;;
    thread) ev="{\"type\":\"message\",\"user\":\"$ME\",\"channel\":\"$CH_WORK\",\"channel_type\":\"channel\",\"thread_ts\":\"1.0\"}" ;;
    react) ev="{\"type\":\"reaction_added\",\"user\":\"$ME\"}" ;;
  esac
  printf '{"at":%s,"lag":%s,"type":"events_api","envelope_id":"%s","payload":{"event_id":"%s","event":%s}}' "$1" "$lag" "$2" "$3" "$ev"
}
tm() { awk -v w="$2" '$2 == w || ($2" "$3) == w { print $1 }' "$SB/$1/calls"; }  # 이름 기록어 → 시각 목록
# 처리(수집 예약)를 0.5초씩 붙잡음. 첫 이벤트(o1)는 리스너 호출이 0.4초 밀림(풀이 크면 o2·o3 가 먼저 들어감)
start s52 "{\"fire_block_s\":0.5,\"events\":[$(evk 0.3 o1 Eo1 dm 0.4),$(evk 0.35 o2 Eo2 react),$(evk 0.4 o3 Eo3 thread),$(evk 0.45 o4 Eo3 thread)]}"
sleep 3.2
order=$(awk '$2 == "fire_begin" { printf "%s,", $3 }' "$SB/s52/calls")
[ "$order" = "채널글,반응,채널글(스레드)," ] && ok "연달아 3건(앞 이벤트 호출이 밀려도) → 도착 순서대로 처리" || ko "큐 순서" "$order"
shape=$(awk '$2 ~ /^fire_(begin|end)$/ { printf "%s ", substr($2, 6, 1) }' "$SB/s52/calls")
[ "$shape" = "b e b e b e " ] && ok "처리는 한 번에 하나씩(앞 처리가 끝나야 다음 시작)" || ko "직렬 처리" "$shape"
last_ack=$(tm s52 ack | tail -1); first_end=$(tm s52 fire_end | head -1)
awk -v a="${last_ack:-9}" -v e="${first_end:-0}" 'BEGIN { exit !(e > 0 && a < e) }' && ok "처리를 막아 둔 동안에도 ack 먼저(마지막 ack 가 첫 처리 종료보다 앞)" || ko "ack 선행" "마지막 ack ${last_ack:-없음} 첫 종료 ${first_end:-없음}"
[ "$(count s52 calls ' fire_begin [^ ]+ event-queue$')" = 3 ] && ok "처리는 전부 큐의 소비 스레드(event-queue) 하나에서 실행" || ko "소비 스레드" "$(awk '$2 == "fire_begin" { printf "%s ", $4 }' "$SB/s52/calls")"
[ "$(count s52 out '중복 이벤트 무시$')" = 1 ] && [ "$(count s52 calls ' fire_begin ')" = 3 ] && ok "같은 event_id 2회 → 큐에는 1번만 들어가 처리 1번" || ko "큐 중복" "$(grep -E '수집|중복' "$SB/s52/out" | tr '\n' '|')"
[ "$(count s52 calls ' ack 1 o[1-4]$')" = 4 ] && grep -q ' conc 1 1$' "$SB/s52/calls" && ok "모든 요청 ack·SDK 클라이언트는 concurrency=1 로 생성" || ko "ack·동시성" "$(grep -E 'ack|conc' "$SB/s52/calls" | tr '\n' ' ')"
stop s52
# 버튼 클릭은 큐를 거치지 않고 바로 처리(모달 trigger_id 3초 제한), 클릭 처리가 느려도(웹 API 1초) 뒤 이벤트 ack 는 밀리지 않음
mkdir -p "$SB/s53/hub"; printf 'MAIN_TERMINAL=term-main\n' > "$SB/s53/hub/main.env"
start s53 "{\"fire_block_s\":1.5,\"web_block_s\":1.0,\"events\":[$(evk 0.3 d1 Ed1 dm),$(act 0.7 d2 $ME pick_2 'D-T1|2' '2. B 안'),$(evk 0.9 d3 Ed3 react)],\"history\":[$MSG]}" LRM_ORCA="$SB/fake_orca.sh" LRM_PUSH_MAIN=/fake/main FAKE_ORCA_LOG="$SB/s53/orca.calls"
waitfor s53 calls 'fire_end' 5 && sleep 0.3
fend=$(tm s53 fire_end | head -1)
upd=$(awk '$2 == "web" && $3 == "chat_update" { print $1; exit }' "$SB/s53/calls")
ack3=$(awk '$2 == "ack" && $4 == "d3" { print $1; exit }' "$SB/s53/calls")
awk -v u="${upd:-9}" -v e="${fend:-0}" 'BEGIN { exit !(e > 0 && u < e) }' && ok "처리가 막혀 있어도 버튼 클릭은 큐를 기다리지 않고 바로 처리" || ko "버튼 즉시 처리" "카드 갱신 ${upd:-없음} 처리 종료 ${fend:-없음}"
awk -v u="${upd:-0}" -v a="${ack3:-99}" 'BEGIN { exit !(u > 0 && a - u < 0.5) }' && ok "클릭 처리(웹 API 1초)가 느려도 뒤 이벤트 ack 는 즉시" || ko "클릭이 ack 를 막음" "클릭 시작 ${upd:-없음} 뒤 이벤트 ack ${ack3:-없음}"
stop s53
# 처리 중 예외가 나도 다음 이벤트는 계속 처리(소비 스레드가 살아 있음)
BAD='{"at":0.3,"type":"events_api","envelope_id":"z1","payload":{"event_id":"Ez1","event":"깨진 본문"}}'
start s54 "{\"events\":[$BAD,$(evk 0.9 z2 Ez2 dm)]}"
waitfor s54 out '채널글 → 수집 rc=0' 4 && [ "$(count s54 out '이벤트 처리 실패 AttributeError$')" = 1 ] && ok "처리 중 예외 → 종류만 한 줄 로그 뒤 다음 이벤트 계속 처리" || ko "예외 뒤 계속" "$(grep -E '수집|실패' "$SB/s54/out" | tr '\n' '|')"
stop s54
# EventQueue 단독: 처리가 느려도 put 은 즉시 반환·도착 순서 유지·예외 뒤에도 계속·close 로 스레드 정리
python3 -I - "$HERE/../../hubs/scripts" <<'PY' && ok "EventQueue: 느린 처리에도 put 즉시·순서 유지·예외 뒤 계속·close 정리" || ko "EventQueue 단독" ""
import sys, threading, time
sys.path.insert(0, sys.argv[1])
import event_queue
done, errs = [], []
def handle(x):
    time.sleep(0.3)
    if x == 2:
        raise ValueError("boom")
    done.append(x)
q = event_queue.EventQueue(handle, errs.append)
t0 = time.monotonic()
for i in (1, 2, 3):
    assert q.put(i)
assert time.monotonic() - t0 < 0.1, "put 이 처리를 기다림"
q.close()
assert done == [1, 3], done
assert len(errs) == 1 and isinstance(errs[0], ValueError), errs
assert not q.put(4), "닫힌 큐가 받음"
assert not any(t.name == "event-queue" and t.is_alive() for t in threading.enumerate()), "스레드 남음"
PY

# ---- 9. 토큰·ID 는 어떤 출력에도 없음 ----------------------------------------------------------
leaks=$(cat "$SB"/*/out | grep -Ec "$APPTOK|$BOTTOK|$ME|$LEAK|Uother9|Bbot1" || true)
[ "$leaks" = 0 ] && ok "모든 시나리오 로그·표준출력에 토큰·사용자 ID·예외 본문 0건" || ko "유출" "${leaks}줄"

printf '\n결과: PASS %s, FAIL %s\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
