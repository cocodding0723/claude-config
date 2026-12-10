#!/usr/bin/env bash
# PreToolUse(Bash) guard: block destructive git commands, escalate risky ones to "ask".
# stdin: hook JSON. stdout: permission decision JSON (or nothing = no opinion).
# 공유 브랜치(main/master/live/dev/develop/release/*) 이력 보호. 작업 브랜치 재작성은 허용.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""')
# heredoc 본문·따옴표 안 문구(echo·python 문자열 등)는 명령이 아니므로 지우고 판정. 실패하면 원문 그대로
GUARD_DIR=$(cd "$(dirname "$(perl -MCwd=realpath -e 'print realpath shift' "${BASH_SOURCE[0]}")")" && pwd -P)
raw_cmd=$cmd
stripped=$(printf '%s' "$cmd" | python3 -I "$GUARD_DIR/lib/strip_text.py" 2>/dev/null) && [ -n "$stripped" ] && cmd="$stripped"
cwd=$(printf '%s' "$input" | jq -r '.cwd // ""')

V='("[^"]*"|'"'[^']*'"'|[^[:space:]"'"'"'])+'   # 옵션 값 하나(따옴표 값은 strip 뒤 빈 따옴표로 남음)
GIT='(^|[[:space:];&|("`'"'"'])([^[:space:];&|("`'"'"']*/)?git[[:space:]]+'   # 따옴표·백틱 바로 뒤도 명령 위치(bash -c "git …"), /usr/bin/git 포함. 문구 속 git 은 strip_text.py 가 이미 지움
# 작업판 병합 검증 끄기 금지: AI 명령의 BOARD_VERIFY·BOARD_MERGE_VERIFY 대입(값 무관). 따옴표 속 문구는 strip 뒤라 걸리지 않음
if printf '%s' "$cmd" | grep -Eq '(^|[[:space:];&|(`])(export[[:space:]]+|env[[:space:]]+([^[:space:]]+[[:space:]]+)*)?BOARD(_MERGE)?_VERIFY='; then
  jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"BOARD_VERIFY·BOARD_MERGE_VERIFY 설정 차단됨. 병합 전 검증은 끄지 않음. 검증 실패면 원인을 고치거나 사용자에게 보고."}}'
  exit 0
fi
printf '%s' "$cmd" | grep -Eq "$GIT" || exit 0   # git 명령 아니면 즉시 통과
G="${GIT}((-C|-c|--git-dir|--work-tree|--namespace|--config-env|--exec-path)[[:space:]]+${V}[[:space:]]+|-${V}[[:space:]]+)*"   # 값을 따로 받는 전역 옵션은 값까지 건너뜀
SHARED_RE='^(main|master|live|dev|develop|release/.+)$'          # 공유 브랜치 이력 보호
# 새 브랜치 이름 규칙. 기본 feat/ fix/ hotfix/ release/ + sprint-YYYYMMDD/. 저장소별 확장: git config hooks.branchPrefixes "chore/ docs/" (공백·쉼표 구분)
EXTRA_PREFIX_RE=$(git -C "${cwd:-.}" config --get hooks.branchPrefixes 2>/dev/null | tr ',' ' ' | tr -s ' ' '\n' | sed 's/[][\.*^$(){}+?|]/\\&/g' | sed '/^$/d' | sed 's/$/[^[:space:]]+/' | paste -sd'|' -)
PREFIX_RE="^((feat|feature|fix|hotfix|release)/[^[:space:]]+|sprint-[0-9]{8}/[^[:space:]]+${EXTRA_PREFIX_RE:+|$EXTRA_PREFIX_RE})\$"
WORK_PAT="(feat|feature|fix|hotfix|chore|docs|refactor|test)/[^[:space:]]+|sprint-[0-9]{8}/[^[:space:]]+|worktree-agent-[^[:space:]]+${EXTRA_PREFIX_RE:+|$EXTRA_PREFIX_RE}"   # workspace_pr.WORK_BRANCH + 에이전트 임시 브랜치
WORK_RE="^(${WORK_PAT})\$"   # 작업 브랜치(병합 받아오기 허용 대상)
# 사용자 12-03(direct-merge 거부 6건): 작업 브랜치끼리 병합도 확인 없이 허용. 공유 브랜치 이름은 is_shared 로 따로 제외
WORK_TARGET_RE="^((origin|upstream)/)?(${WORK_PAT})\$"
SYNC_RE='^((origin|upstream)/)?(main|master|dev|develop)$'      # 받아오기 전용 병합 대상(로컬·원격 추적 기준 브랜치)

