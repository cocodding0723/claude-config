#!/usr/bin/env bash
# 메인 터미널 자동 재탐색 검증(set_main_terminal.sh --auto·main_terminal.py). orca 는 가짜 명령(PATH 앞)이며 실제 Orca·Slack·터미널은 쓰지 않음.
# 임시 폴더(mktemp -d) 안에서만 읽고 쓰며 종료 시 정리함. 가짜 orca 는 tests/intake/fake_orca.sh 를 공유함(list·핸들별 show 응답 추가분).
# MT_SCRIPTS=<폴더> 를 주면 그 폴더의 스크립트로 시험함(변이 검증용).
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
SCRIPTS=${MT_SCRIPTS:-$HERE/../../hubs/scripts}
SETMAIN="$SCRIPTS/set_main_terminal.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-maintermal.XXXXXX")
trap 'rm -rf "${SB:?}"' EXIT
FB="$SB/bin"; mkdir -p "$FB"
cp "$HERE/../intake/fake_orca.sh" "$FB/orca"; chmod 755 "$FB/orca"
cat > "$FB/notify" <<'SH'
#!/bin/bash
printf '%s' "$*" | tr '\n' ' ' >> "$FAKE_ORCA_DIR/notify.log"; echo >> "$FAKE_ORCA_DIR/notify.log"
SH
chmod 755 "$FB/notify"
export LRM_PUSH_NOTIFY="$FB/notify" PATH="$FB:$PATH"
MAIN="$SB/main-checkout"
export FAKE_MAIN="$MAIN" LRM_PUSH_MAIN="$MAIN" LRM_PUSH_REPOLL=off LRM_PUSH_QUIET=0 LRM_PUSH_LIFE=3 LRM_PUSH_HOLD_RETRY=0.5
OLD=term_0000feed-0000-4000-8000-000000000001 NEW=term_0000beef-0000-4000-8000-000000000002 NEW2=term_0000cafe-0000-4000-8000-000000000003  # 가짜 핸들

newhub() { # 이름: 허브·가짜 orca 폴더. main.env 는 옛 핸들(show 가 gone 응답) + 다른 줄 2개
  H="$SB/$1/hub" FO="$SB/$1/fo"; mkdir -p "$H" "$FO"
  export LRM_HUB_DIR="$H" FAKE_ORCA_DIR="$FO" LRM_MAIN_ENV="$H/main.env"
  printf '# 주석 줄\nOTHER_KEY=keep me\nMAIN_TERMINAL=%s\nTAIL=end\n' "$OLD" > "$H/main.env"; chmod 600 "$H/main.env"
  echo gone > "$FO/show.mode.$OLD"
  : > "$H/slack-inbox.jsonl"
  jq -nc '{type:"note",ts:"1000.000001",text:"안녕",channel:"Dfake",received_at:0}' | sed 's/"received_at":0/"received_at":'"$(python3 -I -c 'import time;print(time.time())')"'/' >> "$H/slack-inbox.jsonl"
}
row() { # 핸들 제목 worktree [agent]
  jq -nc --arg h "$1" --arg t "$2" --arg p "$3" --arg a "${4:-claude}" '{handle:$h,title:$t,worktreePath:$p,connected:true,writable:true,orphaned:false,agentIdentity:$a,preview:""}'
}
setlist() { jq -sc '.' > "$FO/list.json"; }  # 행 JSON 을 stdin 으로
nsend() { [ -f "$FO/sends.log" ] && wc -l < "$FO/sends.log" | tr -d ' ' || echo 0; }
nlist() { local n; n=$(grep -c '^list' "$FO/calls.log" 2>/dev/null); echo "${n:-0}"; }
envval() { grep '^MAIN_TERMINAL=' "$H/main.env" | cut -d= -f2; }
noise() { row term_0000aaaa-0000-4000-8000-00000000000a "다른 작업" "$MAIN" codex; row term_0000aaaa-0000-4000-8000-00000000000b "MAIN-HANDOFF 다른 체크아웃" "$SB/elsewhere"; row term_0000aaaa-0000-4000-8000-00000000000c "MAIN-HANDOFF codex" "$MAIN" codex; }

