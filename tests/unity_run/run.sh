#!/usr/bin/env bash
# unity-run·unity_slot.sh 시험: 종료 코드 전달·반납·사용법 오류·부하 대기 초과·동시 2개. 임시 슬롯 폴더만 씀.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
UR="$HERE/../../hubs/scripts/unity-run"; US="$HERE/../../hubs/scripts/unity_slot.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-unity-run.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export LRM_UNITY_SLOT_DIR="$SB/slots" LRM_LOADAVG_CMD='echo 1' LRM_UNITY_SLOT_SH="$US" LRM_UNITY_METRICS="$SB/metrics.jsonl" LRM_RSS_POLL=1
# 실제로 떠 있는 Unity 를 슬롯 밖으로 세지 않게 빈 프로세스 표
: > "$SB/ps"; export LRM_PS_TABLE="$SB/ps"
# 실제 작업 공간 서브모듈 검사(수십 초)를 하지 않게
export LRM_UNITY_PROJECT_GLOBS="$SB/no-projects"
unset LRM_UNITY_SLOTS LRM_SPRINT_DATE; export LRM_SPRINT_FILE="$SB/no-sprint"
# 실제 Jira·순위 캐시를 읽지 않게 빈 캐시(시도 시각을 먼 미래로)
echo '{"ranks": {}, "tried": 1e12}' > "$SB/rank.json"; export LRM_WORK_RANK_CACHE="$SB/rank.json"
# 실제 Unity 개인 설정을 건드리지 않음. true 는 항상 "값 있음"
export LRM_DEFAULTS=true
export BOARD_DIR="$SB/board"; mkdir -p "$BOARD_DIR/bin"; ln -s "$HERE/../../board/bin/board-incident" "$BOARD_DIR/bin/board-incident"

bash "$UR" --name t:rc -- sh -c 'exit 7' 2>/dev/null; rc=$?
[ "$rc" = 7 ] && ok "명령 종료 코드 그대로 전달" || ko "종료 코드" "$rc"
[ -z "$(ls -d "$SB"/slots/slot-* 2>/dev/null)" ] && ok "끝나면 슬롯 반납" || ko "반납" "$(ls "$SB/slots")"

LRM_SYSINFO_JSON='{"avail_mb":30000,"swapouts":5,"load":2.0,"cores":18}' bash "$UR" --name t:m -- sleep 1.5 2>/dev/null
m=$(tail -1 "$SB/metrics.jsonl" 2>/dev/null)
python3 -c 'import json,sys; r=json.loads(sys.argv[1]); assert r["name"]=="t:m" and r["rc"]==0 and r["run_s"]>=1 and r["avail_mb_start"]==30000 and r["swapouts_delta"]==0 and "wait_s" in r and r["peak_rss_mb"]>=0' "$m" 2>/dev/null && ok "실행마다 대기·실행 시간·RSS·남은 메모리·스왑 증가 기록" || ko "실측 기록" "$m"

bash "$UR" --name t:x 2>/dev/null; [ $? = 2 ] && ok "명령 없으면 종료 2" || ko "명령 없음"
bash "$UR" --bogus -- true 2>/dev/null; [ $? = 2 ] && ok "모르는 인자는 종료 2" || ko "모르는 인자"
bash "$UR" --help | grep -q '사용: unity-run' && ok "--help 사용법 출력" || ko "--help"

LRM_LOADAVG_CMD='echo 99' LRM_LOAD_POLL=1 bash "$UR" --name t:load --load-timeout 1 -- true 2>"$SB/err"; rc=$?
grep -q '"kind": "unity_wait"' "$BOARD_DIR/incidents.jsonl" 2>/dev/null && ok "Unity 대기 초과는 사건 기록(원인 포함)" || ko "Unity 대기 사건 기록" "$(cat "$BOARD_DIR/incidents.jsonl" 2>/dev/null)"
[ "$rc" = 3 ] && grep -q '부하' "$SB/err" && ok "부하 대기 초과는 종료 3·원인 안내" || ko "부하 초과" "$rc $(cat "$SB/err")"