deny() { jq -cn --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$r}}'; exit 0; }
ask()  { jq -cn --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"ask",permissionDecisionReason:$r}}'; exit 0; }
cur_branch() { [ -n "$cwd" ] && git -C "$cwd" symbolic-ref --short -q HEAD 2>/dev/null; }
# commit·rebase 가 실제로 도는 폴더의 브랜치들(cd·git -C 를 따라감). 못 푸는 조각이 있으면 훅 cwd 의 브랜치도 봄
target_branches() {
  local out line d n=0 miss=0
  out=$(printf '%s' "$raw_cmd" | python3 -I "$GUARD_DIR/lib/push_targets.py" "$cwd" "$1" 2>/dev/null)
  while IFS= read -r line; do
    d=$(printf '%s' "$line" | jq -r '.dir // empty' 2>/dev/null)
    if [ -n "$d" ]; then n=$((n + 1)); git -C "$d" symbolic-ref --short -q HEAD 2>/dev/null; else miss=1; fi
  done <<< "$out"
  if [ "$n" = 0 ] || [ "$miss" = 1 ]; then cur_branch; fi
}
shared_target() { local b; while IFS= read -r b; do is_shared "$b" && { printf '%s' "$b"; return 0; }; done < <(target_branches "$1"); return 1; }
is_shared()  { printf '%s' "$1" | grep -Eq "$SHARED_RE"; }
# 오너 12-10("통과시킨다", 7일 되돌리기 거부 64건 중 54건이 자기 공간): 부모 있는 Orca 하위 작업 공간(workspace_pr.own_space 기준)이
# 작업 브랜치에 있을 때 그 안의 reset --hard·checkout/restore -- .·작업 브랜치 branch -D 만 통과. 메인 저장소·다른 공간·공유 브랜치·폴더 해석 불가는 계속 거부
own_ws() {
  local sub out line d n=0 ref
  for sub in "$@"; do
    out=$(printf '%s' "$raw_cmd" | python3 -I "$GUARD_DIR/lib/push_targets.py" "$cwd" "$sub" 2>/dev/null)
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      d=$(printf '%s' "$line" | jq -r '.dir // empty' 2>/dev/null); [ -n "$d" ] || return 1
      python3 -I "$GUARD_DIR/lib/workspace_pr.py" own "$d" >/dev/null 2>&1 || return 1
      if [ "$sub" = branch ]; then   # 지울 브랜치 이름(첫 위치 인자 + 나머지)이 모두 작업 브랜치여야 함
        while IFS= read -r ref; do
          [ -n "$ref" ] || continue
          { printf '%s' "$ref" | grep -Eq "$WORK_RE" && ! is_shared "$ref"; } || return 1
        done < <(printf '%s' "$line" | jq -r '.remote, (.refs[]?)')
      fi
      n=$((n + 1))
    done <<< "$out"
  done
  [ "$n" -gt 0 ]
}

# ---- 하드 차단 (되돌릴 수 없는 작업) ----
if printf '%s' "$cmd" | sed -E 's/--force-(with-lease|if-includes)(=[^[:space:]]*)?//g' | grep -Eq "${G}(push)[^|;&]*(--force\b|[[:space:]]-f\b|[[:space:]]-[a-zA-Z]*f[a-zA-Z]*\b)"; then
  deny "git push --force 차단됨. 필요하면 --force-with-lease 사용 (승인 필요)."