# ---- set_main_terminal.sh --auto -------------------------------------------------------------------
newhub F; { noise; row "$NEW" "MAIN-HANDOFF 메인" "$MAIN"; } | setlist
out=$(bash "$SETMAIN" --auto --dry-run 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$OLD" ] && printf '%s' "$out" | grep -q 'term_000' && ! printf '%s' "$out" | grep -qF "$NEW" && ok "--auto --dry-run: 1개 발견·종료 0·main.env 불변·핸들 앞 8자만 출력" || ko "dry-run" "rc=$rc $out"
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW" ] && grep -q '^TAIL=end$' "$H/main.env" && ! printf '%s' "$out" | grep -qF "$NEW" && ok "--auto: 1개 → 기록·종료 0" || ko "--auto" "rc=$rc $out"
newhub G; noise | setlist; cp "$H/main.env" "$SB/G.before"
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 3 ] && printf '%s' "$out" | grep -q '후보 0개' && cmp -s "$H/main.env" "$SB/G.before" && ok "--auto: 0개 → 종료 3·후보 0개 안내·불변" || ko "--auto 0" "rc=$rc $out"
newhub G2; { row "$NEW" "MAIN-HANDOFF 하나" "$MAIN"; row "$NEW2" "MAIN-HANDOFF 둘" "$MAIN"; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 3 ] && printf '%s' "$out" | grep -q '후보 2개' && [ "$(envval)" = "$OLD" ] && ok "--auto: 2개 → 종료 3·후보 2개 안내·불변" || ko "--auto 2" "rc=$rc $out"
out=$(bash "$SETMAIN" --auto --bogus 2>&1); rc=$?
[ "$rc" = 2 ] && ok "--auto 잘못된 옵션 → 종료 2" || ko "--auto 옵션 오류" "rc=$rc $out"
bash "$SETMAIN" --help | grep -q -- '--auto' && ok "--help 에 --auto 안내" || ko "--help" ""
echo fail > "$FO/list.mode"; out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 2 ] && ok "--auto: terminal list 실패 → 종료 2" || ko "--auto list 실패" "rc=$rc $out"

