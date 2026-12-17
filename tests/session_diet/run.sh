#!/usr/bin/env bash
set -u
S="$(cd "$(dirname "$0")/../.." && pwd)/claude/bin/session-diet"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0; ok(){ echo "ok - $1"; }; ng(){ echo "not ok - $1"; fail=1; }
mkdir -p "$T/bots/a" "$T/ws/r/w1" "$T/cfg"
echo '{"projects":{"'"$T"'/ws/r/w1":{},"/other":{}}}' > "$T/cfg/.claude.json"
export ORCA_BOTS_DIR="$T/bots" ORCA_WORKSPACES_DIR="$T/ws" CLAUDE_CONFIG_DIR="$T/cfg"
"$S" >/dev/null; [ ! -f "$T/bots/a/.claude/settings.local.json" ] && ok "미리보기는 쓰지 않음" || ng "미리보기는 쓰지 않음"
"$S" --apply >/dev/null
jq -e '.enabledPlugins["unity@claude-plugins-official"]==false' "$T/bots/a/.claude/settings.local.json" >/dev/null && ok "봇 플러그인 끔" || ng "봇 플러그인 끔"
jq -e --arg p "$T/ws/r/w1" '.projects[$p].disabledMcpServers|index("claude.ai Notion")' "$T/cfg/.claude.json" >/dev/null && ok "작업자 연결 끔" || ng "작업자 연결 끔"
jq -e '.projects["/other"].disabledMcpServers==null' "$T/cfg/.claude.json" >/dev/null && ok "범위 밖 그대로" || ng "범위 밖 그대로"
"$S" --apply --revert >/dev/null
jq -e --arg p "$T/ws/r/w1" '.projects[$p].disabledMcpServers==[]' "$T/cfg/.claude.json" >/dev/null && ok "되돌림" || ng "되돌림"
exit $fail