LRM_LOADAVG_CMD='echo 99' LRM_LOAD_POLL=1 bash "$UR" --name t:keep --load-timeout 1 --keep-waiting -- true 2>"$SB/err" & kp=$!
sleep 3; kill "$kp" 2>/dev/null; wait "$kp" 2>/dev/null
grep -q '계속 기다림' "$SB/err" && ok "--keep-waiting 은 대기 초과에도 경고 뒤 계속 대기" || ko "keep-waiting" "$(cat "$SB/err")"
cores=$(sysctl -n hw.ncpu); want=$(awk -v c="$cores" 'BEGIN{printf "%.1f", c*3}')
LRM_LOADAVG_CMD="echo $want" LRM_LOAD_POLL=1 bash "$UR" --name t:edge --load-timeout 1 -- true 2>/dev/null && ok "기본 기준 = 코어×3($want) 이하면 실행" || ko "기본 기준" "$want"
LRM_LOADAVG_CMD="echo $(awk -v w="$want" 'BEGIN{print w+0.5}')" LRM_LOAD_POLL=1 bash "$UR" --name t:edge2 --load-timeout 1 -- true 2>/dev/null; [ $? = 3 ] && ok "코어×3 초과면 대기" || ko "기준 초과"
# 동적: (남은 20GB - 예비 8GB) ÷ 기본 추정 6GB = 2 / 넉넉해도 상한 4 / 부하 > 코어×2 면 늘리지 않음(하한 1)
dyn() { LRM_SYSINFO_JSON="$1" bash "$US" status | sed -n 's/^허용: \([0-9?]*\)개.*/\1/p'; }
r=$(LRM_UNITY_METRICS="$SB/none.jsonl" dyn '{"avail_mb":20480,"swapouts":0,"load":2,"cores":18}'); [ "$r" = 2 ] && ok "동적 자리 = (남은 메모리-예비)÷추정치" || ko "동적 자리 계산" "$r"
r=$(LRM_UNITY_METRICS="$SB/none.jsonl" dyn '{"avail_mb":900000,"swapouts":0,"load":2,"cores":18}'); [ "$r" = 6 ] && ok "동적 자리 상한 6" || ko "상한" "$r"
r=$(dyn '{"avail_mb":900000,"swapouts":0,"load":40,"cores":18}'); [ "$r" = 1 ] && ok "부하 > 코어×2 면 새 자리 없음(하한 1)" || ko "부하 압박" "$r"
r=$(LRM_UNITY_SLOTS=3 dyn '{"avail_mb":1,"swapouts":0,"load":99,"cores":18}'); [ "$r" = 3 ] && ok "LRM_UNITY_SLOTS 고정값 우선" || ko "고정값" "$r"
# 12-09: 슬롯 밖 에디터(launchd 자식)는 status 에 보이고 사용 중 수에 더해짐
echo "7180 1 /Applications/Unity/Hub/Editor/6000/Unity.app/Contents/MacOS/Unity -projectPath /ws/cunner" > "$SB/ps-out"
o=$(LRM_PS_TABLE="$SB/ps-out" LRM_SYSINFO_JSON='{"avail_mb":20480,"swapouts":0,"load":2,"cores":18}' LRM_UNITY_METRICS="$SB/none.jsonl" bash "$US" status)
grep -q '슬롯 밖: pid 7180 · /ws/cunner' <<<"$o" && grep -q '실사용 1' <<<"$o" && ok "슬롯 밖 Unity 표시·사용 중 수에 포함" || ko "슬롯 밖" "$o"
export LRM_UNITY_SLOTS=2

