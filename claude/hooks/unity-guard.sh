#!/usr/bin/env bash
# PreToolUse(Bash): unity-run 을 거치지 않은 배치 Unity 실행 검사(12-07). 자리 규칙과 Accelerator 첫 임포트 업로드 대기가 빠지기 때문.
# 거부: Unity 실행 파일을 -batchmode·-runTests·-executeMethod 로 직접 실행. 예외: 명령 앞 LRM_UNITY_DIRECT=1(자리를 직접 받은 경우).
# 경고만: Tools/verify/verify.sh 를 감싸지 않고 실행(에디터 경로면 Unity 를 새로 띄우지 않아 막지 않음).
# GUI 에디터·-version 같은 조회·스크립트 파일 안의 호출은 통과. 판정은 lib/unity_guard.py. stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
printf '%s' "$cmd" | grep -Eq 'Unity|UNITY|verify\.sh' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
# -I 는 스크립트 폴더를 import 경로에서 빼므로 lib 를 unity_guard.py 가 직접 추가함
printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/unity_guard.py" || echo "unity-guard: 실행 실패 — 통과 처리" >&2
exit 0
