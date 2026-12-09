#!/usr/bin/env bash
export LRM_SLACK=on  # Slack 발송 차단 스위치(hubs/scripts/lib/slack_off.sh) 우회: 발송 경로 자체를 시험
# restart_watch.py·card_actions.py 연동 검증. orca·ps·slack_notify.sh·resume_all.sh 는 모두 가짜이며
# 실제 Orca·Slack·허브 기동은 쓰지 않음. 임시 폴더(mktemp -d) 안에서만 읽고 쓰며 종료 시 정리함.
# RW_SCRIPTS=<폴더> 를 주면 그 폴더의 스크립트로 시험함(변이 검증용).
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
SCRIPTS=${RW_SCRIPTS:-$HERE/../../hubs/scripts}
RW="$SCRIPTS/restart_watch.py" CA="$SCRIPTS/card_actions.py"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
chk() { if eval "$2"; then ok "$1"; else ko "$1" "${3:-조건 불일치}"; fi; }

SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-restartwatch.XXXXXX")
trap 'for f in "$SB"/*/pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; done; wait 2>/dev/null; rm -rf "${SB:?}"' EXIT
BIN="$SB/bin"; mkdir -p "$BIN"
# 가짜 orca: status --json 은 $FAKE_STATUS 파일 내용, FAKE_ORCA_FAIL=1 이면 실패. 그 밖의 호출은 로그에 남김
cat > "$BIN/orca" <<'SH'
#!/bin/sh
[ "${FAKE_ORCA_FAIL:-}" = 1 ] && { echo "boom" >&2; exit 1; }
case "$1" in status) cat "$FAKE_STATUS" ;; *) printf '%s\n' "$*" >> "$FAKE_ORCA_LOG" ;; esac
SH
# 가짜 ps: 시작 시각은 $FAKE_LSTART
printf '#!/bin/sh\necho "$FAKE_LSTART"\n' > "$BIN/ps"
cat > "$BIN/notify" <<'SH'
#!/bin/bash
[ "${FAKE_NOTIFY_FAIL:-}" = 1 ] && exit 1
# 게이트: 열리는 파일이 생길 때까지(최대 10초) 전송을 붙잡아 잠금 보유 상태를 시험이 원하는 만큼 유지
if [ -n "${FAKE_NOTIFY_GATE:-}" ]; then for _ in $(seq 200); do [ -e "$FAKE_NOTIFY_GATE" ] && break; sleep 0.05; done; fi
{ printf '%s\n' "$@"; echo '---'; } >> "$FAKE_NOTIFY_LOG"
SH
cat > "$BIN/resume_all.sh" <<'SH'
#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_RESUME_LOG"
SH
chmod +x "$BIN"/*

export LRM_HUB_DIR="$SB/hub" LRM_HUB_STATUS_DIR="$SB/status" LRM_ORCA="$BIN/orca" LRM_NOTIFY="$BIN/notify" LRM_RESUME_ALL="$BIN/resume_all.sh"
export HUBS_TSV="$SB/hubs.tsv" FAKE_STATUS="$SB/status.json" FAKE_NOTIFY_LOG="$SB/notify.log" FAKE_RESUME_LOG="$SB/resume.log" FAKE_ORCA_LOG="$SB/orca.log"
export PATH="$BIN:$PATH"
mkdir -p "$LRM_HUB_DIR" "$LRM_HUB_STATUS_DIR"; : > "$FAKE_NOTIFY_LOG"; : > "$FAKE_RESUME_LOG"
printf '# slug\tname\trole\tws\trepo\nalpha\t알파 허브\t-\t-\t-\nbeta\t베타 허브\t-\t-\t-\ngamma\t감마 허브\t-\t-\t-\ndelta\t델타 허브\t-\t-\t-\n' > "$HUBS_TSV"

NOW=$(python3 -c "from datetime import datetime,timezone;print(datetime.now(timezone.utc).isoformat(timespec='seconds'))")
OLD=$(python3 -c "from datetime import datetime,timedelta,timezone;print((datetime.now(timezone.utc)-timedelta(hours=30)).isoformat(timespec='seconds'))")
mkst() { printf '{"slug":"%s","updatedAt":"%s","runId":"","tasks":%s,"branches":[],"workers":[],"next":"","blockers":[]}\n' "$1" "$2" "$3" > "$LRM_HUB_STATUS_DIR/$1.json"; }
mkst alpha "$NOW" '["기능 A 구현 LRM-266","기능 B"]'
mkst beta "$NOW" '["<!channel> 베타 작업"]'
mkst gamma "$NOW" '[]'           # 진행 작업 없음 → 제외
mkst delta "$OLD" '["낡은 작업"]'  # 30시간 전 → 제외
status() { printf '{"ok":true,"result":{"app":{"running":true,"pid":%s},"runtime":{"state":"ready","runtimeId":"%s"}}}' "$1" "$2" > "$FAKE_STATUS"; }
rw() { python3 -I "$RW" check "$@"; }
cards() { grep -c '^---$' "$FAKE_NOTIFY_LOG" || true; }
stfield() { python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],''))" "$LRM_HUB_DIR/restart-watch.json" "$1" 2>/dev/null; }
export FAKE_LSTART="Thu Nov 12 13:16:37 2026"

# ---- 1. 첫 실행: 기록만 ------------------------------------------------------------------------
status 100 rt-A
out=$(rw --json); chk "첫 실행: 카드 없음·상태 first_run" '[ "$(cards)" = 0 ] && echo "$out" | grep -q "\"first_run\""'
chk "첫 실행: 신원 저장" '[ -f "$LRM_HUB_DIR/restart-watch.json" ] && grep -q rt-A "$LRM_HUB_DIR/restart-watch.json"'
out=$(rw --json); chk "변화 없음: 카드 없음·상태 same" '[ "$(cards)" = 0 ] && echo "$out" | grep -q "\"same\""'

# ---- 2. 조회 실패: 판정 불가, 재시작 아님 -----------------------------------------------------
FAKE_ORCA_FAIL=1 rw --json > "$SB/o"; rc=$?
chk "조회 실패: unavailable·카드 없음·종료 0" '[ $rc = 0 ] && grep -q unavailable "$SB/o" && [ "$(cards)" = 0 ]'
chk "조회 실패: 저장 신원 유지·판정 불가 기록" 'grep -q rt-A "$LRM_HUB_DIR/restart-watch.json" && [ "$(stfield lastProbe)" = unavailable ]'
printf '{"ok":true,"result":{"app":{"running":false},"runtime":{}}}' > "$FAKE_STATUS"; rw --json > "$SB/o"
chk "앱 미실행 응답도 판정 불가" 'grep -q unavailable "$SB/o" && [ "$(cards)" = 0 ]'
printf 'not json' > "$FAKE_STATUS"; rw --json > "$SB/o"
chk "응답 형식 이상도 판정 불가" 'grep -q unavailable "$SB/o" && [ "$(cards)" = 0 ]'
status 100 rt-A; rw --json > "$SB/o"
chk "실패 뒤 같은 신원이면 재시작 아님" 'grep -q "\"same\"" "$SB/o" && [ "$(cards)" = 0 ]'

# ---- 3. dry-run: 문구만 -----------------------------------------------------------------------
status 200 rt-B
before=$(cat "$LRM_HUB_DIR/restart-watch.json")
rw --dry-run > "$SB/o"
chk "dry-run: 카드 문구 출력, 전송·저장 없음" 'grep -q "Orca 재시작 감지" "$SB/o" && [ "$(cards)" = 0 ] && [ "$before" = "$(cat "$LRM_HUB_DIR/restart-watch.json")" ]'

# ---- 4. 재시작 1회: 카드 1개 -----------------------------------------------------------------
rw --json > "$SB/o"
chk "재시작: 카드 1개" '[ "$(cards)" = 1 ] && grep -q "\"carded\"" "$SB/o"'
chk "카드: 결정 카드·선택지 이어받기/보류·D-RS 번호" 'grep -qx -- "--kind" "$FAKE_NOTIFY_LOG" && grep -qx "decide" "$FAKE_NOTIFY_LOG" && grep -qx "1=이어받기 => 아래 허브만 코디네이터를 다시 띄움,2=보류 => 아무것도 안 하고 카드를 닫음" "$FAKE_NOTIFY_LOG" && grep -q "^• 배경:" "$FAKE_NOTIFY_LOG" && grep -q "^• 용어:" "$FAKE_NOTIFY_LOG" && grep -Eqx "D-RS[0-9a-f]{10}" "$FAKE_NOTIFY_LOG"'
chk "카드: 제목 첫 줄 'Orca 재시작 감지'" 'grep -qx "Orca 재시작 감지" <(sed -n "1,/^---\$/p" "$FAKE_NOTIFY_LOG" | tr "\n" "\n" | awk "BEGIN{RS=\"\"} {print}" ) || grep -q "^Orca 재시작 감지" "$FAKE_NOTIFY_LOG"'
chk "카드: 진행 작업 있는 허브(alpha·beta)만, 작업 없음(gamma)·낡음(delta) 제외" 'grep -q "alpha · 알파 허브 — 기능 A 구현 LRM-266 외 1건" "$FAKE_NOTIFY_LOG" && grep -q "beta · 베타 허브" "$FAKE_NOTIFY_LOG" && ! grep -q "gamma" "$FAKE_NOTIFY_LOG" && ! grep -q "delta" "$FAKE_NOTIFY_LOG"'
chk "카드: Slack 멘션·링크 문자 제거" '! grep -q "<!channel>" "$FAKE_NOTIFY_LOG" && grep -q "!channel 베타 작업" "$FAKE_NOTIFY_LOG"'
chk "카드: 허브 줄은 '참고:' 아래(티켓 번호 검사 제외 구간)" 'awk "/^참고:/{f=1} f&&/LRM-266/{ok=1} END{exit !ok}" "$FAKE_NOTIFY_LOG"'
DID=$(grep -Eo "D-RS[0-9a-f]{10}" "$FAKE_NOTIFY_LOG" | head -1)
chk "후속 동작 등록: resume·대상 alpha,beta" 'python3 -I "$CA" list | grep -q "^$DID	resume	.*alpha.*beta"'

# ---- 5. 같은 재시작: 중복 없음 ---------------------------------------------------------------
rw --json > "$SB/o"; rw --json > "$SB/o2"
chk "같은 재시작 재확인: 카드 추가 없음(총 1개)" '[ "$(cards)" = 1 ] && grep -q "\"same\"" "$SB/o2"'
# 신원 저장이 어긋나 같은 재시작이 다시 변화로 보이는 경우에도 중복 카드 없음
python3 - "$LRM_HUB_DIR/restart-watch.json" <<'PY'
import json,sys
p=sys.argv[1]; d=json.load(open(p)); d["identity"]={"runtimeId":"rt-A","pid":100,"startedAt":d["identity"]["startedAt"]}; json.dump(d,open(p,"w"))
PY
rw --json > "$SB/o"
chk "같은 재시작 키 재감지: dup·카드 추가 없음" 'grep -q "\"dup\"" "$SB/o" && [ "$(cards)" = 1 ]'

# ---- 6. 다음 재시작(pid 만 바뀜): 새 카드 -------------------------------------------------------
status 300 rt-B; rw --json > "$SB/o"
chk "pid 만 바뀐 재시작: 새 카드(총 2개)" '[ "$(cards)" = 2 ]'

# ---- 7. 전송 실패: 저장값 유지·다음 주기 재시도 ---------------------------------------------------
status 400 rt-C
FAKE_NOTIFY_FAIL=1 rw --json > "$SB/o" 2>"$SB/e"; rc=$?
chk "전송 실패: 종료 1·원인 안내·등록 철회" '[ $rc = 1 ] && grep -q "카드 전송 실패" "$SB/e" && ! python3 -I "$CA" list | grep -q "rt-C"'
rw --json > "$SB/o"
chk "전송 실패 뒤 재시도: 카드 1개 추가(총 3개)" '[ "$(cards)" = 3 ] && grep -q "\"carded\"" "$SB/o"'

# ---- 8. 대상 허브 없음: 카드 없음 -----------------------------------------------------------------
rm -f "$LRM_HUB_STATUS_DIR"/*.json
status 500 rt-D; rw --json > "$SB/o"
chk "대상 허브 없음: 카드 없음(총 3개 그대로)" '[ "$(cards)" = 3 ] && grep -q no_targets "$SB/o"'
rw --json > "$SB/o"; chk "대상 없음 재시작도 다시 처리하지 않음" '[ "$(cards)" = 3 ]'

# ---- 9. 버튼 답 처리 -----------------------------------------------------------------------------
: > "$FAKE_RESUME_LOG"
python3 -I "$CA" handle --did "$DID" --pick 2 > "$SB/o"
chk "보류(2번): resume 호출 없음" '[ ! -s "$FAKE_RESUME_LOG" ] && grep -q "동작 없음" "$SB/o"'
python3 -I "$CA" handle --did "$DID" --pick 1 > "$SB/o"
chk "보류로 지워진 카드를 다시 눌러도 동작 없음" '[ ! -s "$FAKE_RESUME_LOG" ] && grep -q "등록 없음" "$SB/o"'
python3 - <<PY
import sys; sys.path.insert(0, "$SCRIPTS")
import card_actions as c
c.register("D-RSTEST000001", "resume", {"slugs": ["alpha", "beta"]})
PY
python3 -I "$CA" handle --did D-RSTEST000001 --pick 1 > "$SB/o"
chk "이어받기(1번): resume_all.sh --only alpha --only beta 만 호출" '[ "$(cat "$FAKE_RESUME_LOG")" = "--only alpha --only beta" ]' "$(cat "$FAKE_RESUME_LOG")"
python3 -I "$CA" handle --did D-RSTEST000001 --pick 1 > /dev/null
chk "같은 카드 두 번 눌러도 resume 은 한 번" '[ "$(wc -l < "$FAKE_RESUME_LOG" | tr -d " ")" = 1 ]'

# ---- 11. 프로세스 간 잠금 ---------------------------------------------------------------------------
# 11-1 읽기-수정-저장 경합: register(B)가 A 가 든 옛 읽기본을 쥔 채 멈춘 사이 take(A) 가 A 를 지움. 잠금이 없으면 register 가 A 를 되살려 두 번째 take 도 성공함
RACE=$(python3 - "$SCRIPTS" "$SB/race" <<'PY'
import os, sys, threading, time
os.environ["LRM_HUB_DIR"] = sys.argv[2]
sys.path.insert(0, sys.argv[1])
import card_actions as c
c.register("D-A", "resume", {"slugs": ["a"]})
orig, ev, first = c.load, threading.Event(), [True]
def slow_load():
    d = orig()
    if threading.current_thread().name == "reg" and first[0]:
        first[0] = False
        ev.set()
        time.sleep(0.6)
    return d
c.load = slow_load
res = {}
def tk():
    ev.wait()
    res["t1"] = c.take("D-A") is not None
ts = [threading.Thread(target=lambda: c.register("D-B", "resume", {}), name="reg"), threading.Thread(target=tk)]
[t.start() for t in ts]; [t.join() for t in ts]
print(res["t1"], c.take("D-A") is not None, c.take("D-B") is not None)
PY
)
chk "register·take 경합(순서 강제): take(A) 첫 번째 True·두 번째 False, B 는 보존" '[ "$RACE" = "True False True" ]' "$RACE"
# 11-2 감시기 동시 실행: 두 check 가 겹치면 한 쪽만 판정·전송, 다른 쪽은 기다리지 않고 건너뜀
mkst alpha "$NOW" '["동시 시험 작업"]'
status 700 rt-L
C0=$(cards)
GATE="$SB/gate"; rm -f "$GATE"
FAKE_NOTIFY_GATE="$GATE" rw --json > "$SB/p1" 2>&1 &
FAKE_NOTIFY_GATE="$GATE" rw --json > "$SB/p2" 2>&1 &
# 한쪽이 busy 로 즉시 끝날 때까지 기다린 뒤(= 다른 쪽이 잠금을 쥔 채 전송 게이트에서 대기 중) 게이트를 엶. 어느 쪽이 먼저 잡든 같은 판정
for _ in $(seq 200); do grep -qs busy "$SB/p1" "$SB/p2" && break; sleep 0.05; done
BUSY_EARLY=$(grep -ls busy "$SB/p1" "$SB/p2" | wc -l | tr -d ' ')
: > "$GATE"; wait
chk "동시 check 2개: 카드 1장만 전송" '[ "$(cards)" = "$((C0 + 1))" ]' "$(( $(cards) - C0 ))장"
chk "하나는 carded·하나는 busy(순서 무관), busy 는 전송이 끝나기 전에 이미 반환(대기 없음)" '[ "$(cat "$SB/p1" "$SB/p2" | grep -c "\"carded\"")" = 1 ] && [ "$(cat "$SB/p1" "$SB/p2" | grep -c busy)" = 1 ] && [ "$BUSY_EARLY" = 1 ]'
rw --json > "$SB/p3"; chk "잠금 해제 뒤 정상 실행(같은 재시작 → same, 카드 추가 없음)" 'grep -q "\"same\"" "$SB/p3" && [ "$(cards)" = "$((C0 + 1))" ]'

# ---- 12. 수신 콜백용 비차단 take: 잠금 보유 중에도 즉시 반환·답 유실 없음 -----------------------------------------
holdlock() { # 이름 초: card-actions 잠금을 그 시간 동안 쥔 프로세스를 띄우고 잡힐 때까지 기다림
  local rd="$SB/$1.ready"; rm -f "$rd"
  python3 - "$SCRIPTS" "$2" "$rd" "$3" <<'PY' &
import os, sys, time
os.environ["LRM_HUB_DIR"] = sys.argv[4]
sys.path.insert(0, sys.argv[1])
import card_actions as c
with c.flock(c.LOCK) as got:
    open(sys.argv[3], "w").close()
    time.sleep(float(sys.argv[2]))
PY
  for _ in $(seq 100); do [ -e "$rd" ] && break; sleep 0.05; done
}
mkdir -p "$SB/tt"
TT=$(python3 - "$SCRIPTS" "$SB/tt" <<'PY'
import os, subprocess, sys, time
os.environ["LRM_HUB_DIR"] = sys.argv[2]
sys.path.insert(0, sys.argv[1])
import card_actions as c
c.register("D-TT1", "resume", {"slugs": ["a"]})
holder = subprocess.Popen([sys.executable, "-c", "import os,sys,time;os.environ['LRM_HUB_DIR']=sys.argv[2];sys.path.insert(0,sys.argv[1]);import card_actions as c\nwith c.flock(c.LOCK):\n open(sys.argv[3],'w').close(); time.sleep(1.5)", sys.argv[1], sys.argv[2], sys.argv[2] + "/ready"])
while not os.path.exists(sys.argv[2] + "/ready"):
    time.sleep(0.02)
t0 = time.time(); r1 = c.try_take("D-TT1"); r2 = c.try_take("D-NOPE"); dt = time.time() - t0
holder.wait()
print(r1[0], r2[0], "fast" if dt < 0.6 else "slow", c.try_take("D-TT1")[0], c.try_take("D-TT1")[0], c.try_take("D-NOPE")[0])
PY
)
chk "잠금 보유 중 try_take: 즉시 반환(0.6초 미만)·등록/미등록 모두 busy(일반 카드로 오인 안 함)" '[ "${TT%% *}" = busy ] && [ "$(echo $TT | cut -d" " -f2)" = busy ] && [ "$(echo $TT | cut -d" " -f3)" = fast ]' "$TT"
chk "잠금 해제 뒤: 항목은 그대로 남아 있다가 한 번만 꺼내짐(유실·중복 없음), 미등록은 none" '[ "$(echo $TT | cut -d" " -f4-6)" = "ok none none" ]' "$TT"

# ---- 휴면 허브: #dormant 줄이 있는 허브는 이어받기 카드 대상에서 제외(판정은 resume_all.sh --list) ----
mkst alpha "$NOW" '["기능 A 구현 LRM-266","기능 B"]'; mkst beta "$NOW" '["<!channel> 베타 작업"]'
tg() { PYTHONPATH="$SCRIPTS" python3 -c "import restart_watch as w;print(','.join(h['slug'] for h in w.targets()))"; }
chk "휴면 표식 없음: alpha·beta 모두 대상" '[ "$(tg)" = "alpha,beta" ]' "$(tg)"
cp "$HUBS_TSV" "$SB/hubs.keep"; printf '#dormant\tbeta\t기능 팀으로 대체\n' >> "$HUBS_TSV"
chk "휴면 beta 는 대상에서 제외(진행 작업이 있어도)" '[ "$(tg)" = "alpha" ]' "$(tg)"
chk "휴면 표식이 카드 본문에도 반영(beta 줄 없음)" 'PYTHONPATH="$SCRIPTS" python3 -c "import restart_watch as w;t=w.card_text({\"startedAt\":\"\"},w.targets());assert \"beta\" not in t and \"alpha\" in t"'
printf '#dormant\tbetaa\t오타\n' >> "$HUBS_TSV"
chk "휴면 판정 실패(표식 오타)는 기존처럼 전부 대상" '[ "$(tg)" = "alpha,beta" ]' "$(tg)"
cp "$SB/hubs.keep" "$HUBS_TSV"

printf '\n결과: PASS %s, FAIL %s\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
