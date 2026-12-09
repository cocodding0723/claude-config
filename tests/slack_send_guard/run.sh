#!/usr/bin/env bash
# slack-send-guard 시험(사용자 12-04): 사장님 외 DM·표 밖 채널 새 글만 막고 나머지는 통과. 임시 HOME·시험 표만 씀, 전송 없음.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
G="$HERE/../../claude/hooks/slack-send-guard.sh"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-slackguard.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
mkdir -p "$SB/home/.config/lrm-hubs"
printf 'owner\tUOWNER01\t@boss\n' > "$SB/allow.tsv"
printf 'owner_dm\tDOWNER01\n' >> "$SB/allow.tsv"
printf 'channel\tCWORK001\torca-work\n' >> "$SB/allow.tsv"
export SLACK_ALLOW_TABLE="$SB/allow.tsv" LRM_HUB_DIR="$SB/home/.config/lrm-hubs" ORCA_BIN=/usr/bin/false

run() { printf '%s' "$1" | HOME="$SB/home" bash "$G" 2>/dev/null; }
exp() { # 설명 hook-JSON [pass|deny]
  local out got; out=$(run "$2")
  if [ -z "$out" ]; then got=pass; else got=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecision'); fi
  [ "$got" = "${3:-pass}" ] && ok "$1" || ko "$1" "기대 ${3:-pass}, 실제 $got"
}
b() { jq -cn --arg c "$1" '{tool_name:"Bash",tool_input:{command:$c}}'; }
m() { jq -cn --arg ch "$1" --arg th "${2:-}" '{tool_name:"mcp__claude_ai_Slack__slack_send_message",tool_input:({channel_id:$ch,message:"hi"} + (if $th=="" then {} else {thread_ts:$th} end))}'; }

exp "사장님 @이름 DM 통과" "$(b "orca slack post @boss '안녕'")"
exp "사장님 user: DM 통과" "$(b "orca slack post user:UOWNER01 --text x")"
exp "사장님 DM 채널 ref 통과" "$(b "orca slack post slack:T1:DOWNER01 x")"
exp "허용 채널 #이름 통과" "$(b "orca slack post '#orca-work' x")"
exp "허용 채널 링크 통과" "$(b "orca slack attach https://a.slack.com/archives/CWORK001 --file f.png")"
exp "ORCA_CLI_COMMAND 경유 허용 채널 통과" "$(b '"$ORCA_CLI_COMMAND" slack post slack:T1:CWORK001 x')"
exp "표 밖 채널 스레드 답글 통과" "$(b "orca slack post slack:T1:CTEAM001:1700000000.1 x")"
exp "orca bot reply 통과" "$(b "orca bot reply 'done'")"
exp "--help 통과" "$(b "orca slack post --help")"
exp "읽기 명령 통과" "$(b "orca slack read slack:T1:CTEAM001")"
exp "언급만(grep) 통과" "$(b "grep -n 'orca slack post @kim' doc.md")"
exp "slack_notify 채널 표 발송 통과" "$(b "slack_notify.sh --kind done x")"
exp "slack_notify 사장님 --to-user 통과" "$(b "slack_notify.sh --kind done --to-user UOWNER01 x")"
exp "MCP 사장님 ID 통과" "$(m UOWNER01)"
exp "MCP 허용 채널 통과" "$(m CWORK001)"
exp "MCP 표 밖 채널 스레드 통과" "$(m CTEAM001 1700000000.1)"
exp "다른 도구 통과" '{"tool_name":"mcp__claude_ai_Slack__slack_read_channel","tool_input":{"channel_id":"CTEAM001"}}'

exp "다른 사람 @DM 차단" "$(b "orca slack post @kim '안녕'")" deny
exp "다른 사람 user: DM 차단" "$(b "orca slack attach user:UKIM0001 --file a")" deny
exp "다른 DM 채널은 스레드여도 차단" "$(b "orca slack post slack:T1:DKIM0001:1700000000.1 x")" deny
exp "표 밖 채널 새 글 차단" "$(b "orca slack post '#general' x")" deny
exp "표 밖 채널 edit 차단" "$(b "orca slack edit slack:T1:CTEAM001:1700000000.1 --text y")" deny
exp "bash -c 안쪽도 차단" "$(b "bash -c \"orca slack post @kim x\"")" deny
exp "받는 곳 변수는 차단" "$(b 'orca slack post "$CH" x')" deny
exp "따옴표 없는 #이름은 차단(해석 불가)" "$(b "orca slack post #general x")" deny
exp "slack_notify 다른 사람 --to-user 차단" "$(b "slack_notify.sh --kind done --to-user UKIM0001 x")" deny
exp "MCP 다른 사람 DM 차단" "$(m UKIM0001)" deny
exp "MCP 표 밖 채널 새 글 차단" "$(m CTEAM001)" deny
exp "MCP 예약 발송도 차단" '{"tool_name":"mcp__claude_ai_Slack__slack_schedule_message","tool_input":{"channel_id":"CTEAM001","message":"x"}}' deny

msg=$(run "$(b "orca slack post @kim x")" | jq -r '.hookSpecificOutput.permissionDecisionReason')
case "$msg" in *원인:*조치:*D-SLK*) ok "차단 안내에 원인·조치·결정 번호";; *) ko "차단 안내" "$msg";; esac

# 승인 1건 = 1회: 승인 기록을 심고 한 번 통과, 두 번째는 차단
did=$(printf '%s' "$msg" | grep -oE 'D-SLK[0-9A-F]+' | head -1)
HOME="$SB/home" python3 -I - "$did" "$LRM_HUB_DIR" "$HERE/../../hubs/scripts" <<'PY'
import sys; sys.path.insert(0, sys.argv[3]); import approval_ledger
approval_ledger.Ledger(sys.argv[2]).approve("card:" + sys.argv[1], "test")
PY
exp "승인된 글 1회 통과" "$(b "orca slack post @kim x")"
exp "같은 승인으로 두 번째는 차단" "$(b "orca slack post @kim x")" deny
exp "승인과 다른 본문은 차단" "$(b "orca slack post @kim y")" deny

printf '\n합계: PASS %d, FAIL %d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
