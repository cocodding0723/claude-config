#!/usr/bin/env bash
# install.sh 샌드박스 검증. 임시 HOME 에서만 실행하며 실제 ~/.claude 등은 읽지도 바꾸지도 않음.
# 선택: SETTINGS_SAMPLE=<settings.json 사본> 을 주면 그 파일로 병합 검증을 추가 실행함.
set -uo pipefail

REPO=$(cd "$(dirname "$0")/../.." && pwd -P)
INSTALL="$REPO/install.sh"
PYREAL=$(command -v python3)  # plist 치환 시험에서 쓰는 실제 3.10 이상 python3 절대 경로
unset GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM
PASS=0 FAIL=0

ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else ko "$name" "명령 실패: $*"; fi; }

# 폴더 상태 지문. 경로·링크 대상·파일 해시
snapshot() { (cd "$1" && find . -path ./.claude-config-backup -prune -o -print | LC_ALL=C sort | while read -r p; do
  if [ -L "$p" ]; then printf 'L %s -> %s\n' "$p" "$(readlink "$p")"; elif [ -f "$p" ]; then printf 'F %s %s\n' "$p" "$(shasum "$p" | cut -d' ' -f1)"; else printf 'D %s\n' "$p"; fi
done); }

# ---- 정적 검사 -------------------------------------------------------------
scripts=$(cd "$REPO" && find . -name '*.sh' -not -path './.git/*' | sort)
bad=0; for f in $scripts; do bash -n "$REPO/$f" 2>/dev/null || { bad=1; ko "bash -n" "$f"; }; done
[ "$bad" = 0 ] && ok "bash -n 전체 ($(echo "$scripts" | wc -l | tr -d ' ')개)"
if command -v shellcheck >/dev/null; then
  if (cd "$REPO" && shellcheck -S warning install.sh tests/install/run.sh >/dev/null 2>&1); then ok "shellcheck install.sh"; else ko "shellcheck" "install.sh 경고 있음"; fi
else
  printf 'SKIP  shellcheck — 미설치(brew install shellcheck)\n'
fi

