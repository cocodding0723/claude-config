#!/usr/bin/env bash
# bot_chat 시험. 가짜 orca 실행 함수만 씀(임시 폴더).
# 사용: tests/bot_chat/run.sh [unittest 인자]   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" && exec python3 -m unittest discover -v -s . -p 'test_*.py' "$@"