fi
printf '%s' "$cmd" | grep -Eq "${G}(reset)[^|;&]*--hard"        && ! own_ws reset && deny "git reset --hard 차단됨. 작업 내용이 영구 삭제됩니다. git stash 또는 사용자에게 직접 요청."
printf '%s' "$cmd" | grep -Eq "${G}(clean)[^|;&]*-[a-zA-Z]*[fd]" && deny "git clean -f/-d 차단됨. 추적되지 않은 파일이 영구 삭제됩니다."
printf '%s\n%s' "$cmd" "$raw_cmd" | grep -Eq "${G}(checkout|restore)[^|;&]*[[:space:]]['\"]?(\./?|:/|:\(top\)[^[:space:]]*)['\"]?([[:space:]]|$)" && ! own_ws checkout restore && deny "작업 트리 전체 되돌리기(checkout/restore . 또는 :/) 차단됨. 파일 단위로 지정하거나 사용자에게 요청."
printf '%s' "$cmd" | grep -Eq "${G}(checkout|switch)[^|;&]*[[:space:]](-f|--force|--discard-changes)([[:space:]]|$)" && deny "checkout/switch 강제 전환 차단됨. 미커밋 변경이 사라집니다. 커밋 후 전환하거나 사용자에게 요청."
printf '%s' "$cmd" | grep -Eq "${G}reflog[[:space:]]+(expire|delete)([[:space:]]|$)" && deny "git reflog expire/delete 차단됨. 복구 기록이 사라집니다."
printf '%s' "$cmd" | grep -Eq "${G}(branch)[^|;&]*[[:space:]](-D\b|(-d|--delete)[[:space:]]([^|;&]*[[:space:]])?(-f|--force)([[:space:]]|$)|(-f|--force)[[:space:]]([^|;&]*[[:space:]])?(-d|--delete)([[:space:]]|$)|-(df|fd)([[:space:]]|$))"  && ! own_ws branch && deny "git branch -D 차단됨. 병합 안 된 브랜치가 사라집니다. -d 사용."
# stash drop 은 항목 하나만 지우고 출력된 SHA 로 git stash apply 복구 가능해 허용(7일 거부 30건). clear 는 전부 지워 차단 유지
printf '%s' "$cmd" | grep -Eq "${G}(stash)[^|;&]*clear"    && deny "git stash clear 차단됨. 모든 stash 가 사라짐. 항목별 git stash drop 사용."
printf '%s' "$cmd" | grep -Eq "${G}(filter-branch|filter-repo)([[:space:]]|$)|${G}(update-ref)[^|;&]*[[:space:]]-d([[:space:]]|$)" && deny "히스토리 재작성 명령 차단됨."
printf '%s' "$cmd" | grep -Eq "${G}(push)[^|;&]*(--delete|[[:space:]]-d([[:space:]]|$)|[[:space:]]:[a-zA-Z])" && deny "원격 브랜치 삭제 차단됨."

# ---- 로컬 전용 시험 브랜치(test/local-suite): push·병합 금지. 실제 차단은 pre-push(local_suite_guard.sh), 여기는 실행 전 안내 ----
printf '%s' "$cmd" | grep -Eq "${G}(push|merge|rebase|cherry-pick)[^|;&]*test/local-suite" && deny "test/local-suite 는 로컬 전용 — push·병합·옮기기 금지. 시험은 lrm-verify suite save 로만 저장."