# ---- links.tsv 정합 --------------------------------------------------------
entries=$(grep -v '^[[:space:]]*#' "$REPO/links.tsv" | grep -v '^[[:space:]]*$')
missing=0; while IFS=$'\t' read -r src dst mode; do [ -e "$REPO/$src" ] || { ko "links.tsv 원본" "$src 없음"; missing=1; }; done <<< "$entries"
[ "$missing" = 0 ] && ok "links.tsv 원본 전부 존재 ($(echo "$entries" | wc -l | tr -d ' ')줄)"
dups=$(echo "$entries" | cut -f2 | sort | uniq -d)
[ -z "$dups" ] && ok "links.tsv dst 중복 없음" || ko "links.tsv dst 중복" "$dups"
# hubs 스크립트는 dirname "$0"/lib 를 source 함. lib 파일 하나라도 빠지면 설치본이 시작 시 죽음(12-02 slack_off.sh 누락으로 보고 전송 중단)
nolink=""; for f in "$REPO"/hubs/scripts/lib/*; do r=${f#"$REPO"/}; echo "$entries" | cut -f1 | grep -qx "$r" || nolink="$nolink $r"; done
[ -z "$nolink" ] && ok "hubs/scripts/lib 전부 links.tsv 에 있음" || ko "lib 링크 누락" "$nolink"

# bash 5.2+ patsub_replacement 방어(이 맥은 3.2 라 동작 검증은 불가, 구문 존재만 확인)
grep -q '^shopt -u patsub_replacement' "$REPO/install.sh" && ok "install.sh patsub_replacement 방어" || ko "patsub_replacement" "shopt 줄 없음"

# git/repo-hooks/commit-msg 는 links.tsv 가 아니라 install.sh(install_repo_hook)가 설치하므로 제외
# 역방향: 링크 대상 폴더의 모든 추적 파일이 links.tsv 에 직접 또는 상위 폴더로 있어야 함(파일 추가 시 누락 방지)
srcs=$(echo "$entries" | cut -f1)
uncovered=$(cd "$REPO" && git ls-files skills claude codex hubs git | grep -v -x -F 'hubs/slack-bot.env.example' | grep -v -x -F 'git/repo-hooks/commit-msg' | while read -r f; do
  d=$f; hit=0
  while [ "$d" != "." ] && [ "$d" != "/" ]; do if echo "$srcs" | grep -qx -F "$d"; then hit=1; break; fi; d=$(dirname "$d"); done
  [ "$hit" = 1 ] || echo "$f"
done)
[ -z "$uncovered" ] && ok "links.tsv 역방향: 추적 파일 전부 목록에 포함" || ko "links.tsv 누락" "$(echo "$uncovered" | head -3 | tr '\n' ' ')"

# ---- 샌드박스 준비 ---------------------------------------------------------
SB=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox.XXXXXX")
trap 'rm -rf "${SB:?}"' EXIT
REAL_HOME="$HOME"
export HOME="$SB"
# 기존 파일이 저장소와 다른 샌드박스 시나리오가 많아 기본은 허용. 라이브 우선 점검은 6e 에서 환경변수 없이 따로 검증
export CLAUDE_CONFIG_ALLOW_LIVE_DIFF=1
mkdir -p "$SB/.claude/skills/comment-lint" "$SB/.claude/skills/synced" "$SB/.claude/hooks/lib" "$SB/.claude/hooks/state/logs" "$SB/.config/lrm-hubs/roles" "$SB/external-skill"
echo old-skill > "$SB/.claude/skills/comment-lint/SKILL.md"
echo bundle > "$SB/.claude/skills/synced/bundle.txt"
ln -s "$SB/external-skill" "$SB/.claude/skills/ext-link"
echo oldlib > "$SB/.claude/hooks/lib/common.sh"
echo log-line > "$SB/.claude/hooks/state/logs/hook.log"
echo old-rules > "$SB/.claude/CLAUDE.md"
echo DUMMY=1 > "$SB/.config/lrm-hubs/slack-bot.env"
echo local-role > "$SB/.config/lrm-hubs/roles/role-docs.txt"
printf '[user]\n\tname = sandbox\n' > "$SB/.gitconfig"
mkdir -p "$SB/.config/claude-config"
printf 'OWNER_NAME=VAL_OWNER\nPERSON_FULL=VAL_PERSON_FULL\nPERSON_SHORT=VAL_PERSON_SHORT\nDM_CHANNEL=VAL&DM_CHANNEL\nREMOTE_ENV=VAL_REMOTE\n' > "$SB/.config/claude-config/values.env"

# 현재 설정 = 기본값 + Orca 훅 15개(이벤트 앞·뒤 섞음) + 상태줄. 기본값 훅 7개와 합쳐 22개
ORCA_CMD='sh -c "$HOME/.orca/agent-hooks/claude-hook.sh"'
mk_current() {
  jq --arg c "$ORCA_CMD" '
    .statusLine = {type: "command", command: $c}
    | .hooks as $h
    | reduce ("PreToolUse PostToolUse UserPromptSubmit Stop SessionStart SessionEnd StopFailure SubagentStart SubagentStop TeammateIdle PostToolUseFailure PermissionRequest PostCompact Elicitation ElicitationResult" | split(" ")[]) as $e
        (.; .hooks[$e] = (if ($e|test("^(PreToolUse|Stop)$")) then [{hooks:[{type:"command",command:$c}]}] + ($h[$e] // []) else ($h[$e] // []) + [{hooks:[{type:"command",command:$c}]}] end))
  ' "$REPO/claude/settings.base.json" | sed "s#__HOME__#$SB#g"
}
# 같은 계층 안의 순서·중복 제거를 검출하도록 Orca 훅을 더하고 1개는 중복시킴. 내 훅은 저장소 기본값이 기준이라 더하지 않음
add_extras() {
  jq --arg c "$ORCA_CMD" '
    .hooks.PreToolUse += [{hooks:[{type:"command",command:($c + " # b")}]}]
    | .hooks.PostToolUse += [{hooks:[{type:"command",command:$c}]}, {hooks:[{type:"command",command:$c}]}, {hooks:[{type:"command",command:($c + " # b")}]}]'
}
mk_current | add_extras > "$SB/.claude/settings.json"
CUR_BYTES=$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)
cp "$SB/.claude/settings.json" "$SB/settings.original"
hooks_of() { jq '[.hooks[]?[]] | length' "$1"; }
[ "$(hooks_of "$SB/.claude/settings.json")" = 35 ] && ok "준비: 현재 설정 훅 35개(기본 16+Orca 15+추가 3+중복 1)" || ko "준비" "훅 수 $(hooks_of "$SB/.claude/settings.json")"
# Codex 훅: 다른 도구 항목 사이에 낡은 우리 항목이 끼어 있는 상태
mkdir -p "$SB/.codex"
jq -n '{hooks:{PreToolUse:[{matcher:"",hooks:[{type:"command",command:"gk a"}]},{matcher:"Bash",hooks:[{type:"command",command:"python3 /x/claude-compat.py",timeout:20}]},{hooks:[{type:"command",command:"orca b"}]}],Interrupt:[{hooks:[{type:"command",command:"orca c"}]}]}}' > "$SB/.codex/hooks.json"
chmod 600 "$SB/.codex/hooks.json"
SKILLS_BEFORE=$(ls "$SB/.claude/skills" | wc -l | tr -d ' ')

# ---- 1. dry-run: 아무것도 바뀌지 않음 --------------------------------------
before=$(snapshot "$SB")
dry=$("$INSTALL" --dry-run 2>&1); rc=$?
after=$(snapshot "$SB")
[ "$rc" = 0 ] && [ "$before" = "$after" ] && ok "dry-run 무변경" || ko "dry-run 무변경" "rc=$rc 지문 불일치"
want=$(echo "$entries" | wc -l | tr -d ' ')
got=$(echo "$dry" | grep -cE '^\[dry-run\] (LINK|BACKUP\+LINK|MERGE|COPY|RENDER|SKIP) ')
[ "$got" = "$want" ] && ok "dry-run 항목 수 = links.tsv ($want)" || ko "dry-run 항목 수" "출력 $got, 목록 $want"
[ ! -d "$SB/.claude-config-backup" ] && ok "dry-run 백업 폴더 미생성" || ko "dry-run 백업 폴더" "생성됨"

# ---- 2. 설치 ---------------------------------------------------------------
"$INSTALL" >/dev/null 2>&1; rc=$?
[ "$rc" = 0 ] && ok "설치 종료 코드 0" || ko "설치" "rc=$rc"
check "점검 모드 통과" "$INSTALL" --check
CX="$SB/.codex/hooks.json"
[ "$(jq -c '[.hooks.PreToolUse[].hooks[0].command | sub(".*/";"")]' "$CX")" = '["gk a","claude-compat.py","orca b"]' ] && [ "$(jq -c '.hooks.PreToolUse[1] | [.matcher, .hooks[0].timeout]' "$CX")" = '[null,35]' ] && ok "Codex 훅: 우리 항목만 제자리에서 갈림" || ko "Codex 훅 제자리" "$(jq -c .hooks.PreToolUse "$CX")"
[ "$(jq -c '.hooks.Interrupt[0].hooks[0].command' "$CX")" = '"orca c"' ] && [ "$(jq '.hooks.Stop | length' "$CX")" = 1 ] && ok "Codex 훅: 다른 도구 사건 유지·없던 사건 추가" || ko "Codex 훅 사건" ""
[ "$(stat -f '%Lp' "$CX")" = 600 ] && ok "Codex 훅 파일 권한 600" || ko "Codex 훅 권한" "$(stat -f '%Lp' "$CX")"
grep -q __HOME__ "$CX" && ko "Codex 훅 경로" "__HOME__ 남음" || ok "Codex 훅 경로 치환"
[ "$(readlink "$SB/.codex/hooks/claude-compat.py")" = "$REPO/codex/hooks/claude-compat.py" ] && ok "Codex 변환기 링크" || ko "Codex 변환기 링크" ""
AG="$SB/.codex/AGENTS.md"
grep -qx "$(grep -m1 '^## 커밋·리뷰 흐름' "$REPO/claude/CLAUDE.md")" "$AG" && grep -q '^## Codex 적용 규칙' "$AG" && [ "$(head -1 "$AG" | grep -c '여기서 고치지 않음')" = 1 ] && ok "AGENTS.md: CLAUDE.md + Codex 부분" || ko "AGENTS.md" ""
[ "$(wc -c < "$AG")" -lt 32768 ] && ok "AGENTS.md: Codex 기본 크기 한도(32KiB) 안" || ko "AGENTS.md 크기" "$(wc -c < "$AG")"
cp -p "$AG" "$SB/ag.orig"; echo x >> "$AG"; out=$("$INSTALL" --check 2>&1); rc=$?; mv "$SB/ag.orig" "$AG"
[ "$rc" = 1 ] && echo "$out" | grep -q 'DRIFT  .codex/AGENTS.md' && ok "AGENTS.md: 어긋나면 점검 실패" || ko "AGENTS.md 점검" "rc=$rc"
cp -p "$CX" "$SB/cx.orig"
jq -c 'to_entries | reverse | from_entries' "$CX" > "$CX.n" && cat "$CX.n" > "$CX" && rm "$CX.n"
"$INSTALL" --check >/dev/null 2>&1 && ok "Codex 훅: 들여쓰기만 다르면 점검 통과" || ko "Codex 훅 점검" ""
jq '.hooks.PreToolUse |= map(select(.hooks[0].command | contains("claude-compat") | not))' "$CX" > "$CX.n" && mv "$CX.n" "$CX"
out=$("$INSTALL" --check 2>&1); rc=$?; [ "$rc" = 1 ] && echo "$out" | grep -q 'DRIFT  .codex/hooks.json' && ok "Codex 훅: 우리 항목이 빠지면 점검 실패" || ko "Codex 훅 빠짐" "rc=$rc"
mv "$SB/cx.orig" "$CX"
# Orca 프로필의 낡은 훅은 안내만 하고 점검은 통과. 같은 훅이면 안내 없음
PF="$SB/Library/Application Support/orca/claude-profiles/abcd1234-x/home"; mkdir -p "$PF"
cp "$SB/.claude/settings.json" "$PF/settings.json"; out=$("$INSTALL" --check 2>&1); rc=$?
[ "$rc" = 0 ] && ! echo "$out" | grep -q PROFILE && ok "--check: 같은 훅 프로필은 안내 없음" || ko "--check 같은 프로필" "rc=$rc"
jq 'del(.hooks.PreToolUse[0])' "$SB/.claude/settings.json" > "$PF/settings.json"; out=$("$INSTALL" --check 2>&1); rc=$?
[ "$rc" = 0 ] && echo "$out" | grep -q 'PROFILE  abcd1234' && ok "--check: 낡은 프로필은 안내하고 통과" || ko "--check 낡은 프로필" "rc=$rc"
# 설치는 프로필의 hooks 만 맞춤: 옛 형태 교체, 사용자 훅·Orca 훅·다른 설정 유지, 되돌리기 가능
jq '.theme = "light" | .hooks.PreToolUse = [{matcher: "Bash", hooks: [{type: "command", command: "~/.claude/hooks/git-guard.sh"}, {type: "command", command: "~/my-hook.sh"}]},
    {hooks: [{type: "command", command: "sh $HOME/.orca/agent-hooks/claude-hook.sh"}]}]' "$SB/.claude/settings.json" > "$PF/settings.json"
