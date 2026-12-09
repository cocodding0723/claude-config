#!/usr/bin/env bash
# 야간 실기기 PR 스모크 시험(가짜 gh·기기·Jira·보고, 임시 폴더). 라이브 폴더·기기·네트워크 호출 없음
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
. "$HERE/../../hubs/scripts/lib/py.sh"
exec "$PY" -I -m unittest discover -s "$HERE" -p 'test_*.py' "$@"
