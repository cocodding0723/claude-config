#!/usr/bin/env bash
# unity-guard 시험: unity-run 없는 배치 Unity 거부, 감싼 실행·조회·GUI 통과, verify.sh 경고. 명령은 실행하지 않음.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
H="$HERE/../../claude/hooks"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }

U=/Applications/Unity/Hub/Editor/6000.3.16f1/Unity.app/Contents/MacOS/Unity
UR='~/.config/lrm-hubs/unity-run'
got() {
  jq -cn --arg c "$1" '{tool_input:{command:$c}}' | "$H/unity-guard.sh" |
    jq -r '.hookSpecificOutput | if .permissionDecision == "deny" then "deny" else "warn" end'
}
exp() { local r; r=$(got "$2"); [ "${r:-pass}" = "$3" ] && ok "$1" || ko "$1" "${r:-pass}: $2"; }

exp "직접 배치 실행 거부" "$U -batchmode -projectPath . -quit" deny
exp "변수로 부른 테스트 실행 거부" '"$UNITY" -runTests -testPlatform EditMode' deny
exp "대입·timeout·nohup 접두도 거부" "FOO=1 nohup timeout 600 $U -batchmode &" deny
exp "줄 이어쓰기도 거부" "cd /tmp && $U \\
  -batchmode -quit" deny
exp "bash -c 안도 거부" "bash -c '$U -batchmode'" deny
exp "unity-run 이 아닌 래퍼의 -- 뒤 거부" "board-run editmode -- $U -batchmode" deny
exp "unity-run 경유 통과" "$UR --name a:b -- $U -batchmode -quit" pass
exp "board-run → unity-run 통과" "board-run editmode -- $UR --name a:b -- $U -batchmode" pass
exp "자리를 직접 받은 경우 예외" "LRM_UNITY_DIRECT=1 $U -batchmode -quit" pass
exp "버전 조회 통과" "$U -version" pass
exp "GUI 에디터 통과" "$U -projectPath /tmp/x" pass
exp "파일 조회 통과" "ls $U && grep -n -- -batchmode run.sh" pass
exp "unity-run 으로 감싼 스크립트 통과" "$UR --name a:b -- bash Tools/verify/verify.sh --batch" pass
exp "감싸지 않은 verify.sh 경고" "bash Tools/verify/verify.sh --batch" warn
exp "직접 실행한 verify.sh 경고" "./Tools/verify/verify.sh" warn
exp "verify.sh --editor 통과" "bash Tools/verify/verify.sh --editor" pass
exp "verify.sh 문법 검사 통과" "bash -n Tools/verify/verify.sh" pass

printf '통과 %d · 실패 %d\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