# 동시 2개: 셋을 함께 띄우면 둘은 겹치고 셋째는 하나가 끝난 뒤 시작해야 함
run_one() { bash "$UR" --name "t:$1" -- sh -c "echo start $1 \$(date +%s) >> '$SB/log'; sleep 2; echo end $1 \$(date +%s) >> '$SB/log'" 2>/dev/null; }
run_one a & p1=$!; sleep 0.5; run_one b & p2=$!; sleep 0.5; run_one c & p3=$!; wait "$p1" "$p2" "$p3"
# 설치본처럼 링크로 불러도 형제 unity_res.py 를 찾아 동적 자리 계산(12-02 자리 1 고정 원인)
mkdir -p "$SB/inst" && ln -s "$US" "$SB/inst/unity_slot.sh"
r=$(unset LRM_UNITY_SLOTS; LRM_UNITY_SLOT_DIR="$SB/inst/slots" LRM_UNITY_METRICS="$SB/none.jsonl" LRM_SYSINFO_JSON='{"avail_mb":27443,"swapouts":45461356,"load":15.5,"cores":18}' bash "$SB/inst/unity_slot.sh" status 2>&1 | sed -n 's/^허용: \([0-9?]*\)개.*/\1/p')
[ "$r" = 3 ] && ok "링크로 불러도 동적 자리(12-02 실측 → 3)" || ko "링크 호출" "$r"
order=$(awk '{print $1}' "$SB/log" | tr '\n' ' ')
peak=$(awk '$1=="start"{n++; if(n>m)m=n} $1=="end"{n--} END{print m+0}' "$SB/log")
[ "$peak" = 2 ] && [ "$(grep -c '^end' "$SB/log")" = 3 ] && ok "고정 2개면 동시 실행 최대 2개" || ko "동시 실행" "$order"

# 등급: 1자리를 막아 둔 뒤 nightly→user 순으로 줄 세우면 user 가 먼저 받음
export LRM_UNITY_SLOTS=1 LRM_PROJECT_TIERS="$SB/none.tsv"; : > "$SB/log2"
bash "$UR" --name t:hold -- sleep 3 2>/dev/null & h=$!; sleep 0.5
bash "$UR" --name t:night --tier nightly -- sh -c "echo night >> '$SB/log2'" 2>/dev/null & n=$!; sleep 0.5
bash "$UR" --name t:user --tier user -- sh -c "echo user >> '$SB/log2'" 2>/dev/null & u=$!; sleep 0.5
bash "$US" status | grep -q 't:user \[user\]' && ok "status 에 대기 등급 표시" || ko "status 등급" "$(bash "$US" status)"
wait "$h" "$n" "$u"
[ "$(tr '\n' ' ' < "$SB/log2")" = "user night " ] && ok "높은 등급이 먼저 자리 받음" || ko "등급 순서" "$(cat "$SB/log2")"


# 강제 종료가 남긴 장면 백업: 슬롯을 받을 때 에디터가 안 떠 있는 프로젝트 것만 정리
FU="$SB/fake/Unity.app/Contents/MacOS"; mkdir -p "$FU" "$SB/ws/live/Temp/__Backupscenes" "$SB/ws/dead/Temp/__Backupscenes"
printf '#!/bin/bash\nsleep 30\n' > "$FU/Unity"; chmod +x "$FU/Unity"
( exec -a "$FU/Unity" perl -e 'sleep 30' -- -projectPath "$SB/ws/live" ) & up=$!; sleep 1
n=$(LRM_UNITY_BACKUP_GLOBS="$SB/ws/*/Temp/__Backupscenes" bash "$US" acquire t:bk 2>"$SB/bk.err" | tail -1); bash "$US" release "$n" >/dev/null
kill "$up" 2>/dev/null
[ ! -d "$SB/ws/dead/Temp/__Backupscenes" ] && grep -q "$SB/ws/dead" "$SB/bk.err" && ok "에디터 없는 프로젝트의 남은 장면 백업은 슬롯 받을 때 정리" || ko "백업 정리" "$(cat "$SB/bk.err")"
[ -d "$SB/ws/live/Temp/__Backupscenes" ] && ok "떠 있는 에디터의 장면 백업은 둠" || ko "실행 중 백업 보존"
# 12-16: 래퍼(unity-run) 명령줄만 남은 프로젝트는 에디터가 없는 것으로 봄. 종료 직후 release 때 지워야 다음 실행에 복구 창이 안 뜸
mkdir -p "$SB/ws/wrap/Temp/__Backupscenes"
( exec -a "/bin/bash unity-run -- $FU/Unity -projectPath $SB/ws/wrap" sleep 30 ) & wr=$!
n=$(LRM_UNITY_BACKUP_GLOBS="$SB/ws/*/Temp/__Backupscenes" bash "$US" acquire t:wr 2>/dev/null | tail -1); bash "$US" release "$n" >/dev/null
kill "$wr" 2>/dev/null
[ ! -d "$SB/ws/wrap/Temp/__Backupscenes" ] && ok "래퍼만 떠 있는 프로젝트의 장면 백업은 정리" || ko "래퍼 오인"
SP="$SB/my dir/Unity.app/Contents/MacOS/Unity"; mkdir -p "$SB/ws/sp/Temp/__Backupscenes"
( exec -a "$SP" perl -e 'sleep 30' -- -projectPath "$SB/ws/sp" ) & spp=$!; sleep 1
n=$(LRM_UNITY_BACKUP_GLOBS="$SB/ws/*/Temp/__Backupscenes" bash "$US" acquire t:sp 2>/dev/null | tail -1); bash "$US" release "$n" >/dev/null
kill "$spp" 2>/dev/null
[ -d "$SB/ws/sp/Temp/__Backupscenes" ] && ok "공백 든 설치 경로의 떠 있는 에디터 백업은 둠" || ko "공백 경로"