cp "$PF/settings.json" "$SB/profile.orig"
CLAUDE_CONFIG_BACKUP_ROOT="$SB/profile-bk" "$INSTALL" --dry-run >/dev/null 2>&1
cmp -s "$SB/profile.orig" "$PF/settings.json" && ok "--dry-run: 프로필 그대로" || ko "프로필 dry-run" "바뀜"
CLAUDE_CONFIG_BACKUP_ROOT="$SB/profile-bk" "$INSTALL" >/dev/null 2>&1; rc=$?
cmds=$(jq -r '.hooks.PreToolUse[].hooks[].command' "$PF/settings.json")
[ "$rc" = 0 ] && echo "$cmds" | grep -q 'unity-guard.sh' && ! echo "$cmds" | grep -qx '~/.claude/hooks/git-guard.sh' && ok "설치: 프로필에 빠진 훅 추가·옛 형태 교체" || ko "프로필 훅 갱신" "rc=$rc"
echo "$cmds" | grep -qx '~/my-hook.sh' && echo "$cmds" | grep -q 'agent-hooks' && [ "$(jq -r .theme "$PF/settings.json")" = light ] && ok "설치: 프로필의 사용자 훅·Orca 훅·다른 설정 유지" || ko "프로필 유지" "$(jq -r .theme "$PF/settings.json")"
n=$(ls "$SB/profile-bk" | wc -l | tr -d ' '); CLAUDE_CONFIG_BACKUP_ROOT="$SB/profile-bk" "$INSTALL" >/dev/null 2>&1
[ "$n" = 1 ] && [ "$(ls "$SB/profile-bk" | wc -l | tr -d ' ')" = 1 ] && ok "설치: 맞춘 프로필은 다시 쓰지 않음" || ko "프로필 재설치" "백업 $n"
"$INSTALL" --restore "$SB/profile-bk/$(ls "$SB/profile-bk" | head -1)" >/dev/null 2>&1
cmp -s "$SB/profile.orig" "$PF/settings.json" && ok "--restore: 프로필 원본 복원" || ko "프로필 복원" "다름"
rm -rf "${SB:?}/Library/Application Support/orca"; rmdir "$SB/Library/Application Support"
# 복사 설치된 slack_socket.py 는 같은 폴더의 main_terminal.py 를 import 함. 공용 모듈이 설치되지 않으면 ModuleNotFoundError 로 즉시 종료
SOCK_INST="$SB/.config/lrm-hubs/slack_socket.py"
[ -f "$SOCK_INST" ] && [ ! -L "$SOCK_INST" ] && ok "slack_socket.py 는 복사 설치(링크 아님)" || ko "slack_socket 복사 설치" "링크이거나 없음"
out=$(python3 -I - "$SOCK_INST" 2>&1 <<'PY'
import sys, types, runpy
for n in ("slack_sdk", "slack_sdk.socket_mode", "slack_sdk.socket_mode.request", "slack_sdk.socket_mode.response"):
    sys.modules[n] = types.ModuleType(n)
sys.modules["slack_sdk"].WebClient = object
sys.modules["slack_sdk.socket_mode"].SocketModeClient = object
sys.modules["slack_sdk.socket_mode.request"].SocketModeRequest = object
sys.modules["slack_sdk.socket_mode.response"].SocketModeResponse = object
ns = runpy.run_path(sys.argv[1], run_name="not_main")  # 가짜 slack_sdk 로 import 만 수행(실제 연결 없음)
print("import-ok" if callable(ns.get("send_main")) else "no-send_main")
PY
)
[ "$out" = import-ok ] && ok "복사 설치된 slack_socket.py 가 공용 모듈(main_terminal.py)까지 import 됨" || ko "복사 설치본 import" "$(echo "$out" | tail -2)"
# doc-kit: 스킬·역할 파일 링크가 설치되고, 링크 너머로 스크립트가 실행되며, --check 가 끊긴 링크를 잡음
DK="$SB/.claude/skills/doc-kit"; DKROLE="$SB/.config/lrm-hubs/roles/role-doc-kit.txt"
[ "$(readlink "$DK")" = "$REPO/skills/doc-kit" ] && [ "$(readlink "$DKROLE")" = "$REPO/hubs/roles/role-doc-kit.txt" ] && ok "doc-kit 스킬·역할 파일 링크 설치" || ko "doc-kit 링크" "원본을 가리키지 않음"
DOC_KIT_CONFIG="$SB/없는설정.toml" python3 -I "$DK/scripts/doc_config.py" show >/dev/null 2>&1 && ok "doc-kit: 링크 경로로 doc_config.py 실행" || ko "doc-kit 링크 실행" ""
rm "$DK"
out=$("$INSTALL" --check 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$out" | grep -q 'doc-kit' && ok "--check: doc-kit 링크가 없으면 지적" || ko "--check doc-kit" "rc=$rc"
ln -s "$REPO/skills/doc-kit" "$DK"
check "doc-kit 링크 되돌린 뒤 점검 통과" "$INSTALL" --check
# orca-main: 스킬 폴더 링크, 설정 없으면 patrol.sh 가 orca 호출 전에 종료 코드 2 와 양식 파일 이름 안내
OM="$SB/.claude/skills/orca-main"
[ "$(readlink "$OM")" = "$REPO/skills/orca-main" ] && [ -f "$OM/references/main.env.example" ] && ok "orca-main 스킬 링크·설정 양식 설치" || ko "orca-main 링크" "원본을 가리키지 않음"
out=$(ORCA_MAIN_CONFIG="$SB/없는설정.env" bash "$OM/scripts/patrol.sh" 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$out" | grep -q 'main.env.example' && ok "orca-main patrol.sh: 설정 없으면 종료 코드 2·양식 안내" || ko "patrol.sh 설정 없음" "rc=$rc"
linkbad=0; while IFS=$'\t' read -r src dst mode; do
  [ "$mode" = link ] || continue
  [ -L "$SB/$dst" ] && [ -e "$SB/$dst" ] && [ "$(readlink "$SB/$dst")" = "$REPO/$src" ] || { linkbad=1; ko "링크" "$dst"; }
done <<< "$entries"
[ "$linkbad" = 0 ] && ok "링크 전부 정상(원본 가리킴)"
[ "$(ls "$SB/.claude/skills" | wc -l | tr -d ' ')" -ge "$SKILLS_BEFORE" ] && [ -d "$SB/.claude/skills/synced" ] && [ -L "$SB/.claude/skills/ext-link" ] && ok "synced 폴더·외부 링크 보존" || ko "synced·외부 링크" "사라짐"
[ -f "$SB/.claude/hooks/state/logs/hook.log" ] && ok "state 폴더 제자리(기존 로그 유지)" || ko "state" "로그 없음"
[ -f "$SB/.claude/hooks/lib/pre_compact.sh" ] && jq -e '.hooks.PreCompact[0].hooks[0].command == "bash ~/.claude/hooks/lib/pre_compact.sh"' "$SB/.claude/settings.json" >/dev/null && ok "PreCompact 훅 설치·설정 반영" || ko "PreCompact 설치" ""
[ ! -e "$REPO/claude/hooks/state" ] && ok "저장소에 state 폴더 없음" || ko "저장소 state" "생김"
[ "$(cat "$SB/.config/lrm-hubs/slack-bot.env")" = "DUMMY=1" ] && [ ! -L "$SB/.config/lrm-hubs/slack-bot.env" ] && ok "비밀 파일 미접촉" || ko "비밀 파일" "바뀜"
rend_bad=0
while IFS=$'\t' read -r src dst mode; do
  [ "$mode" = render ] || continue
  if [ -L "$SB/$dst" ] || [ ! -f "$SB/$dst" ] || grep -qE '__(OWNER_NAME|PERSON_FULL|PERSON_SHORT|DM_CHANNEL|REMOTE_ENV)__' "$SB/$dst"; then rend_bad=1; ko "render" "$dst"; fi
done <<< "$entries"
[ "$rend_bad" = 0 ] && ok "render 항목: 실제 파일·자리표시 전부 치환"
grep -qF 'VAL&DM_CHANNEL' "$SB/.config/lrm-hubs/roles/role-docs.txt" && grep -q 'VAL_PERSON_FULL' "$SB/.config/lrm-hubs/roles/role-tutorial.txt" && ok "render: 값 파일 값이 들어감" || ko "render 값" "누락"
grep -qF "VAL_REMOTE" "$SB/.claude/skills/orca-hub-create/scripts/pick_host.sh" && [ -x "$SB/.claude/skills/orca-hub-create/scripts/pick_host.sh" ] && ok "pick_host.sh 원격 주소 렌더·실행 권한" || ko "pick_host.sh 원격 주소 렌더·실행 권한" ""
# 옆 패널 수집기: 스크립트 링크, plist __HOME__ 치환·형식 정상, 링크 경로로 --help 실행
PCP="$SB/Library/LaunchAgents/ai.lrm.panelcollect.plist"
grep -q "<string>$SB/.config/lrm-hubs/panel_collect.sh</string>" "$PCP" && grep -q "<string>$SB/.config/lrm-hubs/panel-collect.log</string>" "$PCP" && ! grep -q '__HOME__' "$PCP" && plutil -lint "$PCP" >/dev/null && ok "수집기 plist __HOME__ 치환·형식 정상" || ko "수집기 plist" "치환·형식 오류"
PYTHONDONTWRITEBYTECODE=1 bash "$SB/.config/lrm-hubs/panel_collect.sh" --help 2>&1 | grep -q -- '--once' && [ -L "$SB/.config/lrm-hubs/panel_collect.py" ] && ok "수집기: 링크 경로로 --help 실행" || ko "수집기 링크 실행" ""
# 옆 패널 mod: Orca 세션이 실제로 읽는 dev-mods 위치에 실제 파일 5개(11-11 실측: skills 위치는 안 읽힘).
# 패널 데이터 2개·메인 체크아웃 경로가 이 HOME 기준. 옛 위치(~/.config/lrm-hubs/mods)는 더 만들지 않음
MOD="$SB/.claude/dev-mods/ab8a5233-c566-4f47-b3ee-4b573b330e22/lrm-board"
mod_bad=0; for f in .claude-plugin/plugin.json hooks/hooks.json hooks/register.tsx hooks/board.ts types/index.d.ts; do [ -f "$MOD/$f" ] && [ ! -L "$MOD/$f" ] || mod_bad=1; done
[ "$mod_bad" = 0 ] && jq -e '.name == "lrm-board"' "$MOD/.claude-plugin/plugin.json" >/dev/null && jq -e '.modules' "$MOD/hooks/hooks.json" >/dev/null && ok "lrm-board mod 파일 5개 복사·JSON 정상" || ko "lrm-board 복사" "파일 누락·링크·JSON 오류"
grep -qF "'$SB/.config/lrm-hubs/panel-auto.json'" "$MOD/hooks/register.tsx" && grep -qF "'$SB/orca/LoveRevolutionMaker'" "$MOD/hooks/register.tsx" && ! grep -q '__HOME__' "$MOD/hooks/register.tsx" && ok "lrm-board: panel-auto.json·메인 체크아웃 경로 __HOME__ 치환" || ko "lrm-board 치환" ""
[ -d "$MOD" ] && [ ! -L "$MOD" ] && [ ! -e "$SB/.config/lrm-hubs/mods" ] && ok "lrm-board: 전역 mod 위치에 실제 폴더, 옛 mods 위치 미생성" || ko "lrm-board 위치" ""
# 복사 설치본 import: 설치 폴더 안 파일만으로 접수기가 돌고(-I), 수신기가 import 하는 장부 모듈도 함께 설치됐는지
LH="$SB/.config/lrm-hubs"
for m in ledger.py ledger_sync.py intake.py; do [ -f "$LH/$m" ] && [ ! -L "$LH/$m" ] || ko "복사 설치 $m" "실제 파일 없음"; done
mkdir -p "$SB/intake-hub"
printf '{"type":"note","ts":"%s","text":"ui: 설치 시험"}\n{"type":"note","ts":"%s","text":"머리말 없음"}\n' "$(date +%s).000001" "$(date +%s).000002" > "$SB/intake-hub/slack-inbox.jsonl"
out=$(cd "$SB" && LRM_HUB_DIR="$SB/intake-hub" LRM_ORCA=/usr/bin/false LRM_INTAKE_ROUTES="$LH/intake-routes.tsv" python3 -I "$LH/intake.py" --once --json 2>&1); rc=$?
echo "$out" | grep -q '"hub": "ui"' && echo "$out" | grep -q '"hub": "main"' && [ "$rc" = 0 ] && [ "$(grep -c . "$SB/intake-hub/feedback-ledger.tsv")" = 3 ] && ok "복사 설치본 intake.py: -I 실행·번호 2개·장부 2행·라우팅(ui, main)" || ko "복사 설치본 intake.py" "rc=$rc $(echo "$out" | head -2 | tr '\n' ' ')"
out=$(cd "$SB" && LRM_HUB_DIR="$SB/intake-hub" LRM_ORCA=/usr/bin/false LRM_INTAKE_ROUTES="$LH/intake-routes.tsv" python3 -I "$LH/intake.py" --once --json 2>&1)
echo "$out" | grep -q '"new": \[\]' && ok "복사 설치본 재실행: 접수 0건(멱등)" || ko "복사 설치본 재실행" "$out"
PYTHONDONTWRITEBYTECODE=1 python3 -I -c "import sys; sys.path.insert(0,'$LH'); import ledger, ledger_sync, main_terminal, slack_push, intake" 2>/dev/null && ok "복사 설치본 ledger·ledger_sync·intake import" || ko "복사 설치본 import" "ledger_sync 등 누락"
[ -f "$LH/intake-routes.tsv" ] && ok "머리말 표 intake-routes.tsv 설치" || ko "머리말 표" "미설치"
[ "$(git config --global core.hooksPath)" = "~/.config/git/hooks" ] && [ "$(git config --global pull.rebase)" = true ] && [ "$(git config --global merge.ff)" = false ] && ok "git 설정 4개 키" || ko "git 설정" ""
grep -q 'name = sandbox' "$SB/.gitconfig" && ok "git 사용자 값 보존" || ko "git 사용자 값" "사라짐"
BK=$(ls -d "$SB/.claude-config-backup"/*/ | head -1); BK=${BK%/}
[ "$(ls -d "$SB/.claude-config-backup"/*/ | wc -l | tr -d ' ')" = 1 ] && ok "백업 폴더 1개" || ko "백업 폴더 수" ""
[ -n "$(grep -rl '^old-skill$' "$BK/files" 2>/dev/null | head -1)" ] && ok "기존 스킬 폴더 백업됨" || ko "스킬 백업" "내용 없음"
[ -n "$(grep -rl '^local-role$' "$BK/files" 2>/dev/null | head -1)" ] && ok "render 대상의 기존 로컬 파일 백업됨" || ko "role 백업" "내용 없음"

# ---- 3. 설정 병합: 훅 보존·순서·바이트 동일 --------------------------------
merge_checks() {
  local label="$1" orig="$2" cur="$SB/.claude/settings.json" exp
  local def='def orca: tostring | contains(".orca/agent-hooks"); def dd: reduce .[] as $i ([]; if any(.[]; . == $i) then . else . + [$i] end);'
  # 기대값: 이벤트마다 [내 훅(순서 유지, 중복 제거)] + [Orca 훅(순서 유지, 중복 제거)]
  exp=$(jq -S -c "$def"' .hooks | map_values(([.[] | select(orca | not)] | dd) + ([.[] | select(orca)] | dd))' "$orig")
  [ "$exp" = "$(jq -S -c '.hooks' "$cur")" ] && ok "$label 훅: 이벤트별 [내 훅]+[Orca 훅] 순서 유지·중복 제거" || ko "$label 훅 순서·내용" "기대와 다름"
  [ "$(jq -c '.statusLine' "$orig")" = "$(jq -c '.statusLine' "$cur")" ] && ok "$label 상태줄 보존" || ko "$label 상태줄" "다름"
  [ "$(jq -S -c 'del(.hooks,.statusLine)' "$orig")" = "$(jq -S -c 'del(.hooks,.statusLine)' "$cur")" ] && ok "$label 나머지 설정 동일" || ko "$label 나머지 설정" "다름"
}
merge_checks "병합" "$SB/settings.original"
h1=$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)
"$INSTALL" >/dev/null 2>&1
h2=$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)
[ "$h1" = "$h2" ] && ok "재설치 시 settings.json 바이트 동일" || ko "재설치 바이트" "달라짐"