# ---- 로컬 게이트 우회 금지 (게임 저장소, 사용자 11-13 D-LOCALGATE) ----
# push --no-verify(-n 은 dry-run 이라 제외)·-c core.hooksPath·GIT_CONFIG_KEY_n 환경 변수·hooksPath/hooks.localGate 설정 변경을 막음
. "$GUARD_DIR/lib/local_gate_repo.sh"
. "$GUARD_DIR/lib/protected_push.sh"
LG_DENY="로컬 게이트 우회 금지(사용자 11-13 D-LOCALGATE). 게임 저장소 push 는 Tools/ci/local-gate.sh 통과가 필수. 게이트가 실패하면 원인을 고치거나 coordinator 에 보고."
if printf '%s' "$raw_cmd" | grep -Eq '(^|[^[:alnum:]_-])push([^[:alnum:]_-]|$)'; then
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    printf '%s' "$line" | jq -e 'has("err")' >/dev/null 2>&1 && ask "push 대상 확인 불가 — 보호 브랜치면 PR 로"
    printf '%s' "$line" | jq -e '(.refs // []) | any(startswith("+"))' >/dev/null 2>&1 && deny "강제 push('+' 로 시작하는 대상) 차단됨. 필요하면 --force-with-lease 사용 (승인 필요)."
    d=$(printf '%s' "$line" | jq -r '.dir // empty' 2>/dev/null); [ -n "$d" ] && lg_applies "$d" || continue
    # 보호 브랜치 직접 push 금지(게임 저장소). 삭제 push 는 위 규칙이 이미 처리. 사용자의 ! 직접 실행은 훅 밖
    pp=$(pp_check "$line")
    case "$pp" in
      deny*) deny "보호 브랜치는 직접 push 하지 않음 — PR(gh pr create --base ${pp#deny })로 올릴 것";;
      ask*)  ask "push 대상 확인 불가 — 보호 브랜치면 PR 로";;
    esac
    printf '%s' "$line" | jq -e '(.flags // []) | any(test("^--no-v[a-z]*$"))' >/dev/null 2>&1 && deny "$LG_DENY (--no-verify)"
    # -c·환경 변수는 push_targets 가 따옴표를 푼 값으로 검사. 문구 속 글자(commit -m "…")는 push 명령이 아니라 여기 안 옴
    printf '%s' "$line" | jq -e '((.cfg // []) | any(test("^core\\.hookspath";"i"))) or ((.env // []) | any(test("^GIT_CONFIG_(KEY_[0-9]+=core\\.hookspath|PARAMETERS=.*core\\.hookspath)";"i")))' >/dev/null 2>&1 && deny "$LG_DENY (core.hooksPath 변경)"
    printf '%s' "$line" | jq -e '(.cfg // []) | any(test("^hooks\\.localgate=(off|false|0)";"i"))' >/dev/null 2>&1 && deny "$LG_DENY (hooks.localGate=off)"
    # bash -c "…" 안처럼 push_targets 가 못 푸는 곳은 정리본(따옴표 문구 제거, bash -c 내용은 유지)으로 보조 검사
    printf '%s' "$cmd" | grep -Eiq -- '(^|[[:space:]])(-c[[:space:]]*|--config-env[=[:space:]]*)core\.hookspath|GIT_CONFIG_(KEY_[0-9]+=|PARAMETERS=)[^[:space:]]*core\.hookspath' && deny "$LG_DENY (core.hooksPath 변경)"
    printf '%s' "$cmd" | grep -Eiq -- '(^|[[:space:]])-c[[:space:]]*hooks\.localgate=(off|false|0)' && deny "$LG_DENY (hooks.localGate=off)"
  done < <(printf '%s' "$raw_cmd" | python3 -I "$GUARD_DIR/lib/push_targets.py" "$cwd" 2>/dev/null)
fi
if [ -n "$cwd" ] && lg_applies "$cwd" && printf '%s' "$cmd" | grep -Eq "(^|[[:space:];&|(])git[[:space:]]([^|;&]*[[:space:]])?config[[:space:]]"; then
  # 값을 주거나(core.hooksPath <값>) 지우기·추가·편집 옵션이 있을 때만 변경. 'git config core.hooksPath' 처럼 값 없는 조회는 통과
  printf '%s' "$cmd" | grep -Eiq 'core\.hookspath' && ! printf '%s' "$cmd" | grep -Eq -- '--(get|get-all|list|show-origin)\b|[[:space:]]-l\b' \
    && printf '%s' "$cmd" | grep -Eiq -- 'core\.hookspath[[:space:]]+([^[:space:]|;&<>0-9]|[0-9]+[^>0-9[:space:]])|--(unset|unset-all|add|replace-all|edit)\b|[[:space:]]-e\b' \
    && deny "$LG_DENY (core.hooksPath 설정)"
  printf '%s' "$cmd" | grep -Eiq 'hooks\.localgate([[:space:]]+(off|false|0|no)|.*--unset)|--unset[^|;&]*hooks\.localgate' && deny "$LG_DENY (hooks.localGate 끄기)"
fi