# 빈 서브모듈: 슬롯을 받을 때 에디터 없는 Unity 프로젝트의 서브모듈을 받음
G="$SB/git"; mkdir -p "$G"
git init -q -b main "$G/sub" && git -C "$G/sub" -c user.name=t -c user.email=t@e.invalid commit -q --allow-empty -m s
git init -q -b main "$G/proj" && mkdir -p "$G/proj/Assets" && touch "$G/proj/Assets/.keep"
git -C "$G/proj" -c protocol.file.allow=always submodule add -q "$G/sub" Assets/Sub 2>/dev/null
git -C "$G/proj" add -A && git -C "$G/proj" -c user.name=t -c user.email=t@e.invalid commit -q -m p
git -C "$G/proj" -c protocol.file.allow=always clone -q "$G/proj" "$G/ws/empty" 2>/dev/null
n=$(GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=protocol.file.allow GIT_CONFIG_VALUE_0=always LRM_UNITY_BACKUP_GLOBS=none LRM_UNITY_PROJECT_GLOBS="$G/ws/*" bash "$US" acquire t:sm 2>"$SB/sm.err" | tail -1); bash "$US" release "$n" >/dev/null
git -C "$G/ws/empty" submodule status | grep -q '^ ' && grep -q "빈 서브모듈 받음" "$SB/sm.err" && ok "에디터 없는 프로젝트의 빈 서브모듈은 슬롯 받을 때 받음" || ko "서브모듈 받기" "$(cat "$SB/sm.err"; git -C "$G/ws/empty" submodule status)"