# ---- 4. 재설치 멱등 --------------------------------------------------------
before=$(snapshot "$SB")
out=$("$INSTALL" 2>&1); rc=$?
after=$(snapshot "$SB")
[ "$rc" = 0 ] && [ "$before" = "$after" ] && ok "재설치 무변경(멱등)" || ko "재설치 멱등" "rc=$rc 지문 불일치"
[ "$(ls -d "$SB/.claude-config-backup"/*/ | wc -l | tr -d ' ')" = 1 ] && ok "재설치 후에도 백업 폴더 1개" || ko "재설치 백업 폴더" "늘어남"
echo "$out" | grep -q '요약: 링크 0, 병합 0, 복사 0' && ok "재설치 요약 0건 변경" || ko "재설치 요약" "$(echo "$out" | grep '요약:')"
# 설치 뒤 할 일: 시크릿은 권한만 지적하고 내용(DUMMY=1)은 출력하지 않음, 없는 main.env 는 양식 안내
echo "$out" | grep -q '\[권한\] ~/.config/lrm-hubs/slack-bot.env 권한 644' && echo "$out" | grep -q '\[필요\] ~/.config/lrm-hubs/main.env 없음: skills/orca-main/references/main.env.example' && ! echo "$out" | grep -q 'DUMMY' && ok "설치 뒤 할 일: 시크릿 권한·main.env 양식 안내, 내용 미출력" || ko "설치 뒤 할 일" "$(echo "$out" | grep -A6 '설치 뒤 할 일' | tr '\n' ' ')"

# ---- 5. 훅 state 경로 -------------------------------------------------------
st=$(bash -c 'source "$HOME/.claude/hooks/lib/common.sh"; printf "%s" "$STATE_DIR"' 2>/dev/null)
[ "$st" = "$SB/.claude/hooks/state" ] && ok "링크 경로로 읽은 STATE_DIR = 홈 쪽" || ko "STATE_DIR" "$st"
[ ! -e "$REPO/claude/hooks/state" ] && ok "common.sh 실행 뒤에도 저장소에 state 없음" || ko "저장소 state" "생김"