# ---- 공유 브랜치 히스토리 보호 (rebase / amend) ----
# "서로 공유하는 브랜치의 커밋 그래프는 함부로 변경하지 않습니다"
if printf '%s' "$cmd" | grep -Eq "${G}(rebase)\b" && ! printf '%s' "$cmd" | grep -Eq "${G}(rebase)[^|;&]*--(continue|abort|skip|quit)\b"; then
  br=$(shared_target rebase) && deny "공유 브랜치 '$br'에서 rebase 차단됨. rebase는 feat/·fix/ 같은 작업 브랜치에서만 합니다 (git checkout <작업브랜치> 후 git rebase develop)."
fi
if printf '%s' "$cmd" | grep -Eq "${G}(commit)[^|;&]*--amend"; then
  br=$(shared_target commit) && deny "공유 브랜치 '$br'에서 commit --amend 차단됨. 공유 브랜치 히스토리는 바꾸지 않습니다. 새 커밋으로 수정하세요."
fi

# ---- merge: 작업 브랜치로 dev·main·열린 기능 통합 브랜치 받아오기는 확인 없이 허용, 그 밖의 병합은 확인 ----
# 사용자 12-02: 작업 브랜치에 dev·main 을 받아오는 병합은 막지 않음. 대상은 로컬 이름·origin/·같은 명령에서 fetch 한 FETCH_HEAD
# merge --abort·--continue·--quit 은 새 이력을 만들지 않아 브랜치와 무관하게 허용
# 공유 브랜치로의 병합 규칙(--no-ff)은 아래에서 그대로 차단. 모든 병합 확인은 이 훅이 맡음(settings 의 git merge ask 규칙 대체)
# 해석은 lib/merge_scope.py(따옴표·리디렉션·cd·-C·'W=리터럴' 변수). $( )·백틱·괄호가 든 명령, 병합 외 쓰기 조각이 섞인 명령은 허용 판정 안 함
MERGE_DIR=""
# 사용자 12-03: 작업 브랜치 위 병합은 옵션 무관 허용(--squash·--signoff 포함). 결과를 조용히 바꾸는 전략(-s·-X)·훅 건너뛰기(--no-verify)만 확인 유지
MERGE_FLAG_RE='^(--(no-)?(edit|ff|commit|stat|log|autostash|quiet|verbose|squash|signoff|progress|rerere-autoupdate)|--ff-only|-m|-q|-v)$'
if printf '%s' "$cmd" | grep -Eq '(^|[[:space:];&|(`])git[[:space:]]([^|;&]*[[:space:]])?merge([[:space:]]|$)' && ! printf '%s' "$cmd" | grep -Eq '[`(]|\$\('; then
  scope=$(printf '%s' "$raw_cmd" | python3 -I "$GUARD_DIR/lib/merge_scope.py" "$cwd" 2>/dev/null)
  if [ "$(printf '%s' "$scope" | jq -r '.ok // false' 2>/dev/null)" = true ] && [ "$(printf '%s' "$scope" | jq -r '.pieces | length' 2>/dev/null)" -ge 1 ] 2>/dev/null; then
    allow=1; why=""; why_ctl=""; why_work=""; why_epic=""
    while IFS= read -r piece; do
      d=$(printf '%s' "$piece" | jq -r '.dir // empty')
      if printf '%s' "$piece" | jq -e '.control' >/dev/null 2>&1; then why_ctl=1; continue; fi
      [ -z "$MERGE_DIR" ] && MERGE_DIR=$d
      if ! printf '%s' "$piece" | jq -e --arg re "$MERGE_FLAG_RE" '(.flags | all(test($re))) and (.targets | length > 0) and (.targets | all(test("'"$SYNC_RE"'")))' >/dev/null 2>&1; then
        # 작업 브랜치 → 작업 브랜치(origin/ 포함) 병합: 폴더를 알아 현재 브랜치가 작업 브랜치일 때만(아래 공통 검사). 공유 브랜치 이름 대상은 제외
        if [ -n "$d" ] && printf '%s' "$piece" | jq -e --arg re "$MERGE_FLAG_RE" --arg w "$WORK_TARGET_RE" --arg s "$SYNC_RE" \
            '(.flags | all(test($re))) and (.targets | length > 0) and (.targets | all(test($s) or (test($w) and (sub("^(origin|upstream)/"; "") | test("^(main|master|live|dev|develop|release/.+)$") | not))))' >/dev/null 2>&1; then
          why_work=1
        else
        # 작업판의 열린 기능 epic 통합 브랜치(label branch:)를 작업 브랜치로 받는 것도 허용(로컬 이름·origin/ 둘 다): board-merge 종료 7(충돌) 해결 경로
        [ -n "${EPIC_BRANCHES+x}" ] || EPIC_BRANCHES=$(cd "${BOARD_DIR:-$HOME/orca/board}" 2>/dev/null && bd list --type epic --limit 0 --json 2>/dev/null \
          | jq -c '[.[] | select(.status != "closed") | (.labels // [])[] | select(startswith("branch:")) | .[7:]]' 2>/dev/null)
        printf '%s' "$piece" | jq -e --arg re "$MERGE_FLAG_RE" --argjson eb "${EPIC_BRANCHES:-[]}" \
          '(.flags | all(test($re))) and (.targets | length > 0) and (.targets | all(sub("^(origin|upstream)/"; "") as $t | $eb | index($t)))' >/dev/null 2>&1 || { allow=0; break; }
        why_epic=1
        fi
      fi
      if [ -n "$d" ]; then
        pb=$(git -C "$d" symbolic-ref --short -q HEAD 2>/dev/null)
        { printf '%s' "$pb" | grep -Eq "$WORK_RE" && ! is_shared "$pb"; } || { allow=0; break; }
        why="작업 브랜치 '$pb'"
      else
        # 작업 디렉터리를 모르는 외부 변수 경로: 대상이 기준 브랜치·열린 통합 브랜치뿐인 로컬 병합이라 허용(dev/main 으로의 push 는 다른 규칙이 막음)
        why="작업 브랜치(경로는 외부 변수)"
      fi
    done < <(printf '%s' "$scope" | jq -c '.pieces[]')
    if [ "$allow" = 1 ]; then
      r="${why:+$why 로 ${why_work:+작업 브랜치·}${why_epic:+기능 통합 브랜치·}기준 브랜치 받아오기}"
      [ -n "$why_ctl" ] && r="${r:+$r, }병합 취소·계속"
      jq -cn --arg r "$r: 확인 없이 허용" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"allow",permissionDecisionReason:$r}}'; exit 0
    fi
  fi
