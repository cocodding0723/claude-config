#!/usr/bin/env bash
# 작업 시한(work_deadline)·결정 기한과의 분리·현황 문서 빨강 시험. 임시 작업 폴더만 씀
# 사용: tests/work_deadline/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" && exec python3 -m unittest discover -v -s . -p 'test_*.py' "$@"