# ---- 5b. git 훅이 링크 경로로 동작 -------------------------------------------
GT=$(mktemp -d "${TMPDIR:-/tmp}/cc-gittest.XXXXXX")
(cd "$GT" && git init -q -b main . && git -c user.name=t -c user.email=t@t commit -q --allow-empty -m "초기" >/dev/null 2>&1)
git -C "$GT" rev-parse -q --verify HEAD >/dev/null 2>&1 && ok "git 훅 링크 상태에서 커밋 가능" || ko "git 커밋" "훅이 커밋을 막음"
(cd "$GT" && git -c user.name=t -c user.email=t@t commit -q --allow-empty -m "둘째" >/dev/null 2>&1)
if (cd "$GT" && git rebase --force-rebase HEAD~1 >/dev/null 2>&1); then ko "pre-rebase 보호" "main 에서 rebase 가 통과함"; else
  if (cd "$GT" && ALLOW_SHARED_REBASE=1 git rebase --force-rebase HEAD~1 >/dev/null 2>&1); then ok "pre-rebase 가 공유 브랜치 rebase 차단(우회 변수로는 통과)"; else ko "pre-rebase" "훅이 아닌 다른 이유로 실패"; fi
fi
rm -rf "${GT:?}"

# ---- 6. 되돌리기 -----------------------------------------------------------
# 복원 전 지문: 복원 2회·부분 실패 재실행이 같은 최종 상태에 도달하는지 비교
cp -a "$BK" "$SB.bk-part"
head -8 "$BK/backup.tsv" > "$SB.bk-part/backup.tsv"
"$INSTALL" --restore "$BK" >/dev/null 2>&1; rc=$?
[ "$rc" = 0 ] && ok "복원 종료 코드 0" || ko "복원" "rc=$rc"
[ ! -L "$SB/.claude/skills/comment-lint" ] && [ "$(cat "$SB/.claude/skills/comment-lint/SKILL.md")" = "old-skill" ] && ok "복원: 스킬 폴더 실제 폴더로 복귀" || ko "복원 스킬" ""
[ "$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)" = "$CUR_BYTES" ] && ok "복원: settings.json 바이트 동일" || ko "복원 settings" "다름"
[ ! -L "$SB/.claude/hooks/lib" ] && [ "$(cat "$SB/.claude/hooks/lib/common.sh")" = "oldlib" ] && ok "복원: hooks/lib 복귀" || ko "복원 hooks/lib" ""
[ "$(cat "$SB/.config/lrm-hubs/roles/role-docs.txt")" = "local-role" ] && ok "복원: render 대상 원래 로컬 파일로 복귀" || ko "복원 role-docs" ""
[ -z "$(find "$SB/.claude" "$SB/.config" -type l ! -name ext-link 2>/dev/null)" ] && ok "복원: 저장소를 가리키는 링크 0개" || ko "복원 링크 잔존" "$(find "$SB/.claude" "$SB/.config" -type l ! -name ext-link | head -3)"
[ -f "$SB/.claude/hooks/state/logs/hook.log" ] && [ -d "$SB/.claude/skills/synced" ] && [ -L "$SB/.claude/skills/ext-link" ] && ok "복원: state·synced·외부 링크 그대로" || ko "복원 부수 영향" ""
grep -q 'name = sandbox' "$SB/.gitconfig" && ! git config --global --get core.hooksPath >/dev/null 2>&1 && ok "복원: .gitconfig 원상" || ko "복원 gitconfig" ""
[ ! -e "$SB/.config/git" ] && [ ! -e "$SB/Library" ] && [ ! -e "$SB/.claude/skills/orca-hub-create" ] && ok "복원: 설치가 새로 만든 빈 폴더 제거" || ko "복원 빈 폴더" "$(ls -d "$SB/.config/git" "$SB/Library" "$SB/.claude/skills/orca-hub-create" 2>/dev/null | tr '\n' ' ')"
[ -d "$SB/.config/lrm-hubs/roles" ] && [ -d "$SB/.config/claude-config" ] && ok "복원: 원래 있던 폴더는 유지" || ko "복원 폴더 유지" ""

# 복원 2회 연속: 백업이 남아 있어 같은 결과여야 함(1회차가 백업을 소모하면 파일이 사라짐)
before=$(snapshot "$SB")
"$INSTALL" --restore "$BK" >/dev/null 2>&1; rc=$?
after=$(snapshot "$SB")
[ "$rc" = 0 ] && [ "$before" = "$after" ] && [ "$(cat "$SB/.claude/CLAUDE.md")" = "old-rules" ] && ok "복원 2회 연속: 무변경·CLAUDE.md 보존" || ko "복원 2회" "rc=$rc 지문 $([ "$before" = "$after" ] && echo 같음 || echo 다름)"
[ -f "$BK/backup.tsv" ] && [ -n "$(grep -rl '^old-rules$' "$BK/files" 2>/dev/null | head -1)" ] && ok "복원 뒤에도 백업 원본 보존" || ko "복원 백업 보존" "소모됨"

# 부분 실패 재실행: 앞 8줄만 복원한 상태에서 전체 복원을 다시 실행
"$INSTALL" >/dev/null 2>&1
"$INSTALL" --restore "$SB.bk-part" >/dev/null 2>&1
"$INSTALL" --restore "$BK" >/dev/null 2>&1; rc=$?
[ "$rc" = 0 ] && [ "$(cat "$SB/.claude/CLAUDE.md")" = "old-rules" ] && [ "$(cat "$SB/.claude/skills/comment-lint/SKILL.md")" = "old-skill" ] && [ "$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)" = "$CUR_BYTES" ] && ok "부분 복원 뒤 전체 복원 재실행: 원상" || ko "부분 실패 재실행" "rc=$rc"
"$INSTALL" >/dev/null 2>&1

