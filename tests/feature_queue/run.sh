#!/usr/bin/env bash
# 기능 착수 대기열(feature_queue) 시험. 가짜 gh·가짜 feature_open·임시 폴더만 씀(GitHub·Slack·작업판 접근 없음)
# 사용: tests/feature_queue/run.sh [unittest 인자]   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" && exec python3 -m unittest discover -v -s . -p 'test_*.py' "$@"