# ---- 후보 제목 규약: MAIN-HANDOFF 로 시작해야 함(제목 중간에 낀 같은 체크아웃 워커는 후보 아님) ----------------------------------
newhub T1; { row "$NEW" "MAIN-HANDOFF.md 메인 코디네이터" "$MAIN"; row "$NEW2" "워커: MAIN-HANDOFF 재탐색 구현" "$MAIN"; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW" ] && ok "제목 앞부분 일치: 'MAIN-HANDOFF…' 만 후보, 제목 중간에 표식이 낀 워커는 제외 → 후보 1개" || ko "제목 규약" "rc=$rc $out"
# ---- 제목 접두 후보 0개: 메인 체크아웃 경로 기준 후보 허용(팀 모드 리더 pane 제목이 달라진 사고) -----------------------------------
newhub T3; { noise; row "$NEW" "팀 리더 pane" "$MAIN"; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW" ] && ok "접두 후보 0개 + 메인 체크아웃 claude 1개 → 경로 기준 후보로 갱신(codex·다른 체크아웃은 제외)" || ko "경로 기준 후보" "rc=$rc $out"
newhub T4; { row "$NEW" "팀 리더 A" "$MAIN" | jq -c '.lastOutputAt=1000'; row "$NEW2" "팀 리더 B" "$MAIN" | jq -c '.lastOutputAt=9000'; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW2" ] && ok "경로 기준 후보가 여럿이면 lastOutputAt 가장 최근 1개" || ko "최근 선택" "rc=$rc $out"
newhub T5; { row "$NEW" "팀 리더 A" "$MAIN" | jq -c '.lastOutputAt=1000'; row "$NEW2" "MAIN-HANDOFF 메인" "$MAIN" | jq -c '.lastOutputAt=1'; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW2" ] && ok "접두 후보가 있으면 그쪽 우선(경로 기준 후보는 쓰지 않음)" || ko "접두 우선" "rc=$rc $out"
bash "$SETMAIN" --help | grep -q '로 시작' && ok "--help 에 제목 규약(MAIN-HANDOFF 로 시작) 명시" || ko "--help 제목 규약" ""

# ---- list 행 스키마: 핸들 없는 행이 있으면 목록을 믿지 않음 ------------------------------------------------------------
newhub T2; { jq -nc '{title:"MAIN-HANDOFF 이상한 행"}'; row "$NEW" "MAIN-HANDOFF 메인" "$MAIN"; } | setlist
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?
[ "$rc" = 2 ] && [ "$(envval)" = "$OLD" ] && ok "list 에 핸들 없는 행 → 재탐색 실패(종료 2)·main.env 불변" || ko "행 스키마 --auto" "rc=$rc $out"

# ---- 잠금: set_main_terminal.sh·재탐색이 공유 ---------------------------------------------------------------
newhub L1; { row "$NEW" "MAIN-HANDOFF 메인" "$MAIN"; } | setlist
python3 -I - "$H" <<'PY' &
import fcntl, os, sys, time
fd = os.open(os.path.join(sys.argv[1], ".main-env.lock"), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
open(os.path.join(sys.argv[1], "held"), "w").close()
time.sleep(2)
PY
LP=$!
for _ in $(seq 1 50); do [ -e "$H/held" ] && break; sleep 0.1; done
t0=$(python3 -I -c 'import time;print(time.time())'); bash "$SETMAIN" "$NEW2" >/dev/null 2>&1; rc=$?; t1=$(python3 -I -c 'import time;print(time.time())'); wait "$LP"
waited=$(awk -v a="$t0" -v b="$t1" 'BEGIN{printf "%.1f", b-a}')
[ "$rc" = 0 ] && awk -v w="$waited" 'BEGIN{exit !(w>=1.0)}' && [ "$(envval)" = "$NEW2" ] && ok "set_main_terminal.sh 는 다른 쪽이 잠금을 쥐고 있으면 기다렸다 기록(잠금 공유)" || ko "수동 기록 잠금 대기" "rc=$rc 대기=${waited}s"
newhub L2; { row "$NEW" "MAIN-HANDOFF 메인" "$MAIN"; } | setlist
python3 -I - "$H" <<'PY' &
import fcntl, os, sys, time
fd = os.open(os.path.join(sys.argv[1], ".main-env.lock"), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
open(os.path.join(sys.argv[1], "held"), "w").close()
time.sleep(2)
# 잠금을 쥔 쪽이 먼저 main.env 를 고침(오래된 탐색이 이 값을 되돌리면 안 됨)
open(os.path.join(sys.argv[1], "main.env"), "w").write("MAIN_TERMINAL=term_0000cafe-0000-4000-8000-000000000003\nOTHER_KEY=new edit\n")
PY
LP=$!
for _ in $(seq 1 50); do [ -e "$H/held" ] && break; sleep 0.1; done
rm -f "$FO/show.mode.term_0000cafe-0000-4000-8000-000000000003"
out=$(bash "$SETMAIN" --auto 2>&1); rc=$?; wait "$LP"
[ "$rc" = 0 ] && [ "$(envval)" = "$NEW2" ] && grep -q '^OTHER_KEY=new edit$' "$H/main.env" && ok "재탐색은 잠금 안에서 현재 핸들을 다시 확인: 그 사이 정상으로 고쳐졌으면 되돌리지 않음·다른 줄 편집 보존" || ko "재탐색 재검증" "rc=$rc $out env=$(cat "$H/main.env")"
# write_handle: 다른 줄·줄 끝 보존·600. 잠금 밖 편집은 보장하지 않음(계약 아님)
newhub L3
python3 -I - "$SCRIPTS" "$H/main.env" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import main_terminal as mt
path = sys.argv[2]
mt.write_handle(path, "term_0000beef-0000-4000-8000-000000000002")
text = open(path).read()
ok = "OTHER_KEY=keep me" in text and text.count("MAIN_TERMINAL=") == 1 and "term_0000beef" in text and (os.stat(path).st_mode & 0o777) == 0o600
sys.exit(0 if ok else 1)
PY
[ "$?" = 0 ] && ok "write_handle: MAIN_TERMINAL 줄만 교체·다른 줄 보존·권한 600" || ko "write_handle" "내용 또는 권한 불일치"

# ---- find_orca: launchd 의 짧은 PATH 에서도 orca 를 찾음 ----
FO_OUT=$(python3 -I - "$SCRIPTS" "$SB" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import main_terminal as mt
sb = sys.argv[2]
cand = os.path.join(sb, "cand", "orca")
os.makedirs(os.path.dirname(cand), exist_ok=True)
open(cand, "w").close()
empty = os.path.join(sb, "emptybin"); os.makedirs(empty, exist_ok=True)
onpath = os.path.join(sb, "pathbin"); os.makedirs(onpath, exist_ok=True)
open(os.path.join(onpath, "orca"), "w").close(); os.chmod(os.path.join(onpath, "orca"), 0o755)
print(mt.find_orca({}, empty, (cand,)) == cand,                                  # PATH 에 없음 → 후보 경로
      mt.find_orca({"LRM_ORCA": "/x/orca"}, empty, (cand,)) == "/x/orca",        # LRM_ORCA 우선
      mt.find_orca({}, onpath, (cand,)) == os.path.join(onpath, "orca"),         # PATH 가 후보보다 앞
      mt.find_orca({}, empty, (os.path.join(sb, "none"),)) == "orca")            # 전부 없음 → 맨 orca
PY
)
[ "$FO_OUT" = "True True True True" ] && ok "find_orca: PATH 밖 후보 탐색·LRM_ORCA 우선·PATH 우선·최후 'orca'" || ko "find_orca" "$FO_OUT"
RW_ORCA=$(LRM_ORCA=/y/orca LRM_HUB_DIR="$SB" python3 -I -c "import sys;sys.path.insert(0,'$SCRIPTS');import restart_watch as r;print(r.ORCA)")
[ "$RW_ORCA" = "/y/orca" ] && ok "restart_watch.ORCA 가 find_orca 결과(LRM_ORCA)를 씀" || ko "restart_watch ORCA" "$RW_ORCA"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