# 백업 원본이 사라진 manifest 는 아무것도 지우지 않고 중단
BK2=$(ls -d "$SB/.claude-config-backup"/*/ | tail -1); BK2=${BK2%/}
victim=$(awk -F'\t' '$1=="move" {v=$3} END {print v}' "$BK2/backup.tsv")
if [ -n "$victim" ]; then
  mv "$victim" "$victim.gone"
  before=$(snapshot "$SB")
  "$INSTALL" --restore "$BK2" >/dev/null 2>&1; rc=$?
  after=$(snapshot "$SB")
  [ "$rc" != 0 ] && [ "$before" = "$after" ] && ok "백업 원본 없으면 복원 중단·무변경" || ko "백업 누락 복원" "rc=$rc"
  mv "$victim.gone" "$victim"
else ko "백업 누락 복원" "move 항목 없음"; fi
"$INSTALL" --restore "$BK2" >/dev/null 2>&1
rm -rf "${SB:?}.bk-part"

# ---- 6b. 백업 실패 시 중단 ---------------------------------------------------
SB2=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox2.XXXXXX")
mkdir -p "$SB2/.claude/skills/comment-lint"; echo keep > "$SB2/.claude/skills/comment-lint/SKILL.md"; echo old > "$SB2/.claude/CLAUDE.md"
HOME="$SB2" CLAUDE_CONFIG_BACKUP_ROOT=/dev/null/blocked "$INSTALL" >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$(cat "$SB2/.claude/CLAUDE.md")" = old ] && [ ! -L "$SB2/.claude/CLAUDE.md" ] && [ -z "$(find "$SB2/.claude/skills/comment-lint" -type l)" ] && ok "백업 불가 시 링크 없이 중단(기존 폴더 안 링크 없음)" || ko "백업 실패 중단" "rc=$rc"
printf '{bad' > "$SB2/.claude/settings.json"; rm -f "$SB2/.claude/CLAUDE.md"
HOME="$SB2" "$INSTALL" --dry-run >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && ok "깨진 settings.json 이면 중단" || ko "깨진 settings" "rc=$rc"
rm -rf "${SB2:?}"

# ---- 6d. 백업 이동(mv) 실패 시 링크 없이 중단 ---------------------------------
SB4=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox4.XXXXXX")
mkdir -p "$SB4/.claude/skills/comment-lint" "$SB4/.config/claude-config"
echo keep > "$SB4/.claude/skills/comment-lint/SKILL.md"
cp "$SB/.config/claude-config/values.env" "$SB4/.config/claude-config/values.env"
# 디렉터리 이동은 그 디렉터리의 쓰기 권한이 필요해서, 읽기 전용이면 mv 만 실패함
chmod 555 "$SB4/.claude/skills/comment-lint"
out=$(HOME="$SB4" "$INSTALL" 2>&1); rc=$?
chmod 755 "$SB4/.claude/skills/comment-lint"
[ "$rc" != 0 ] && echo "$out" | grep -q '백업 이동 실패' && [ -z "$(find "$SB4/.claude/skills/comment-lint" -type l)" ] && [ "$(cat "$SB4/.claude/skills/comment-lint/SKILL.md")" = keep ] && ok "mv 실패 시 '백업 이동 실패'로 링크 없이 중단" || ko "mv 실패 중단" "rc=$rc"
rm -rf "${SB4:?}"

# ---- 6c. 값 파일 없으면 변경 없이 중단 ---------------------------------------
SB3=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox3.XXXXXX")
echo keep > "$SB3/CLAUDE.keep"
before=$(snapshot "$SB3")
HOME="$SB3" "$INSTALL" >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$before" = "$(snapshot "$SB3")" ] && ok "값 파일 없으면 아무것도 바꾸지 않고 중단" || ko "값 파일 없음" "rc=$rc"
mkdir -p "$SB3/.config/claude-config"; printf 'OWNER_NAME=a\n' > "$SB3/.config/claude-config/values.env"
HOME="$SB3" "$INSTALL" --dry-run >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && ok "값 파일에 빈 키가 있으면 중단" || ko "값 파일 빈 키" "rc=$rc"
rm -rf "${SB3:?}"

# ---- 6e. 라이브가 저장소보다 앞서면 변경 전 중단 ------------------------------
SB5=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox5.XXXXXX")
mkdir -p "$SB5/.config/lrm-hubs" "$SB5/.config/claude-config" "$SB5/.claude"
cp "$SB/.config/claude-config/values.env" "$SB5/.config/claude-config/values.env"
# 저장소와 같은 파일은 통과해야 하고, 내용이 다른 slack_poll 은 걸려야 함
cp "$REPO/hubs/scripts/restart_hub.sh" "$SB5/.config/lrm-hubs/restart_hub.sh"
echo "# newer live" > "$SB5/.config/lrm-hubs/slack_poll.sh"
before=$(snapshot "$SB5")
out=$(env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF HOME="$SB5" "$INSTALL" --diff-live 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$out" | grep -q 'LIVE-NEWER .config/lrm-hubs/slack_poll.sh' && ! echo "$out" | grep -q 'restart_hub' && ok "--diff-live: 라이브가 앞선 파일만 지적(같은 파일은 통과)" || ko "diff-live" "rc=$rc $(echo "$out" | head -3 | tr '\n' ' ')"
env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF HOME="$SB5" "$INSTALL" >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$before" = "$(snapshot "$SB5")" ] && ok "라이브가 앞서면 설치가 변경 없이 중단" || ko "라이브 우선 중단" "rc=$rc"
env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF HOME="$SB5" "$INSTALL" --dry-run >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && ok "dry-run 도 라이브 우선이면 중단" || ko "dry-run 라이브 우선" "rc=$rc"
env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF HOME="$SB5" "$INSTALL" --allow-live-diff >/dev/null 2>&1; rc=$?
[ "$rc" = 0 ] && [ -L "$SB5/.config/lrm-hubs/slack_poll.sh" ] && ok "--allow-live-diff 로 진행하면 백업 후 링크" || ko "allow-live-diff" "rc=$rc"
rm -rf "${SB5:?}"

# ---- 6g. orca-main 옛 양식 이름: 문서 차이는 규칙이 흡수, 라이브에만 남은 옛 파일은 지적 ----
SB7=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox7.XXXXXX")
mkdir -p "$SB7/.config/claude-config" "$SB7/.claude/skills"
cp "$SB/.config/claude-config/values.env" "$SB7/.config/claude-config/values.env"
cp -R "$REPO/skills/orca-main" "$SB7/.claude/skills/orca-main"
mv "$SB7/.claude/skills/orca-main/references/main.env.example" "$SB7/.claude/skills/orca-main/references/config.example.env"
sed -i '' 's#main\.env\.example#config.example.env#g' "$SB7/.claude/skills/orca-main/SKILL.md" "$SB7/.claude/skills/orca-main/scripts/patrol.sh"
out=$(env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF HOME="$SB7" "$INSTALL" --diff-live 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$out" | grep -q 'LIVE-ONLY  .claude/skills/orca-main/references/config.example.env' && ! echo "$out" | grep -qE 'orca-main/(SKILL.md|scripts/patrol.sh)' && ok "orca-main 옛 이름: 문서 2개는 규칙 흡수, 옛 양식 파일만 LIVE-ONLY" || ko "orca-main 라이브 차이" "rc=$rc $(echo "$out" | grep orca-main | head -3 | tr '\n' ' ')"
rm -rf "${SB7:?}"

# ---- 6h. Slack 수신 launchd 폐기(묶음 A): 설치·재적재해도 slackpoll·slacksocket·reportderived 가 생기지 않음 ----
SB8=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox8.XXXXXX")
mkdir -p "$SB8/.config/claude-config" "$SB8/fakebin"
cp "$SB/.config/claude-config/values.env" "$SB8/.config/claude-config/values.env"
printf '#!/bin/sh\necho "$*" >> "%s/launchctl.log"\n' "$SB8" > "$SB8/fakebin/launchctl"; chmod +x "$SB8/fakebin/launchctl"
if [ "$(PATH="$SB8/fakebin:$PATH" command -v launchctl)" = "$SB8/fakebin/launchctl" ]; then
  out=$(PATH="$SB8/fakebin:$PATH" HOME="$SB8" CLAUDE_CONFIG_PYTHON3=$PYREAL env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF "$INSTALL" --reload-launchd 2>&1); rc=$?
  [ "$rc" = 0 ] && ! grep -qE 'slackpoll|slacksocket|reportderived' "$SB8/launchctl.log" 2>/dev/null && ! ls "$SB8/Library/LaunchAgents" "$SB8/.config/lrm-hubs" 2>/dev/null | grep -qE 'ai\.lrm\.(slackpoll|slacksocket|reportderived)' && ok "폐기한 Slack 수신 plist 는 설치·적재 안 됨" || ko "폐기 plist" "rc=$rc $(tr '\n' ' ' < "$SB8/launchctl.log" 2>/dev/null)"
  echo "$out" | grep -q '\[필요\] ~/.config/lrm-hubs/slack-bot.env 없음: 파일을 만들고 SLACK_BOT_TOKEN=·SLACK_USER_ID=' && ok "설치 뒤 할 일: slack-bot.env 없으면 키 이름만 안내" || ko "slack-bot.env 안내" ""
else
  printf 'SKIP  폐기 plist launchd 시험 — 가짜 launchctl 이 PATH 에서 우선하지 않음\n'
fi
rm -rf "${SB8:?}"
# __PYTHON3__ 치환 검증: 상대 경로·없는 경로·실행 권한 없음·3.10 미만은 설치 단계에서 원인·조치와 함께 실패, 통과 경로는 plist 에 그대로 들어감
SB8D=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox8d.XXXXXX")
mkdir -p "$SB8D/.config/claude-config" "$SB8D/old"
cp "$SB/.config/claude-config/values.env" "$SB8D/.config/claude-config/values.env"
printf '#!/bin/sh\nexit 0\n' > "$SB8D/noexec"; printf '#!/bin/sh\n[ "$2" = "-c" ] && echo 3.9 && exit 1\nexit 1\n' > "$SB8D/old/python3"; chmod +x "$SB8D/old/python3"
printf '#!/bin/sh\necho boom >&2; exit 3\n' > "$SB8D/broken"; chmod +x "$SB8D/broken"
py_install() { HOME="$SB8D" CLAUDE_CONFIG_PYTHON3="$1" env -u CLAUDE_CONFIG_ALLOW_LIVE_DIFF "$INSTALL" --dry-run 2>&1; }
out=$(py_install python3); rc=$?;                 [ "$rc" != 0 ] && echo "$out" | grep -q "ERROR: python3 경로가 절대 경로가 아님" && echo "$out" | grep -q "CLAUDE_CONFIG_PYTHON3=<절대 경로>" && ok "__PYTHON3__: 상대 경로 'python3' 거부(원인·조치 메시지)" || ko "상대 경로 python3" "rc=$rc $(echo "$out" | tail -2 | tr '\n' ' ')"
out=$(py_install "$SB8D/없음"); rc=$?;            [ "$rc" != 0 ] && echo "$out" | grep -q "ERROR: python3 실행 불가" && ok "__PYTHON3__: 없는 절대 경로 거부" || ko "없는 경로" "rc=$rc"
chmod -x "$SB8D/noexec"; out=$(py_install "$SB8D/noexec"); rc=$?; [ "$rc" != 0 ] && echo "$out" | grep -q "ERROR: python3 실행 불가" && ok "__PYTHON3__: 실행 권한 없는 파일 거부" || ko "실행 권한 없음" "rc=$rc"
out=$(py_install "$SB8D/old/python3"); rc=$?;     [ "$rc" != 0 ] && echo "$out" | grep -q "ERROR: python3 버전 3.9 은 3.10 미만" && echo "$out" | grep -q "brew install python" && ok "__PYTHON3__: 3.9 거부(버전·조치 메시지)" || ko "3.9 거부" "rc=$rc $(echo "$out" | tail -2 | tr '\n' ' ')"
out=$(py_install "$SB8D/broken"); rc=$?;         [ "$rc" != 0 ] && echo "$out" | grep -q "ERROR: python3 실행 실패" && ok "__PYTHON3__: 실행이 실패하는 python3 거부" || ko "실행 실패" "rc=$rc"
if [ -x /usr/bin/python3 ] && /usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info < (3, 10) else 1)' 2>/dev/null; then
  # 격리 실행기(test-box) 안에서는 시스템 python3 가 도구 경로 캐시를 못 써 경고를 먼저 찍음 → 버전 대신 '실행 실패'로 거부됨. 거부 자체는 같음
  want="ERROR: python3 버전 3.9 은 3.10 미만"; [ -n "${LRM_TEST_BOX:-}" ] && want="ERROR: python3 \(버전 3.9 은 3.10 미만\|실행 실패\)"
  out=$(py_install /usr/bin/python3); rc=$?;      [ "$rc" != 0 ] && echo "$out" | grep -q "$want" && ok "__PYTHON3__: 시스템 /usr/bin/python3(3.9) 거부" || ko "시스템 3.9" "rc=$rc"
fi
out=$(py_install "$PYREAL"); rc=$?;               [ "$rc" = 0 ] && ok "__PYTHON3__: 3.10 이상 절대 경로는 통과" || ko "정상 python3 통과" "rc=$rc $(echo "$out" | tail -2 | tr '\n' ' ')"
before=$(snapshot "$SB8D"); py_install python3 >/dev/null; [ "$before" = "$(snapshot "$SB8D")" ] && ok "__PYTHON3__ 거부 시 HOME 무변경" || ko "거부 시 무변경" "변경됨"
rm -rf "${SB8D:?}"
# 수신기 연결 실패: traceback 없이 한 줄 로그·종료 코드 2. slack_sdk 는 가짜 모듈로 대체(네트워크 없음)
SB8C=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox8c.XXXXXX")
mkdir -p "$SB8C/stub/slack_sdk/socket_mode" "$SB8C/hub"
printf 'class WebClient:\n    def __init__(self, token=None): pass\n' > "$SB8C/stub/slack_sdk/__init__.py"
printf 'class SocketModeClient:\n    def __init__(self, app_token, **kw): self.socket_mode_request_listeners = []\n    def connect(self): raise ConnectionError("FAKE_DETAIL")\n' > "$SB8C/stub/slack_sdk/socket_mode/__init__.py"

printf 'class SocketModeRequest: pass\n' > "$SB8C/stub/slack_sdk/socket_mode/request.py"
printf 'class SocketModeResponse:\n    def __init__(self, envelope_id): pass\n' > "$SB8C/stub/slack_sdk/socket_mode/response.py"
printf 'SLACK_APP_TOKEN=xapp-%s\nSLACK_BOT_TOKEN=bot-%s\n' "1-FAKE" "FAKE" > "$SB8C/hub/slack-bot.env"
out=$(PYTHONPATH="$SB8C/stub" LRM_HUB_DIR="$SB8C/hub" python3 "$REPO/hubs/scripts/slack_socket.py" 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$out" | grep -q 'ConnectionError' && ! echo "$out" | grep -q 'Traceback' && ! echo "$out" | grep -q 'FAKE_DETAIL' && ok "수신기 연결 실패: 종료 코드 2·한 줄 로그(예외 타입만)·traceback 없음" || ko "수신기 연결 실패" "rc=$rc $(echo "$out" | head -2 | tr '\n' ' ')"
rm -rf "${SB8C:?}"
grep -q slacksocket "$REPO/install.sh" && ko "install.sh 소켓 언급" "설치기가 slacksocket 을 직접 다룸" || ok "install.sh 에 slacksocket 전용 처리 없음"

# ---- 6i. 의존성 점검(doctor): 형식·누락 감지·시크릿 내용 미출력 ----------------
SB9=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox9.XXXXXX")
mkdir -p "$SB9/.config/lrm-hubs" "$SB9/bin"
echo 'SLACK_BOT_TOKEN=SENTINEL_NOT_PRINTED' > "$SB9/.config/lrm-hubs/slack-bot.env"; chmod 644 "$SB9/.config/lrm-hubs/slack-bot.env"
out=$(HOME="$SB9" bash "$REPO/scripts/doctor.sh" 2>&1)
[ -z "$(echo "$out" | grep -vE '^(OK|MISS|WARN)  |^요약: 필수 누락 [0-9]+, 경고 [0-9]+$')" ] && ok "doctor: 모든 줄이 OK·MISS·WARN·요약 형식" || ko "doctor 형식" "$(echo "$out" | grep -vE '^(OK|MISS|WARN)  |^요약' | head -2 | tr '\n' ' ')"
echo "$out" | grep -q '^MISS  ~/.config/claude-config/values.env — 원인: 파일 없음' && echo "$out" | grep -q '^WARN  ~/.config/lrm-hubs/slack-bot.env — 원인: 권한 644' && ok "doctor: 값 파일 없음은 MISS, 시크릿 권한 644 는 WARN" || ko "doctor 값 파일" ""
! echo "$out" | grep -qE "SENTINEL_NOT_PRINTED|$SB9" && ok "doctor: 시크릿 내용·HOME 절대 경로 미출력" || ko "doctor 개인 값" "출력에 내용 또는 경로"
# jq·claude 만 뺀 PATH: 실제 PATH 의 실행 파일을 링크로 모은 폴더
IFS=: read -ra pdirs <<< "$PATH"
for d in "${pdirs[@]}"; do [ -d "$d" ] || continue; for f in "$d"/*; do
  n=${f##*/}; case "$n" in jq|claude) continue ;; esac
  [ -x "$f" ] && [ ! -e "$SB9/bin/$n" ] && ln -s "$f" "$SB9/bin/$n"
