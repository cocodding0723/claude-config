#!/usr/bin/env bash
# 기능 항목 답 바로 전달(item_relay)·진행 칸(item_progress) 시험. 가짜 orca·가짜 전송만 씀(Orca 접근 없음)
# 사용: tests/item_relay/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" && exec python3 -m unittest discover -v -s . -p 'test_*.py' "$@"
