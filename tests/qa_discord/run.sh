#!/usr/bin/env bash
# QA Discord 채팅 어댑터 단위 시험(가짜 Discord·트래커, 네트워크 없음)
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
. "$HERE/../../hubs/scripts/lib/py.sh"
"$PY" -I "$HERE/test_choice.py" && "$PY" -I "$HERE/test_deploy_bot.py" && exec "$PY" -I "$HERE/test_discord.py" "$@"
