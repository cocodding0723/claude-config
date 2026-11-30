#!/usr/bin/env bash
# QA 봇 단위 시험(가짜 Slack·Jira, 네트워크 없음)
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
. "$HERE/../../hubs/scripts/lib/py.sh"
exec "$PY" -I "$HERE/test_qa.py" "$@"