# 12-07: Unity 없이 래퍼만 살아 있는 자리는 유예 뒤 세지 않음. 고정 1자리를 래퍼가 쥐어도 다음 작업이 바로 받음
sleep 60 & idle=$!
mkdir -p "$SB/slots/slot-1" && echo "$idle" > "$SB/slots/slot-1/pid" && echo t:idle > "$SB/slots/slot-1/name" && date '+%F %T' > "$SB/slots/slot-1/since"
n=$(LRM_UNITY_SLOTS=1 LRM_SLOT_GRACE_S=0 LRM_UNITY_BACKUP_GLOBS=none LRM_UNITY_PROJECT_GLOBS=none timeout 10 bash "$US" acquire t:after 2>/dev/null | tail -1)
[ -n "$n" ] && [ "$n" != 1 ] && ok "Unity 없는 자리는 세지 않아 대기 없이 받음(slot-$n)" || ko "유휴 자리 무시" "$n"
[ -n "$n" ] && bash "$US" release "$n" >/dev/null
n=$(LRM_UNITY_SLOTS=1 LRM_UNITY_BACKUP_GLOBS=none LRM_UNITY_PROJECT_GLOBS=none timeout 7 bash "$US" acquire t:grace 2>/dev/null | tail -1)
[ -z "$n" ] && ok "받은 지 유예 안인 자리는 사용 중으로 셈" || { ko "유예" "$n"; bash "$US" release "$n" >/dev/null; }
kill "$idle" 2>/dev/null; wait "$idle" 2>/dev/null
LRM_UNITY_SLOTS=1 bash "$US" status >/dev/null
[ ! -d "$SB/slots/slot-1" ] && ok "소유자가 죽은 자리 기록은 자동 정리" || ko "죽은 자리 정리"
rm -f "$SB"/slots/queue/* 2>/dev/null

# 캐시: 접두사는 프로젝트 기본값(default)이라야 unity-run 을 안 거친 실행과 같은 캐시를 씀. 개인 설정은 없을 때만 채움
unset LRM_UNITY_SLOTS
python3 -c 'import socket,sys,time; s=socket.socket(); s.bind(("127.0.0.1",0)); s.listen(64); open(sys.argv[1],"w").write(str(s.getsockname()[1])); time.sleep(60)' "$SB/port" & srv=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$SB/port" ] && break; sleep 0.3; done
EP="127.0.0.1:$(cat "$SB/port")"
printf '#!/bin/bash\necho "$@" > "%s"\n' "$SB/args" > "$FU/Unity"
LRM_ACCEL_ENDPOINT="$EP" bash "$UR" --name t:accel -- "$FU/Unity" -batchmode 2>/dev/null
grep -q -- "-cacheServerEndpoint $EP -cacheServerNamespacePrefix default " "$SB/args" && ok "배치 Unity 에 캐시 인자(접두사 default)" || ko "캐시 인자" "$(cat "$SB/args")"
printf '#!/bin/bash\n[ "$1" = read ] && { [ -f "%s" ]; exit; }\necho "$@" >> "%s"\n' "$SB/has" "$SB/writes" > "$SB/defaults"; chmod +x "$SB/defaults"
LRM_DEFAULTS="$SB/defaults" LRM_ACCEL_ENDPOINT="$EP" bash "$UR" --name t:pref -- true 2>/dev/null
grep -q "CacheServer2IPAddress -string $EP" "$SB/writes" && grep -q 'CacheServer2Mode -int 0' "$SB/writes" && ok "개인 설정이 없으면 스크립트 실행 전에 채움" || ko "설정 채우기" "$(cat "$SB/writes" 2>/dev/null)"
rm -f "$SB/writes"; : > "$SB/has"
LRM_DEFAULTS="$SB/defaults" LRM_ACCEL_ENDPOINT="$EP" bash "$UR" --name t:pref2 -- true 2>/dev/null
[ ! -f "$SB/writes" ] && ok "값이 있으면(사용자가 끈 값 포함) 그대로" || ko "설정 유지" "$(cat "$SB/writes")"
rm -f "$SB/has"
LRM_ACCEL=0 LRM_DEFAULTS="$SB/defaults" LRM_ACCEL_ENDPOINT="$EP" bash "$UR" --name t:pref3 -- true 2>/dev/null
[ ! -f "$SB/writes" ] && ok "LRM_ACCEL=0 이면 설정 안 씀" || ko "끄기" "$(cat "$SB/writes")"
kill "$srv" 2>/dev/null; wait "$srv" 2>/dev/null

# 12-09: open 으로 넘겨도 바이너리 직접 실행(child 가 Unity), -logFile 없으면 작업 공간 Logs/Editor.log
printf '#!/bin/bash\necho "$@" > "%s"\n' "$SB/args" > "$FU/Unity"; mkdir -p "$SB/ws/p"; rm -f "$SB/args"
LRM_ACCEL=0 bash "$UR" --name t:open -- open -g -n -a "$SB/fake/Unity.app" --args -projectPath "$SB/ws/p" 2>/dev/null
[ "$(cat "$SB/args" 2>/dev/null)" = "-projectPath $SB/ws/p -logFile $SB/ws/p/Logs/Editor.log" ] && ok "open → Unity 직접 실행 + 작업 공간 로그" || ko "open 바꾸기" "$(cat "$SB/args" 2>/dev/null)"
LRM_ACCEL=0 bash "$UR" --name t:log -- "$FU/Unity" -projectPath "$SB/ws/p" -logFile - 2>/dev/null
[ "$(cat "$SB/args")" = "-projectPath $SB/ws/p -logFile -" ] && ok "-logFile 을 준 경우 그대로" || ko "logFile 유지" "$(cat "$SB/args")"

printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