done; done
out=$(PATH="$SB9/bin" HOME="$SB9" bash "$REPO/scripts/doctor.sh" 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$out" | grep -q '^MISS  jq — 원인: 명령 없음(.*) / 조치: brew install jq$' && echo "$out" | grep -q '^MISS  claude — 원인: 명령 없음' && ok "doctor: jq·claude 없으면 원인·조치와 종료 코드 1" || ko "doctor 누락" "rc=$rc"
cp "$REPO/values.env.example" "$SB9/values.env"; chmod 600 "$SB9/values.env"
a=$(CLAUDE_CONFIG_VALUES="$SB9/values.env" HOME="$SB9" bash "$REPO/scripts/doctor.sh" 2>&1 | grep -c '^OK    ~/values.env (권한 600)')
b=$(HOME="$SB9" "$INSTALL" --doctor 2>&1 | head -1)
[ "$a" = 1 ] && [ "$b" = "$(HOME="$SB9" bash "$REPO/scripts/doctor.sh" 2>&1 | head -1)" ] && ok "doctor: CLAUDE_CONFIG_VALUES 반영, install.sh --doctor 가 같은 점검 실행" || ko "doctor 연결" "a=$a"
HOME="$SB9" bash "$REPO/scripts/doctor.sh" --bogus >/dev/null 2>&1; rc=$?
[ "$rc" = 2 ] && ok "doctor: 알 수 없는 인자는 종료 코드 2" || ko "doctor 인자" "rc=$rc"
rm -rf "${SB9:?}"
# 읽기 전용 증명: 빈 HOME 에서 돌려도 HOME 아래에 아무것도 생기지 않음(gh 등 외부 도구의 상태 파일 포함)
SB9B=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox9b.XXXXXX")
HOME="$SB9B" bash "$REPO/scripts/doctor.sh" >/dev/null 2>&1
made=$(find "$SB9B" -mindepth 1 | wc -l | tr -d ' ')
[ "$made" = 0 ] && ok "doctor: 빈 HOME 에서 실행해도 HOME 아래 항목 0개(읽기 전용)" || ko "doctor 읽기 전용" "생성 ${made}개: $(find "$SB9B" -mindepth 1 | sed "s#$SB9B/##" | head -3 | tr '\n' ' ')"
# slack_sdk 확인은 plist 가 쓰는 python3(CLAUDE_CONFIG_PYTHON3)를 -I 로 실행
printf '#!/bin/sh\n[ "$1 $2 $3" = "-I -c import slack_sdk" ] && exit 0\nexit 1\n' > "$SB9B/py-ok"; chmod +x "$SB9B/py-ok"
printf '#!/bin/sh\nexit 1\n' > "$SB9B/py-no"; chmod +x "$SB9B/py-no"
o1=$(CLAUDE_CONFIG_PYTHON3="$SB9B/py-ok" HOME="$SB9B" bash "$REPO/scripts/doctor.sh" 2>&1 | grep 'python3 slack_sdk')
o2=$(CLAUDE_CONFIG_PYTHON3="$SB9B/py-no" HOME="$SB9B" bash "$REPO/scripts/doctor.sh" 2>&1 | grep 'python3 slack_sdk')
echo "$o1" | grep -q '^OK    python3 slack_sdk' && echo "$o2" | grep -q '^WARN  python3 slack_sdk .*install-orca-main.md 2절' && ok "doctor: slack_sdk 를 지정한 python3 -I 로 확인, 실패 조치는 문서 2절" || ko "doctor slack_sdk" "o1=$o1 o2=$o2"
rm -rf "${SB9B:?}"
# --doctor 는 다른 인자와 함께 쓰면 오류(뒤 인자를 조용히 버리지 않음)
SB9C=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox9c.XXXXXX")
rcs=""; leak=0
for args in "--doctor --dry-run" "--dry-run --doctor" "--doctor --check"; do
  o=$(HOME="$SB9C" "$INSTALL" $args 2>&1); rcs="$rcs $?"; echo "$o" | grep -q '^요약' && leak=1
done
[ "$rcs" = " 2 2 2" ] && [ "$leak" = 0 ] && [ -z "$(find "$SB9C" -mindepth 1)" ] && ok "install.sh --doctor 와 다른 인자 조합은 종료 코드 2·점검 미실행·무변경" || ko "--doctor 인자 조합" "rc=$rcs leak=$leak"
rm -rf "${SB9C:?}"

# ---- 6f. 값 파일 공백만 있는 값 ----------------------------------------------
SB6=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox6.XXXXXX")
mkdir -p "$SB6/.config/claude-config"
printf 'OWNER_NAME=a\nPERSON_FULL=b\nPERSON_SHORT=c\nDM_CHANNEL=   \n' > "$SB6/.config/claude-config/values.env"
HOME="$SB6" "$INSTALL" --dry-run >/dev/null 2>&1; rc=$?
[ "$rc" != 0 ] && ok "값이 공백뿐이면 중단" || ko "공백 값" "rc=$rc"
rm -rf "${SB6:?}"

# ---- 6g. 택1 키(CHAT·TRACKER): 빠지면 기본값, 허용값 밖이면 중단 ---------------
SB6G=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox6g.XXXXXX")
mkdir -p "$SB6G/.config/claude-config"
grep -vE '^(CHAT|TRACKER)=' "$SB/.config/claude-config/values.env" > "$SB6G/.config/claude-config/values.env"
HOME="$SB6G" "$INSTALL" --dry-run >/dev/null 2>&1; rc1=$?
printf 'CHAT=teams\n' >> "$SB6G/.config/claude-config/values.env"
out=$(HOME="$SB6G" "$INSTALL" --dry-run 2>&1); rc2=$?
[ "$rc1" = 0 ] && [ "$rc2" != 0 ] && echo "$out" | grep -q 'CHAT=teams 는 허용값' && ok "택1 키: 없으면 기본값, 허용값 밖이면 중단" || ko "택1 키" "rc1=$rc1 rc2=$rc2"
rm -rf "${SB6G:?}"

# ---- 6h. 트래커 표: 처음 한 번 만들고 이후 덮어쓰지 않음 --------------------------
SB6H=$(mktemp -d "${TMPDIR:-/tmp}/cc-sandbox6h.XXXXXX")
mkdir -p "$SB6H/.config/claude-config"; cp "$SB/.config/claude-config/values.env" "$SB6H/.config/claude-config/values.env"
TT="$SB6H/.config/claude-config/trackers.tsv"
HOME="$SB6H" "$INSTALL" --dry-run >/dev/null 2>&1; [ -e "$TT" ] && d=1 || d=0
HOME="$SB6H" "$INSTALL" >/dev/null 2>&1; rc=$?
p=$(stat -f '%Lp' "$TT" 2>/dev/null || stat -c '%a' "$TT")
echo 'my/repo	github' >> "$TT"; HOME="$SB6H" "$INSTALL" >/dev/null 2>&1
[ "$d" = 0 ] && [ "$rc" = 0 ] && [ "$p" = 600 ] && grep -q '^my/repo	github$' "$TT" && cmp -s <(grep -v '^my/repo' "$TT") "$REPO/trackers.example.tsv" \
  && ok "트래커 표: dry-run 무변경·첫 설치 생성(600)·재설치가 사용자 줄 보존" || ko "트래커 표" "d=$d rc=$rc p=$p"
rm -rf "${SB6H:?}"

# ---- 7. 임의 설정 사본 검증(선택) -------------------------------------------
if [ -n "${SETTINGS_SAMPLE:-}" ] && [ -f "$SETTINGS_SAMPLE" ]; then
  sed "s#$REAL_HOME#$SB#g" "$SETTINGS_SAMPLE" > "$SB/.claude/settings.json"; cp "$SB/.claude/settings.json" "$SB/settings.sample"
  "$INSTALL" >/dev/null 2>&1
  merge_checks "사본" "$SB/settings.sample"
  s1=$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1); "$INSTALL" >/dev/null 2>&1
  [ "$s1" = "$(shasum "$SB/.claude/settings.json" | cut -d' ' -f1)" ] && ok "사본 재설치 바이트 동일" || ko "사본 재설치" "달라짐"