fi

# ---- merge: 열린 기능 epic 통합 브랜치로 들이는 병합은 board-merge 만 ----
# board-merge 는 자기 프로세스 안에서 git merge 를 돌려 이 훅을 거치지 않음 → 세션 명령의 git merge 는 모두 절차 밖(incident direct_merge 130건)
# main·dev 등 공유 브랜치로 들이는 로컬 git merge 는 아래 확인(ask) 유지. gh pr merge 는 pr_guard 가 봇·메인 세션이면 기계 조건 판정, 그 밖 세션 거부
if printf '%s' "$cmd" | grep -Eq "${G}(merge)([[:space:]]|$)" && ! printf '%s' "$cmd" | grep -Eq "${G}(merge)[^|;&]*--(abort|continue|quit)\b"; then
  br=$(cur_branch)
  [ -n "$MERGE_DIR" ] && br=$(git -C "$MERGE_DIR" symbolic-ref --short -q HEAD 2>/dev/null)
  if [ -n "$br" ]; then
    [ -n "${EPIC_BRANCHES+x}" ] || EPIC_BRANCHES=$(cd "${BOARD_DIR:-$HOME/orca/board}" 2>/dev/null && bd list --type epic --limit 0 --json 2>/dev/null \
      | jq -c '[.[] | select(.status != "closed") | (.labels // [])[] | select(startswith("branch:")) | .[7:]]' 2>/dev/null)
    printf '%s' "${EPIC_BRANCHES:-[]}" | jq -e --arg b "$br" 'index($b) != null' >/dev/null 2>&1 \
      && deny "기능 통합 브랜치 '$br' 로의 직접 git merge 차단 — 카드 브랜치는 board-merge 로만 들임(범위·증거 검사와 카드 완료를 함께 함)."
  fi
fi

