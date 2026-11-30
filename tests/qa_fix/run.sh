#!/usr/bin/env bash
# QA 수정 실행기 시험(가짜 작업 실행·Jira, 임시 폴더). 라이브 폴더·네트워크·claude 호출 없음
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
. "$HERE/../../hubs/scripts/lib/py.sh"
exec "$PY" -I -m unittest discover -s "$HERE" -p 'test_*.py' "$@"
