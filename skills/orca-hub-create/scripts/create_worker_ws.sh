#!/usr/bin/env bash
# 허브 하위 워커용 워크스페이스 생성(기본 sparse·detached). 출력: 경로 한 줄(--json 이면 path·branch·displayName·parent JSON 한 줄)
# --card <작업판 카드 id>: 그 카드의 Slack 스레드를 열도록 hub_report 에 "시작" 한 줄을 예약(스레드 개설·카드 등록은 report_sender 가 함). 예약 실패는 경고만 하고 생성은 유지.
# 종료 코드: 0 생성(부모 연결 확인됨), 1 부모 허브 연결 실패(폴더는 남음, stderr 에 수동 명령), 2 인자 오류, 3 같은 이름 폴더가 이미 있음(덮어쓰지 않음), 4 정리 뒤에도 하위 작업 공간이 상한 이상이라 생성 거부(폴더 안 만듦)
# 허브는 출력(경로·JSON)을 그대로 쓴다. 'LRM-507-*' 같은 폴더를 추측해 고르면 다른 허브의 작업 공간을 고를 수 있음.
set -euo pipefail
HUB="" NAME="" PATHS="" BRANCH="" FULL=0 BASE="origin/dev" JSON=0 CARD=""
while [ $# -gt 0 ]; do case "$1" in
  --hub) HUB="$2"; shift 2;; --name) NAME="$2"; shift 2;; --paths) PATHS="$2"; shift 2;;
  --branch) BRANCH="$2"; shift 2;; --card) CARD="$2"; shift 2;; --base) BASE="$2"; shift 2;; --full) FULL=1; shift;; --json) JSON=1; shift;;
  *) echo "알 수 없는 인자: $1" >&2; exit 2;; esac; done
