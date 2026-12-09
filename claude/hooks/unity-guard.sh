#!/usr/bin/env bash
# PreToolUse(Bash): unity-run 을 거치지 않은 배치 Unity 실행 검사(12-07). 자리 규칙과 Accelerator 첫 임포트 업로드 대기가 빠지기 때문.
# 거부: Unity 실행 파일을 -batchmode·-runTests·-executeMethod 로 직접 실행. 예외: 명령 앞 LRM_UNITY_DIRECT=1(자리를 직접 받은 경우).
# 거부(12-09): unity-run 없이 GUI 에디터 실행('open …Unity.app'·바이너리 직접). 슬롯 밖 에디터가 42GB 까지 커져 메모리 고갈. 예외는 위와 같음.
# 거부(12-09): osascript 로 앱 이름·번들 ID 로 Unity 끄기(아무 Unity 나 꺼짐). 끄기는 kill <pid> 로 허용.
# 경고만: Tools/verify/verify.sh 를 감싸지 않고 실행(에디터 경로면 Unity 를 새로 띄우지 않아 막지 않음).
# -version 같은 조회·스크립트 파일 안의 호출은 통과. 판정은 lib/unity_guard.py. stdin: hook JSON.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""' 2>/dev/null)
# 빠른 거르기. unity3d: osascript 'quit app id com.unity3d…' 검사(12-09)가 소문자 번들 ID 만 담을 수 있어서
printf '%s' "$cmd" | grep -Eq 'Unity|UNITY|unity3d|verify\.sh' || exit 0
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
# -I 는 스크립트 폴더를 import 경로에서 빼므로 lib 를 unity_guard.py 가 직접 추가함
printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/unity_guard.py" || echo "unity-guard: 실행 실패 — 통과 처리" >&2
exit 0