fi

# ---- 8. 비밀 패턴·제외 대상 -------------------------------------------------
cd "$REPO" || exit 1
tracked=$(git ls-files; git ls-files --others --exclude-standard)
hits=$(echo "$tracked" | sort -u | while read -r f; do [ -f "$f" ] && grep -InE '(xox[a-z]-[A-Za-z0-9]|ghp_[A-Za-z0-9]{10}|sk-[A-Za-z0-9]{20}|Bearer [A-Za-z0-9]{20}|AKIA[0-9A-Z]{12}|-----BEGIN [A-Z ]*PRIVATE KEY)' "$f" | cut -d: -f1 | sed "s#^#$f:#"; done)
[ -z "$hits" ] && ok "비밀 패턴 일치 0건" || ko "비밀 패턴" "파일:줄 → $(echo "$hits" | head -5 | tr '\n' ' ')"
forbidden=$(echo "$tracked" | grep -E '(\.env$|\.bak|__pycache__|/state/|\.pem$|\.p8$|\.key$|\.keystore$|\.jks$|credentials|slack-(inbox|sent|poll-state)|HANDOFF|decisions\.tsv|skills/synced/)' || true)
[ -z "$forbidden" ] && ok "제외 대상 파일 0개" || ko "제외 대상" "$(echo "$forbidden" | head -5 | tr '\n' ' ')"
abs=$(echo "$tracked" | sort -u | while read -r f; do [ -f "$f" ] && grep -In '/Users/' "$f" | cut -d: -f1 | sed "s#^#$f:#"; done | grep -vE '^(tests/|live-diff.tsv)' || true)
[ -z "$abs" ] && ok "하드코딩 홈 경로 0건(tests·live-diff.tsv 제외)" || ko "하드코딩 경로" "$(echo "$abs" | head -5 | tr '\n' ' ')"

# 실명·Slack ID: 원문이 이 스캔에 걸리지 않도록 문자열을 쪼개 둠. 값은 출력하지 않고 파일:줄만 표시
n1='정''오'; n2='강찬''형'; n3='D0C14''GXPU4F'
pii=$(echo "$tracked" | sort -u | while read -r f; do [ -f "$f" ] && grep -InE "$n1|$n2|$n3|\b[UDCW]0[A-Z0-9]{8,10}\b" "$f" | cut -d: -f1 | sed "s#^#$f:#"; done)
[ -z "$pii" ] && ok "실명·Slack ID·채널 패턴 0건(전 파일)" || ko "실명·ID 패턴" "파일:줄 → $(echo "$pii" | head -5 | tr '\n' ' ')"
# 템플릿의 자리표시는 values.env.example 의 키로만 구성되어야 함
keys=$(grep -vE '^(#|$)' "$REPO/values.env.example" | cut -d= -f1 | sort -u)
used=$(echo "$tracked" | grep '\.tmpl$' | while read -r f; do grep -oE '__[A-Z_]+__' "$f"; done | grep -vx '__HOME__' | sed 's/^__//; s/__$//' | sort -u)
[ -z "$(comm -13 <(echo "$keys") <(echo "$used"))" ] && ok "템플릿 자리표시 ⊆ values.env.example 키" || ko "템플릿 키" "예시에 없는 키 사용"

printf '\n결과: PASS %s, FAIL %s\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