# ---- merge: 공유 브랜치로 병합할 때는 --no-ff (merge commit 남기기) ----
if printf '%s' "$cmd" | grep -Eq "${G}(merge)[[:space:]]" && ! printf '%s' "$cmd" | grep -Eq "${G}(merge)[^|;&]*(--no-ff|--ff-only|--squash|--abort|--continue|--quit)\b"; then
  br=$(cur_branch)
  [ -n "$MERGE_DIR" ] && br=$(git -C "$MERGE_DIR" symbolic-ref --short -q HEAD 2>/dev/null)
  if is_shared "$br" && [ "$(git -C "${MERGE_DIR:-$cwd}" config --get merge.ff 2>/dev/null)" != false ]; then
    deny "'$br'로 병합할 때는 git merge --no-ff <브랜치> 를 사용합니다 (merge commit으로 병합 이력 보존). 이 저장소는 merge.ff=false 설정이 없습니다."
  fi
fi

# ---- 새 브랜치 이름 규칙: feat/ fix/ hotfix/ release/ sprint-YYYYMMDD/ (+ hooks.branchPrefixes) ----
newbr=$(printf '%s' "$cmd" | grep -Eo "${G}(checkout[[:space:]]+-b|switch[[:space:]]+-c|worktree[[:space:]]+add[^|;&]*[[:space:]]-b)[[:space:]]+[^[:space:]|;&]+" | head -1 | awk '{print $NF}')
# 에이전트 기본 경로(.claude/worktrees/)의 worktree-agent-* 브랜치는 하네스 규칙 이름이라 통과
printf '%s' "$cmd" | grep -Eq "${G}worktree[[:space:]]+add[^|;&]*\.claude/worktrees/" && case "$newbr" in worktree-agent-*) newbr="" ;; esac
[ -z "$newbr" ] && newbr=$(printf '%s' "$cmd" | grep -Eo "${G}branch[[:space:]]+[^-[:space:]|;&][^[:space:]|;&]*" | head -1 | awk '{print $NF}')   # git branch NAME
if [ -n "$newbr" ] && ! printf '%s' "$newbr" | grep -Eq "$PREFIX_RE|$SHARED_RE"; then
  ask "새 브랜치 이름 '$newbr' 이 규칙(feat/… fix/… hotfix/… release/… sprint-YYYYMMDD/…, 저장소별 확장은 git config hooks.branchPrefixes)에 맞지 않습니다. 이대로 만들까요?"
fi

# ---- ask 승격 ----
printf '%s' "$cmd" | grep -Eq '(^|[[:space:];&|(`])git[[:space:]]([^|;&]*[[:space:]])?merge([[:space:]]|$)' && ask "git merge 확인 필요 (작업 브랜치로 dev·main·다른 작업 브랜치·열린 기능 epic 통합 브랜치 받아오기와 merge --abort·--continue 만 확인 없이 허용됩니다)."
printf '%s' "$cmd" | grep -Eq -- '--force-with-lease' && ask "force-with-lease push — 원격 히스토리가 바뀝니다. 확인 필요."
printf '%s' "$cmd" | grep -Eq "${G}(commit)[^|;&]*(--no-verify|[[:space:]]-[aeqsv]*n[aeqsvm]*([[:space:]]|$))" && ask "--no-verify는 pre-commit 훅을 건너뜁니다. 확인 필요."
printf '%s' "$cmd" | grep -Eq "${G}(pull)\b" && ! printf '%s' "$cmd" | grep -Eq "${G}(pull)[^|;&]*--rebase" \
  && [ "$(git -C "${cwd:-.}" config --get pull.rebase 2>/dev/null)" != true ] \
  && ask "git pull 은 --rebase 로 합니다 (선형 히스토리 유지). 이 저장소는 pull.rebase=true 설정이 없습니다. 그래도 진행할까요?"

# 공유 개발 브랜치 직접 커밋은 별도 확인.
if printf '%s' "$cmd" | grep -Eq "${G}(commit)\b" && [ -n "$cwd" ]; then
  while IFS= read -r br; do
    case "$br" in main|master|live|dev|develop)
      ask "현재 브랜치가 '$br' 입니다. 직접 커밋해도 될까요? (보통은 feat/ 또는 fix/ 브랜치를 먼저 만듭니다)";;
    esac
  done < <(target_branches commit)
fi
exit 0