: "${HUB:?--hub 필요}" "${NAME:?--name 필요}"
# 저장소·작업 공간 묶음은 허브 작업 공간에서 추론(REPO·WS_ROOT 가 있으면 그 값). 기본 저장소로 떨어지면 다른 게임 저장소에 브랜치가 생김
if [ -z "${REPO:-}" ]; then
  common=$(git -C "$HUB" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common=""
  [ -n "$common" ] || { echo "허브 $HUB 에서 git 저장소를 못 찾음 — --hub 에 허브 작업 공간 경로를 넘기거나 REPO=<게임 저장소> 지정" >&2; exit 2; }
  REPO=$(dirname "$common")
fi
WS_ROOT="${WS_ROOT:-$(dirname "$HUB")}"
# 허브당 하위 작업 공간 상한(설정은 이 블록 한 곳). 넘으면 그 허브 하위만 ws_gc 로 1회 정리하고, 그래도 넘으면 기록 뒤 생성 거부(종료 4). 하위 수 조회 실패(빈 값)는 판정 불가라 경고만 하고 생성 계속 — Orca 일시 오류로 작업이 멈추는 것을 피함
CFG_HUB_MAX="${LRM_HUB_MAX_CHILDREN:-20}"
CFG_WS_GC="${LRM_WS_GC:-$HOME/.config/lrm-hubs/ws_gc.sh}"
CFG_GC_TIMEOUT="${LRM_HUB_GC_TIMEOUT:-60}"   # 상한 정리에 줄 제한 시간(초). 넘기면 정리를 끊고 다시 세어 판정함
CFG_GC_GRACE="${LRM_HUB_GC_GRACE:-5}"        # 시간 초과 때 TERM 뒤 KILL 까지 유예(초)
CFG_HUB_REPORT="${LRM_HUB_REPORT:-$HOME/.config/lrm-hubs/hub_report.py}"
CFG_REG_WAIT="${LRM_WS_REG_WAIT:-30}"          # 새 작업 공간이 Orca 에 등록·부모 연결되길 기다리는 최대 시간(초)
CFG_REG_INTERVAL="${LRM_WS_REG_INTERVAL:-1.5}"  # 재시도 간격(초)
count_kids() { # 허브 경로 → 등록된 하위 수. 조회 실패 시 빈 값
  orca worktree list --limit 1000 --json 2>/dev/null | jq -r --arg h "$1" \
    '[.result.worktrees[].id] as $ids | [.result.worktrees[] | select(.path == $h) | (.childWorktreeIds // []) | map(select(. as $c | $ids | index($c))) | length][0] // empty' 2>/dev/null || true
}
kids=$(count_kids "$HUB")
[ -n "$kids" ] || echo "⚠️ 하위 작업 공간 수 조회 실패 — 상한 판정 없이 생성 계속" >&2
if [ -n "$kids" ] && [ "$kids" -ge "$CFG_HUB_MAX" ]; then
  echo "하위 작업 공간 ${kids}개(상한 ${CFG_HUB_MAX}) — 이 허브 하위만 정리 1회 실행" >&2
  gc_rc=0
  # 제한 시간 안에 못 끝나면 정리기와 그 자식 프로세스 그룹 전체를 종료(TERM 뒤 그룹이 비지 않고 유예가 지나면 KILL). TERM 을 무시하는 자식도 남기지 않음. 정리 실패·시간 초과여도 정리 뒤 수를 다시 세어 판정
  python3 -c 'import os, signal, subprocess, sys, time
timeout, grace = float(sys.argv[1]), float(sys.argv[2])
p = subprocess.Popen(sys.argv[3:], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
pg = p.pid  # start_new_session: 정리기와 자식이 한 프로세스 그룹
def alive():
    try:
        os.killpg(pg, 0)
        return True
    except (ProcessLookupError, PermissionError):  # macOS 는 좀비만 남은 그룹에 EPERM 을 돌려줌
        return False
rc = 0
try:
    rc = p.wait(timeout)
except subprocess.TimeoutExpired:
    rc = 124
p.poll()  # 종료한 직계 자식을 거둬 좀비로 남지 않게 함
if alive():  # 시간 초과거나 자식이 남은 경우: TERM 뒤 그룹이 비길 기다리고, 유예가 지나도 남으면 그룹 전체 KILL
    os.killpg(pg, signal.SIGTERM)
    end = time.time() + grace
    while alive() and time.time() < end:
        p.poll()
        time.sleep(0.1)
    if alive():
        os.killpg(pg, signal.SIGKILL)
sys.exit(rc)' "$CFG_GC_TIMEOUT" "$CFG_GC_GRACE" bash "$CFG_WS_GC" --parent "$HUB" --apply --quiet --no-slack || gc_rc=$?
  if [ "$gc_rc" = 124 ]; then echo "⚠️ 정리기가 ${CFG_GC_TIMEOUT}초 안에 끝나지 않아 중단(~/orca/archive/ws_gc.log 확인)" >&2
  elif [ "$gc_rc" != 0 ]; then echo "⚠️ 정리기 실행 실패(종료 ${gc_rc}) — ~/orca/archive/ws_gc.log 확인" >&2; fi
  kids=$(count_kids "$HUB")
  if [ -n "$kids" ] && [ "$kids" -ge "$CFG_HUB_MAX" ]; then
    echo "하위 작업 공간 ${kids}개(상한 ${CFG_HUB_MAX}) — 정리 뒤에도 초과해 생성을 거부함. 끝난 워커를 반납: release_ws.sh --dispatch <id> (정리 기록: ~/orca/archive/ws_gc.log)" >&2
    hub_slug="$(basename "$HUB")"; hub_slug="${hub_slug#coord-}"; hub_slug="${hub_slug%-hub}"
    python3 "$CFG_HUB_REPORT" add --hub "$hub_slug" --task 없음 --kind block --text "하위 작업 공간 ${kids}개, 남길 것만으로 ${CFG_HUB_MAX}개 초과" >/dev/null 2>&1 || echo "⚠️ 허브 보고 기록 실패" >&2
    exit 4
  fi
fi
# 폴더 이름: 한글 유지. NFC 로 통일(macOS 파일명·붙여넣기는 NFD 라 같은 이름이 다른 폴더가 되는 것 방지), 잘린 UTF-8 은 버림,
# 공백·/·\·[]·:*?"<>| 는 -, 연속 - 는 하나로, 앞뒤 -·. 제거. tr·sed 는 잘린 UTF-8 에서 "illegal byte sequence" 로 실패해 쓰지 않음
DIR_NAME="$(python3 -c 'import re, sys, unicodedata
raw = sys.argv[1].encode("utf-8", "surrogateescape").decode("utf-8", "ignore")
s = re.sub(r"[\s/\\\[\]:*?\"<>|]+", "-", unicodedata.normalize("NFC", raw))
print(re.sub(r"-+", "-", s).strip("-."), end="")' "${BRANCH:-$NAME}")"
[ -n "$DIR_NAME" ] || { echo "이름에서 폴더 이름을 만들 수 없음: '${BRANCH:-$NAME}' — 글자·숫자가 든 --name 을 지정" >&2; exit 2; }
P="$WS_ROOT/$DIR_NAME"
# 같은 이름 폴더가 있거나 Orca 에 같은 경로가 등록돼 있으면 덮어쓰지 않고 거부(APFS 는 대소문자·NFC/NFD 를 같은 이름으로 봄)
if [ -e "$P" ] || [ -n "$(orca worktree list --limit 1000 --json 2>/dev/null | jq -r --arg p "$P" '.result.worktrees[]? | select(.path == $p) | .path' 2>/dev/null || true)" ]; then
  echo "이미 있는 작업 공간: $P — 덮어쓰지 않음. 다른 --name·--branch 를 쓰거나 기존 작업 공간을 재사용할 것" >&2; exit 3
fi
git -C "$REPO" fetch -q origin 2>/dev/null || git -C "$REPO" -c credential.helper= -c credential.helper="!gh auth git-credential" fetch -q "$(git -C "$REPO" remote get-url origin 2>/dev/null | sed -E 's#^git@github\.com:#https://github.com/#')" "+refs/heads/*:refs/remotes/origin/*" || echo "⚠️ fetch 실패 — 로컬 origin/* 기준으로 계속" >&2
if [ -n "$BRANCH" ]; then ARGS=(-b "$BRANCH"); else ARGS=(--detach); fi
if [ "$FULL" = 1 ]; then
  git -C "$REPO" worktree add -q "${ARGS[@]}" "$P" "$BASE"
else
  : "${PATHS:?sparse 는 --paths 필요}"
  GIT_LFS_SKIP_SMUDGE=1 git -C "$REPO" worktree add -q --no-checkout "${ARGS[@]}" "$P" "$BASE"
  # shellcheck disable=SC2086
  git -C "$P" sparse-checkout set --no-cone $PATHS
  GIT_LFS_SKIP_SMUDGE=1 git -C "$P" checkout -q
fi
# git worktree add 직후엔 Orca 가 새 작업 공간을 아직 등록하지 않아 set 이 실패할 수 있음(11-13 실측). 등록·부모 반영을 확인할 때까지 재시도하고, 끝내 실패하면 부모 없이 끝내지 않고 종료 1
link_parent() { # 등록돼 있으면 set 실행. 성공 기준은 show 가 돌려준 부모 id 가 허브 경로로 끝나는 것
  local out
  out=$(orca worktree show --worktree "path:$P" --json 2>/dev/null) && echo "$out" | jq -e '.ok' >/dev/null 2>&1 || return 1
  orca worktree set --worktree "path:$P" --display-name "$NAME" --parent-worktree "path:$HUB" --json >/dev/null 2>&1 || return 1
  out=$(orca worktree show --worktree "path:$P" --json 2>/dev/null) || return 1
  PARENT_OK=$(echo "$out" | jq -r --arg h "::$HUB" '(.result.worktree.parentWorktreeId // "") | select(endswith($h)) | sub("^.*::"; "")' 2>/dev/null) && [ -n "$PARENT_OK" ]
}
PARENT_OK=""
deadline=$((SECONDS + CFG_REG_WAIT))
until link_parent; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "부모 허브 연결 실패: ${CFG_REG_WAIT}초 안에 Orca 가 $P 를 등록·연결하지 않음. 작업 공간 폴더는 만들어졌음 — Orca 실행 여부(orca status) 확인 뒤 수동 연결: orca worktree set --worktree path:$P --display-name '$NAME' --parent-worktree path:$HUB" >&2
    exit 1
  fi
  sleep "$CFG_REG_INTERVAL"
done
# 메인 체크아웃 메모리 공유(경로별 메모리라 워커가 못 보는 문제). 개별 메모리가 있으면 보존. 실패는 경고만
CFG_MEM_LINK="${LRM_MEM_LINK:-$HOME/.config/lrm-hubs/mem_link.sh}"
if [ -x "$CFG_MEM_LINK" ]; then
  REPO="$REPO" bash "$CFG_MEM_LINK" link --ws "$P" --repo "$REPO" >/dev/null 2>&1 || echo "⚠️ 메모리 연결 생략 — $CFG_MEM_LINK link --ws $P 로 판정 확인" >&2
fi
# 카드의 Slack 스레드 시작 예약. 허브 이름은 허브 폴더 coord-<slug>-hub 에서 따옴
if [ -n "$CARD" ]; then
  start_slug="$(basename "$HUB")"; start_slug="${start_slug#coord-}"; start_slug="${start_slug%-hub}"
  python3 "$CFG_HUB_REPORT" add --hub "$start_slug" --task 없음 --kind info --card "$CARD" --ws "$P" \
    --text "작업 공간 시작: \`${NAME//\`/}\`${BRANCH:+ (브랜치 \`$BRANCH\`)}" >/dev/null 2>&1 || echo "⚠️ 카드 $CARD 의 Slack 스레드 시작 예약 실패 — hub_report.py add --card $CARD --ws $P 로 직접 기록" >&2
fi
# Accelerator 기동 확인(경고만, 실패로 치지 않음). 켜져 있으면 unity-run 배치 임포트가 캐시를 씀
nc -z -G 1 127.0.0.1 10080 >/dev/null 2>&1 || echo "참고: Unity Accelerator(127.0.0.1:10080) 미응답 — 캐시 없이 임포트됨. 켜기: colima start accel && docker start unity-accelerator" >&2
if [ "$JSON" = 1 ]; then
  jq -nc --arg path "$P" --arg branch "$BRANCH" --arg displayName "$NAME" --arg parent "$PARENT_OK" \
    '{path:$path, branch:(if $branch == "" then null else $branch end), displayName:$displayName, parent:$parent}'
else
  echo "$P"
fi

# 허브·워커는 기억 플러그인 끔(메모리 절약, 11-05). 메인 체크아웃만 켬
# 워커 deny 규칙. 채팅 토큰 파일 Read 는 모든 저장소 공통. 채팅 알림 스크립트·토큰 파일 Bash 차단은 게임 저장소만(claude-config 워커는 slack_notify.sh 로 보고함, 11-13 D-CFGAPPLY)
CFG_CONFIG_REPO="${LRM_CONFIG_REPO_NAME:-claude-config}"
DENY_BASH=1; [ "$(basename "$REPO")" = "$CFG_CONFIG_REPO" ] && DENY_BASH=0
mkdir -p "$P/.claude" && python3 -c 'import json,os,sys
f, home, deny_bash = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
d = json.load(open(f)) if os.path.exists(f) else {}
d.setdefault("enabledPlugins", {})["openviking-memory@openviking"] = False
dn = d.setdefault("permissions", {}).setdefault("deny", [])
tokens = ["slack-bot.env", "discord-bot.env"]  # 채팅 봇 토큰 파일(Slack·Discord)
rules = ["Read(/%s/.config/lrm-hubs/%s)" % (home, t) for t in tokens]
if deny_bash:
    rules += ["Bash(*%s*)" % t for t in tokens] + ["Bash(*slack_notify.sh*)", "Bash(*discord_notify.py*)"]
dn.extend(r for r in rules if r not in dn)
json.dump(d, open(f, "w"), indent=2)' "$P/.claude/settings.local.json" "$HOME" "$DENY_BASH"
