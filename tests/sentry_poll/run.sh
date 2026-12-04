#!/usr/bin/env bash
# Sentry 실행기 시험(가짜 Sentry·Discord·gh, 임시 폴더). 라이브 폴더·네트워크·토큰 파일 접근 없음
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
. "$HERE/../../hubs/scripts/lib/py.sh"
exec "$PY" -I -m unittest discover -s "$HERE" -p 'test_*.py' "$@"
