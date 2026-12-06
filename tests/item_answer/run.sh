#!/usr/bin/env bash
# 봇 항목 답 전달(item_answer) 시험. 가짜 전송·가짜 터미널 목록만 씀(Orca 접근 없음)
# 사용: tests/item_answer/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" && exec python3 -m unittest discover -v -s . -p 'test_*.py' "$@"
