#!/bin/bash
# 쓰임이 끝난 Orca 워크스페이스 자동 정리기. 기본은 --dry-run(후보·건너뜀 이유만 기록), 실삭제는 --apply 로만.
# 판정·절차·되돌리기는 ~/.config/lrm-hubs/docs/ws-gc.md(원본 hubs/docs/ws-gc.md).
set -uo pipefail
. "$(dirname "$0")/lib/py.sh"  # PY = 3.10 이상 python3 (launchd 짧은 PATH 의 3.9 방지)
. "$(dirname "$0")/lib/closed_hubs.sh"
# launchd 의 짧은 PATH 에서도 orca·gh·jq 를 찾도록 뒤에 덧붙임(앞의 PATH 가 우선: 시험의 가짜 명령)
export PATH="$PATH:/Applications/Orca.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin"

# ── 설정(값은 이 블록 한 곳. WS_GC_* 환경 변수나 옵션으로 덮어씀) ─────────────────────────────
CFG_ROOT="${WS_GC_ROOT:-$HOME/orca/workspaces}"          # <저장소>/<워크스페이스>/ 두 단계 아래가 대상
CFG_ARCHIVE="${WS_GC_ARCHIVE:-$HOME/orca/archive}"       # 결과물 보관·로그·잠금 위치
CFG_LOG="${WS_GC_LOG:-$CFG_ARCHIVE/ws_gc.log}"
CFG_MIN_IDLE_DAYS="${WS_GC_MIN_IDLE_DAYS:-2}"            # 마지막 활동 후 이 일수 이상 지나야 후보
CFG_FRESH_GRACE_MIN="${WS_GC_FRESH_GRACE_MIN:-60}"       # 브랜치가 남는 깨끗한 곳은 일수 대신 이 분만 지나면 후보(막 만든 빈 공간 보호)
CFG_HUB_PREFIX="coord-"
CFG_CLOSED_HUBS="${LRM_CLOSED_HUBS:-$HOME/.config/lrm-hubs/closed_hubs.txt}"
CFG_HUB_REOPEN_GRACE_MIN="${WS_GC_HUB_REOPEN_GRACE_MIN:-10}"  # Orca 종료 반영 지연을 재개 활동으로 오인하지 않도록 유예함.
CFG_GAME_REPO_DIR="${WS_GC_GAME_REPO:-LoveRevolutionMaker}"  # 부모 자동 연결 대상 저장소 폴더(<root>/ 바로 아래)
CFG_TICKET_RE='LRM-[0-9]+'                               # 같은 티켓 판정에 쓰는 이름·브랜치·폴더 패턴
CFG_PROTECTED_BRANCHES="main master develop dev"         # 이 브랜치(와 release/*)가 붙은 곳은 PR 이력이 있어도 제외
# Unity 재임포트 부산물: 미커밋 0 으로 치는 경로. .meta 와 TMP 폰트 아틀라스 파일만(폴더 이름만으로는 부산물이 아님)
CFG_NOISE_RE='(\.meta$)|(SDF[^/]*\.asset$)|(^[^/]+\.slnx$)'  # 루트 .slnx 는 Unity·IDE 가 만드는 솔루션 파일
# 사운드 라이선스 파일은 줄바꿈 변경뿐일 때만 부산물로 침(role-config 의 LICENSE.txt 예외)
CFG_LICENSE_RE='^Assets/(.*/)?Sound/.*\.LICENSE\.txt$'
# Unity·Firebase 리졸버가 열 때 다시 쓰는 추적 파일. 경로만으로는 부산물이 아님: 바뀐 줄이 전부 regen_line_re 의 해당 줄 형식일 때만 부산물(되돌린 뒤 삭제)
CFG_REGEN_RE='^(Assets/Plugins/Android/AndroidManifest\.xml|Assets/Plugins/Android/FirebaseApp\.androidlib/res/values/google-services\.xml|Assets/Plugins/Easy Save 3/Resources/ES3/ES3Defaults\.asset|Assets/Editor/SpineSettings\.asset|ProjectSettings/ProjectSettings\.asset)$|\.meta$'
# ── 결과물 허용 목록: 추적 안 되는(미추적·gitignore) 파일이 여기에 들 때만 보관 뒤 삭제. 목록 밖은 전부 "미확인"이라 작업 공간을 보존 ──
CFG_OUTPUT_DIRS_RE='^(docs/out|evidence|TestResults|Recordings)/|/TestResults/'   # 결과물 폴더(대소문자 구분). Recordings 는 Unity Recorder 녹화
CFG_OUTPUT_ROOT_RE='^[^/]+\.(html|md|png|jpe?g|gif|mp4|txt|log)$'       # 작업 공간 루트의 결과물 파일(확장자 대소문자 무시)
# 게임 소스 폴더 아래는 허용 목록과 겹쳐도 항상 보존(새 에셋·코드일 수 있음)
CFG_SOURCE_DIR_RE='^(Assets|Packages|ProjectSettings)/'
# 소스 폴더 예외: 테이블 코드 생성기가 만드는 gitignore .meta(원본 .g.cs 도 생성물)·Google 버전 핸들러 설정(GvhProjectSettings.xml, 리졸버가 다시 씀).
# gitignore 파일이고 이 경로일 때만 캐시, 같은 폴더의 .g.cs·미추적·추적 수정은 보존
CFG_GENERATED_META_RE='^Assets/Game/Data/Table/Generated/[^/]+\.g\.cs\.meta$|^ProjectSettings/GvhProjectSettings\.xml$'
# 다시 만들어지는 gitignore 캐시 후보(폴더는 끝에 /). 폴더 이름만으로 캐시라고 단정하지 않음: 아래 CFG_CACHE_GENERATED_RE 밖 파일이 안에 있으면 보존
# Flutter 생성물(android/.gradle·android/app/build·android/app/.cxx(CMake)·build·ios/Flutter/ephemeral·ios/Pods 와 매번 다시 쓰는 설정 4종)·Unity BurstCache 는 폴더째 접어 펼치지 않음(속도)
CFG_CACHE_RE='^(Library|Temp|obj|Logs|UserSettings|\.vs|\.idea|node_modules)/$|(^|/)(\.dart_tool|node_modules|__pycache__)/$|^[^/]+\.(csproj|sln)$|^\.flutter-plugins(-dependencies)?$|^\.claude/settings\.local\.json$|^\.DS_Store$|^Library/BurstCache/$|^(android/\.gradle|android/app/build|android/app/\.cxx|android/build|build|ios/Flutter/ephemeral|ios/Pods|ios/\.symlinks|macos/Flutter/ephemeral|(windows|linux)/flutter/ephemeral)/$|^android/local\.properties$|^ios/Flutter/(Generated\.xcconfig|flutter_export_environment\.sh|Flutter\.podspec)$'
# 캐시 폴더 안에서 "지워도 되는 것" 목록(도구가 다시 만드는 하위 경로). 캐시 폴더 안의 파일은 이 목록에 든 것만 버리고,
# 목록 밖은 확장자와 상관없이 전부 미확인으로 보존함(.kt·.mp4 같은 목록에 없는 파일도 보존)
CFG_CACHE_GENERATED_RE='^(Library/(PackageManager|PackageCache|Artifacts|Bee|ScriptAssemblies|ShaderCache|StateCache|BuildCache|PlayerDataCache|APIUpdater|Search|SourceAssetDB|BuildProfiles|BurstCache)/|android/\.gradle/|android/app/build/|android/app/\.cxx/|android/build/|build/|ios/Flutter/ephemeral/|macos/Flutter/ephemeral/|(windows|linux)/flutter/ephemeral/|ios/Pods/|ios/\.symlinks/|android/local\.properties$|ios/Flutter/(Generated\.xcconfig|flutter_export_environment\.sh|Flutter\.podspec)$|(.*/)?node_modules/|(.*/)?__pycache__/|(.*/)?\.dart_tool/|Temp/|Logs/|\.vs/|obj/(Debug|Release)/)|^Library/([^/.]+|[^/]+\.(asset|json|meta|txt|log))$|^obj/(project\.assets\.json|[^/]+\.nuget\.[^/]+)$'
# Unity 프로젝트(ProjectSettings/ProjectVersion.txt 있음)에서만: 에디터·IDE 가 다시 만드는 gitignore 폴더·솔루션 파일은 폴더째 캐시(보관 없이 삭제).
# 12-02 실측: hotreload 솔루션 csproj 73개·.vscode·UserSettings 가 "미확인"으로 세져 병합된 곳 27곳이 dirty 로 남음. Assets 아래 gitignore 설정 파일(인증 설정 등)은 여기 없으므로 계속 보관
# 12-14: .utmp(Unity 임시 폴더)만 남은 병합된 곳이 dirty 로 남아 추가. gitignore 일 때만 해당(미추적·추적 수정은 보존)
CFG_UNITY_CACHE_RE='^(Library|Temp|Logs|UserSettings|obj|\.vscode|\.claude|\.utmp)/|^[^/]+\.(csproj|sln|slnx)$'
# lrm-verify 작업 폴더(.lrm-local). 빌드 폴더(build/·<이름>-build/)의 산출물은 보관 없이 버림. 목록 밖 파일(손으로 쓴 소스)·verify/ 녹화는 보존
CFG_LRM_BUILD_RE='^\.lrm-local/([^/]+-)?build/((bin|obj)/|[^/]+\.(csproj|trx)$)|^\.lrm-local/suite\.index$'
# 꺼낸 시험 사본(.lrm-local/suite/)은 내용이 아래 로컬 전용 브랜치 이력에 있을 때만 작업물이 아님(브랜치는 작업 공간을 지워도 남음). 이름은 tools/lrm-verify 의 suite_branch
CFG_LRM_SUITE_BRANCH="${WS_GC_SUITE_BRANCH:-test/local-suite}"
CFG_INBOX="${WS_GC_INBOX:-$HOME/.config/lrm-hubs/hub-inbox}"  # 허브별 보관 색인(<허브 slug>.tsv). 허브 폴더 coord-<slug>-hub 에서 slug 를 뗌
CFG_KEEP_CODE_LOG_MAX=5                                  # 보존 근거로 로그·JSON 에 남길 경로 수
CFG_RM_DIRTY_RE='modified or untracked|contain(s|ing) submodules|uncommitted|dirty'  # orca rm 거부 문구 중 미커밋 변경 계열만 force 허용(잠금·사용 중 등은 제외)
# Orca 실측 거부 문구: "Failed to delete worktree at <경로>. M Assets/…" (마침표 뒤 git status 짧은 형식 'XY 경로'). 대소문자 구분(소문자 문장 오인 방지)
CFG_RM_DIRTY_STATUS_RE='\.[[:space:]]+[ MADRCTU?!]{1,2}[[:space:]]+[^[:space:]]'
CFG_NOISE_LOG_MAX=20                                     # 부산물 근거로 로그에 남길 경로 수
CFG_LOG_MAX_BYTES=2097152                                # 로그가 이 크기를 넘으면 .1 로 돌림
CFG_MAX_PAGES="${WS_GC_MAX_PAGES:-200}"                  # worker-list 쪽 수 상한(쪽당 100). 12-07 워커 기록 5200건 넘어 50쪽 상한에 걸려 중단됨
CFG_NOTIFY="${WS_GC_NOTIFY:-$HOME/.config/lrm-hubs/slack_notify.sh}"
CFG_SLACK_TAG="ws-gc"
CFG_PLACE_LOCK_WAIT=900                                  # 같은 곳을 다른 실행이 처리 중일 때 기다리는 최대 초(넘으면 건너뜀)
# PR 닫힘 즉시 정리: 브랜치 PR 이 전부 병합·닫힘이고 HEAD 가 그 PR 마지막 커밋 안이면 활동 일수를 기다리지 않고 미커밋까지 보관 뒤 삭제
CFG_PR_DONE_GRACE_MIN="${WS_GC_PR_DONE_GRACE_MIN:-10}"   # 마지막 활동 후 이 분은 기다림(막 띄운 워커의 빈 공간·병합 직후 정리 중인 곳 보호)
CFG_PR_DONE_MAX_MB="${WS_GC_PR_DONE_MAX_MB:-2048}"        # 보관할 미커밋이 이보다 크면 건너뜀(archive_big). 디스크 보호
CFG_MERGED_LIVE="${WS_GC_MERGED_LIVE:-1}"                 # 1: PR 이 전부 병합된 곳은 창이 붙어 있어도 정리(창을 닫고 지움). 0: 창이 붙은 곳은 항상 건너뜀
CFG_MERGED_LIVE_IDLE_MIN="${WS_GC_MERGED_LIVE_IDLE_MIN:-30}"  # 창이 붙은 곳은 마지막 활동 후 이 분이 지나야 대상(쓰고 있는 창 보호)
CFG_MARK_MIN="${WS_GC_MARK_MIN:-25}"                       # 수거 방식: 표시한 뒤 이 분이 지난 회차에 치움(주기 30분이면 한 회차 뒤)
CFG_MARKS="${WS_GC_MARKS:-$CFG_ARCHIVE/ws_gc.marks}"       # 표시 기록(경로<TAB>표시 시각). 표시 뒤 활동이 생기면 지움
CFG_MERGE_BASES="${WS_GC_MERGE_BASES:-main origin/main master origin/master}"  # PR 없이 로컬 병합했는지 볼 기준 브랜치(앞에서부터)
# PR 없는 카드 브랜치(board-merge 로 통합 브랜치에 병합 → 통합 브랜치 PR 로 dev 에 들어감)의 병합 판정 기준 원격 ref. HEAD 가 이 중 하나의 조상이면 병합됨
CFG_MERGED_REFS="${WS_GC_MERGED_REFS:-origin/dev origin/main origin/master}"
# Orca 밖 수동 작업 공간(git worktree)이 모이는 폴더. 바로 아래 폴더만 봄. 로컬 병합·미커밋 0·창 없음일 때만 git worktree remove(--force 안 씀)
# PR 없이 HEAD 가 이 원격 기본 브랜치(앞에서부터) 안에 있으면 병합됨. 이름 있는 브랜치·detached 모두. 12-06 PR 없는 dev 포함 곳 24곳이 dirty 로 남음
CFG_DEFAULT_REFS="${WS_GC_DEFAULT_REFS:-origin/dev origin/develop origin/main origin/master}"
CFG_BACKUP="${WS_GC_BACKUP:-$HOME/orca/ws-gc-backup}"    # 기본 브랜치 포함 정리의 보관 위치(patch·status·HEAD·결과물)
# 보관할 미커밋이 상한(WS_GC_PR_DONE_MAX_MB)을 넘을 때: skip 건너뜀(archive_big) · patch 추적 변경 patch·상태·HEAD 만 보관하고 결과물은 버림(미확인 파일이 있으면 건너뜀)
CFG_BIG_MODE="${WS_GC_BIG_MODE:-skip}"
CFG_PLAIN_ROOTS="${WS_GC_PLAIN_ROOTS:-$HOME/orca/claude-config-wt}"
CFG_PLAIN_IDLE_MIN="${WS_GC_PLAIN_IDLE_MIN:-60}"          # 마지막 커밋·파일 변경 후 이 분이 지나야 대상

usage() {
  cat <<'EOF'
사용: ws_gc.sh [--dry-run | --apply] [--days N] [--only 부분경로 | --path 경로 | --parent 허브경로] [--assume-idle id] [--merged-ref 커밋] [--no-slack] [--quiet] [--json]
              [--root 폴더] [--archive-dir 폴더] [--log 파일]
쓰임이 끝난 Orca 워크스페이스(<root>/<저장소>/<폴더>)를 찾아 지움. 기본은 --dry-run 이라 아무것도 지우지 않음.

대상에서 빼는 곳: 마무리 목록 밖 coord-* 허브, 메인 체크아웃, 살아 있는 터미널·워커가 붙은 곳, 하위 워크스페이스가 남은 곳,
  main·master·develop·dev·release/* 브랜치, Orca 에 등록되지 않은 폴더, 지금 이 명령을 실행 중인 폴더.
지우는 조건(전부 충족):
  1 브랜치 PR 이 OPEN 이 아님. 이름 있는 브랜치가 로컬에 남는 곳은 미병합이어도 후보(공간만 지우고 브랜치·커밋은 유지).
    detached HEAD 는 현재 HEAD 가 origin 에 있어야 함(원격 브랜치가 지워졌으면 병합된 PR 의 마지막 커밋과 같을 때)
  2 미커밋 변경 0. Unity 재임포트 부산물(.meta·TMP 폰트 아틀라스, 줄바꿈·실행 비트만 바뀐 파일, 내용이 HEAD 포인터와 같은 LFS 파일)은
    0 으로 치고 목록을 로그에 남김. 부산물은 지우기 전에 되돌리고, 되돌려도 rm 이 미커밋으로 거부하면 재확인 뒤 --force.
    추적 안 되는 결과물만 있어도 후보: 허용 목록(docs/out·evidence·TestResults 폴더, 루트의 html·md·png·jpg·gif·mp4·txt·log)에 든 것만.
    추적 파일 수정, 허용 목록 밖 미추적·gitignore 파일, Assets·Packages·ProjectSettings 아래 파일이 하나라도 있으면 보존하고
    KEEP_CODE 로 기록(--json 의 keep_code)
  3 마지막 활동(Orca 활동 시각·마지막 커밋 중 늦은 것)이 --days 일 이상 전. 로컬 브랜치가 남는 곳은 WS_GC_FRESH_GRACE_MIN(기본 60)분만 지나면 됨
  4 서브모듈 안에 미커밋·미push 가 없음
.lrm-local(lrm-verify): build/·<이름>-build/ 의 bin·obj·csproj·trx 는 보관 없이 버림. suite/ 사본은 로컬 브랜치 test/local-suite 이력에 같은 내용이
  있으면 미커밋으로 세지 않음. 저장 안 한 시험·그 밖 파일(verify/ 녹화 등)은 미확인 → 보존
PR 닫힘 즉시 정리(위 2·3 대신): 로컬 브랜치가 남고, 그 브랜치 PR 이 전부 MERGED·CLOSED 이고, HEAD 가 그 PR 마지막 커밋에 포함되면
  (PR 마지막 커밋이 로컬에 없으면 gh api compare 로 확인)
  활동 일수를 기다리지 않음(마지막 활동 후 WS_GC_PR_DONE_GRACE_MIN 분만 둠). 미커밋이 있어도 전부 보관 뒤 삭제:
  <archive>/<폴더>-<YYYYMMDD-HHMM>/ 에 tracked.patch(git diff HEAD, 스테이징 포함)·staged.patch·status.txt·meta.txt·list.txt,
  files/ 아래 미추적·캐시 아닌 gitignore 파일(경로 유지). 파일 수·바이트·내용 대조가 맞아야 지우고(--force), 보관 뒤 바뀌면 안 지움.
  서브모듈 안 변경·Unity 가 연 곳(Temp/UnityLockfile)·WS_GC_PR_DONE_MAX_MB(기본 2048) 초과는 건너뜀. 브랜치는 유지
PR 없는 병합(조상 판정): 브랜치 PR 이 0개여도 HEAD 가 WS_GC_MERGED_REFS(기본 origin/dev·origin/main·origin/master) 또는 --merged-ref 커밋의 조상이고,
  HEAD 가 원격에 있고(미push 커밋 0), 브랜치가 만들어진 뒤 커밋이 있으면(reflog 첫 기록과 HEAD 가 다름: 막 만든 빈 브랜치 제외) 위 PR 닫힘 정리와 같게 보관 뒤 삭제
PR 없이 기본 브랜치 포함: PR 이 0개(detached 포함)이고 HEAD 가 WS_GC_DEFAULT_REFS(기본 origin/dev·develop·main·master)의 조상이면 병합됨.
  결과물·부산물·캐시만 남았으면 ~/orca/ws-gc-backup(WS_GC_BACKUP)에 patch·status·HEAD·결과물을 보관 뒤 삭제, 추적 수정·미확인 파일이 있으면 보존(merged_keep).
  자기 커밋이 없는 곳(빈 브랜치·detached)은 --days 만큼 쉬어야 함. 창이 붙은 곳은 제외
다른 브랜치의 PR 로 병합(스쿼시 포함): PR 이 0개(detached 포함)이고 HEAD 가 위 기본 브랜치의 조상이 아니어도, HEAD 가 기본 브랜치로 병합된 PR 의
  마지막 커밋에 포함되고(gh api commits/<HEAD>/pulls) HEAD 를 담은 열린 PR 이 없으면 병합됨. 병합 뒤 새 커밋·push 안 한 커밋·조회 실패는 보존.
  보관·보존·대기 조건은 'PR 없이 기본 브랜치 포함'과 같음(merged_pr)
병합된 PR 에 창이 붙은 곳(수거 방식): 일하는 워커 없이 창만 붙어 있고, PR 이 전부 MERGED 이고, 마지막 활동이 WS_GC_MERGED_LIVE_IDLE_MIN(기본 30)분 넘게 전이면
  이번 회차에 표시만 하고(SKIP live_marked), 표시한 지 WS_GC_MARK_MIN(기본 25)분이 지난 회차에 창을 닫은 뒤(orca terminal close) 위 PR 닫힘 정리와 같이 보관·삭제.
  표시 뒤 활동이 생기면 표시를 지움. 창 닫기가 실패하면 지우지 않음(term_close_fail). WS_GC_MERGED_LIVE=0 이면 창이 붙은 곳은 항상 건너뜀
절차(--apply): 허용 목록 결과물(미추적·gitignore)을 <archive>/<저장소>/<폴더>/ 로 복제 → byte 단위 대조(불일치·복사 실패면 삭제 안 함)
  → orca worktree rm(브랜치는 지우지 않음) → 허브 색인 한 줄(~/.config/lrm-hubs/hub-inbox/<허브 slug>.tsv: 시각·작업 공간·보관 경로·파일 수)
  → 쉬고 있는 워커 기록 worker-release.
  rm 거부 시 서브모듈이 깨끗하거나 확인된 사운드 LICENSE 줄바꿈만 남은 곳은 보관·변경 재확인 후 --force 로 재시도함.

부모 없는 작업 공간 연결(전체 점검에서만): <root>/LoveRevolutionMaker/ 아래 허브가 아닌 작업 공간 중 부모가 없고 같은 티켓(LRM-n, 표시 이름·브랜치·폴더에서 찾음)의
  다른 작업 공간들이 가진 부모 허브가 하나로 정해지면 --apply 때 그 허브에 연결하고 경고 한 줄을 남김(--dry-run 은 ADOPT_CANDIDATE 기록만).
  티켓 근거가 없거나 허브가 갈리면 연결하지 않고 WARN_NO_PARENT·WARN_PARENT_SPLIT 경고만 남김.

옵션:
  --dry-run        (기본) 후보·건너뜀 이유만 화면 출력. 로그·보관·잠금·목록 쓰기·Slack 전송 없음
  --apply          실제로 보관·삭제
  --days N         활동 없는 최소 일수(기본 2, WS_GC_MIN_IDLE_DAYS)
  --only 부분경로  경로에 이 글자가 든 곳만 평가(시험·부분 점검용)
  --path 경로      이 경로와 정확히 같은 곳만 평가(release_ws.sh 용)
  --parent 허브경로 이 허브의 하위 작업 공간만 평가(create_worker_ws.sh 의 상한 정리용)
  --assume-idle id 이 dispatch 의 워커·터미널은 쉬는 중으로 침(release 전 시험 점검용)
  --merged-ref 커밋 방금 병합된 PR 의 병합 커밋(pr_merged_cleanup.sh 용). 이 커밋의 조상인 곳은 병합으로 보고, 활동 유예(10분)와
                   창 수거 대기(표시 뒤 25분)를 생략함. 일하는 워커가 붙은 곳은 그대로 보존, 창만 붙은 곳은 창을 닫고 정리
  --big-patch-only 보관량이 상한(WS_GC_PR_DONE_MAX_MB)을 넘으면 추적 변경 patch·상태만 보관하고 결과물은 버림(미확인 파일이 있으면 건너뜀)
  --no-slack       Slack 요약 생략
  --quiet          화면 출력 생략(로그 파일에만 기록. launchd 용)
  --json           화면에는 요약 JSON 만 출력(상세는 stderr·로그)
  --root·--archive-dir·--log  위치 덮어쓰기(WS_GC_ROOT·WS_GC_ARCHIVE·WS_GC_LOG). 색인 폴더는 WS_GC_INBOX
잠금: 전체 점검은 하나만 실행. 곳마다 따로 잠가 --path·--parent 는 전체 실행 도중에도 대기 없이 진행(같은 곳이면 끝나길 기다림).
로그: 기본 ~/orca/archive/ws_gc.log (한 줄에 시각·모드·판정·이유·경로). 반복 실행해도 안전함(이미 지운 곳은 대상이 아님).
Slack: 끝에 progress 요약 1줄(slack_notify.sh --kind progress). 후보·삭제가 없으면 보내지 않음.
종료 코드: 0 정상(건너뜀 포함), 1 삭제 단계 실패 있음, 2 인자 오류, 3 환경 오류(orca·gh·jq 없음, orca 응답 없음 → 판정 불가라 아무것도 안 지움)
예:
  ws_gc.sh                         # 시험 점검(삭제 없음)
  ws_gc.sh --only LRM-318          # 한 곳만 점검
  ws_gc.sh --apply --days 3        # 실삭제(3일 이상 쉰 곳)
EOF
}
die() { echo "$1" >&2; exit "${2:-2}"; }

ORIG_ARGS=("$@")
APPLY=0 DAYS="$CFG_MIN_IDLE_DAYS" MERGED_REF="" ONLY="" ONLYPATH="" PARENT="" ASSUME_IDLE="" SLACK=1 QUIET=0 JSON=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --dry-run) APPLY=0; shift ;;
    --apply) APPLY=1; shift ;;
    --days) [ $# -ge 2 ] || die "--days 값 필요 — 예 --days 2"; DAYS="$2"; shift 2 ;;
    --only) [ $# -ge 2 ] || die "--only 값 필요 — 경로에 든 글자"; ONLY="$2"; shift 2 ;;
    --path) [ $# -ge 2 ] || die "--path 값 필요 — 작업 공간 절대 경로"; ONLYPATH="$2"; shift 2 ;;
    --parent) [ $# -ge 2 ] || die "--parent 값 필요 — 허브 폴더 절대 경로"; PARENT="$2"; shift 2 ;;
    --big-patch-only) CFG_BIG_MODE=patch; shift ;;
    --merged-ref) [ $# -ge 2 ] || die "--merged-ref 값 필요 — 병합 커밋 sha"; MERGED_REF="$2"; shift 2 ;;
    --assume-idle) [ $# -ge 2 ] || die "--assume-idle 값 필요 — 워커 dispatch id"; ASSUME_IDLE="$2"; shift 2 ;;
    --root) [ $# -ge 2 ] || die "--root 값 필요 — 폴더 경로"; CFG_ROOT="$2"; shift 2 ;;
    --archive-dir) [ $# -ge 2 ] || die "--archive-dir 값 필요 — 폴더 경로"; CFG_ARCHIVE="$2"; CFG_LOG="${WS_GC_LOG:-$2/ws_gc.log}"; CFG_MARKS="${WS_GC_MARKS:-$2/ws_gc.marks}"; shift 2 ;;
    --log) [ $# -ge 2 ] || die "--log 값 필요 — 파일 경로"; CFG_LOG="$2"; shift 2 ;;
    --no-slack) SLACK=0; shift ;;
    --quiet) QUIET=1; shift ;;
    --json) JSON=1; shift ;;
    *) die "알 수 없는 인자: $1 — --help 참고" ;;
  esac
done
case "$DAYS" in ''|*[!0-9]*) die "--days 는 0 이상 정수 — 받은 값: $DAYS" ;; esac
for c in jq git orca gh; do command -v "$c" >/dev/null 2>&1 || die "$c 없음 — 설치 필요(brew install $c). 판정 불가라 아무것도 지우지 않음" 3; done
[ -d "$CFG_ROOT" ] || die "워크스페이스 루트 없음: $CFG_ROOT — --root 로 지정" 3

MODE=$([ "$APPLY" = 1 ] && echo APPLY || echo DRY)
[ "$APPLY" = 1 ] || export GIT_OPTIONAL_LOCKS=0
if [ "$APPLY" = 1 ]; then
  mkdir -p "$CFG_ARCHIVE" || die "보관 폴더 생성 실패: $CFG_ARCHIVE — 권한 확인" 3
  mkdir -p "$(dirname "$CFG_LOG")" || die "로그 폴더 생성 실패: $CFG_LOG" 3
fi

# 전체 점검(·--only)끼리의 동시 실행 방지(launchd 회차가 겹칠 때). 파일 잠금(flock)을 쥔 채 자기 자신을 다시 실행함.
# 이 잠금은 "전체 실행 1개"만 보장함. 삭제 안전은 곳마다 잡는 place_lock 이 맡으므로 --path·--parent(release_ws·create_worker_ws)는 이 잠금을 쓰지 않고
# 전체 실행 도중에 끼어듦(11-16 전체 실행이 잠금을 1시간 쥐어 release_ws 가 막힌 건)
# 잠금은 프로세스가 죽으면 커널이 풀어 stale 판정·잠금 탈취가 없고, 잠금 파일은 지우지 않음(지우면 두 실행이 서로 다른 파일을 잠금)
if [ "$APPLY" = 1 ] && [ -z "${WS_GC_LOCKED:-}" ] && [ -z "$ONLYPATH$PARENT" ]; then
  export WS_GC_LOCKED=1
  exec "$PY" -c 'import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o644)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    print("이미 실행 중 — 이번 회차 건너뜀")
    sys.exit(0)
os.set_inheritable(fd, True)
os.execv("/bin/bash", ["bash"] + sys.argv[2:])' "$CFG_ARCHIVE/.ws_gc.flock" "$0" "${ORIG_ARGS[@]}"
fi
[ "$APPLY" = 1 ] && [ -f "$CFG_LOG" ] && [ "$(wc -c < "$CFG_LOG")" -gt "$CFG_LOG_MAX_BYTES" ] && mv -f "$CFG_LOG" "$CFG_LOG.1"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/ws_gc.XXXXXX") || die "임시 폴더 생성 실패" 3
trap 'declare -F place_unlock >/dev/null && place_unlock; rm -rf "${TMP:?}"' EXIT

NOW=$(date +%s)
log() { # log 판정 메시지
  local line; line="$(date '+%Y-%m-%dT%H:%M:%S') [$MODE] $*"
  [ "$APPLY" = 0 ] || printf '%s\n' "$line" >> "$CFG_LOG"
  if [ "$QUIET" = 0 ]; then if [ "$JSON" = 1 ]; then printf '%s\n' "$line" >&2; else printf '%s\n' "$line"; fi; fi
}
human() { awk -v k="$1" 'BEGIN{ if (k>=1048576) printf "%.1fGB",k/1048576; else if (k>=1024) printf "%.0fMB",k/1024; else printf "%dKB",k }'; }
count_files() { find "$1" \( -type f -o -type l \) 2>/dev/null | wc -l | tr -d ' '; }

# ── 원료 수집: 하나라도 못 읽으면 살아 있는 곳을 가려낼 수 없으므로 중단 ──────────────────────────
WL=$(orca worktree list --limit 1000 --json 2>/dev/null) && echo "$WL" | jq -e '.ok' >/dev/null 2>&1 || die "orca worktree list 실패 — Orca 실행 여부 확인(orca status). 아무것도 지우지 않음" 3
TL=$(orca terminal list --limit 1000 --json 2>/dev/null) && echo "$TL" | jq -e '.ok' >/dev/null 2>&1 || die "orca terminal list 실패 — Orca 실행 여부 확인(orca status). 아무것도 지우지 않음" 3
: > "$TMP/workers.tsv"
cursor="" page=0
while :; do
  if [ -n "$cursor" ]; then out=$(orca orchestration worker-list --full --limit 100 --cursor "$cursor" --json 2>/dev/null); else out=$(orca orchestration worker-list --full --limit 100 --json 2>/dev/null); fi
  echo "$out" | jq -e '.ok' >/dev/null 2>&1 || die "orca orchestration worker-list 실패 — Orca 실행 여부 확인. 아무것도 지우지 않음" 3
  echo "$out" | jq -r '.result.workers[] | [.dispatchId, .terminalState, (.agentTerminalHandle // ""), ((.resource.worktreeId // "") | sub("^.*::"; ""))] | @tsv' >> "$TMP/workers.tsv"
  [ "$(echo "$out" | jq -r '.result.page.hasMore // false')" = true ] || break
  cursor=$(echo "$out" | jq -r '.result.page.nextCursor // empty'); page=$((page + 1))
  [ -n "$cursor" ] && [ "$page" -lt "$CFG_MAX_PAGES" ] || die "worker-list 쪽 수 상한($CFG_MAX_PAGES) 초과 — 판정 불가라 중단" 3
done
echo "$TL" | jq -r '.result.terminals[] | select(.connected == true and (.orphaned != true)) | [.handle, .worktreePath] | @tsv' > "$TMP/terms.tsv"
cut -f2 "$TMP/terms.tsv" | sort -u > "$TMP/terms.tsv.paths"
# 살아 있는 곳 = 연결된 터미널이 붙은 곳 + 쉬는 중(reclaimable)이 아닌 워커가 붙은 곳. 쉬는 워커의 터미널은 제외(정리 뒤 worker-release)
awk -F'\t' -v AS="$ASSUME_IDLE" 'FILENAME == ARGV[1] { if ($2 == "reclaimable" || (AS != "" && $1 == AS)) idle[$3] = 1; else if ($2 != "released") print $4; next } !($1 in idle) { print $2 }' "$TMP/workers.tsv" "$TMP/terms.tsv" | sort -u > "$TMP/live"
# 일하는 워커가 붙은 곳(창만 붙은 곳과 구분). 창만 붙은 곳은 PR 이 전부 병합이면 정리 대상이 될 수 있음
awk -F'\t' -v AS="$ASSUME_IDLE" '!($2 == "reclaimable" || (AS != "" && $1 == AS)) && $2 != "released" { print $4 }' "$TMP/workers.tsv" | sort -u > "$TMP/live_workers"

echo "$WL" | jq -r --arg root "$CFG_ROOT/" '
  .result.worktrees as $all
  | [$all[].id] as $ids
  | ([.result.worktrees[] | .path as $pp | (.childWorktreeIds // [])[] | {key: ., value: $pp}] | from_entries) as $par
  | .result.worktrees[]
  | select((.isMainWorktree | not) and (.path | startswith($root)))
  | . as $wt
  | [.path, (.lastActivityAt // 0),
     ([((.childWorktreeIds // [])[] | select(. as $c | $ids | index($c))),
       ($all[] | select(.parentWorktreeId == $wt.id) | .id)] | unique | length),
     (([$all[] | select(.id == $wt.parentWorktreeId) | .path][0]) // $par[.id] // "")] | @tsv' > "$TMP/rows.tsv"
echo "$WL" | jq -r '.result.worktrees[].path' | sort -u > "$TMP/registered"

# 한 곳의 판정·보관·삭제를 같은 곳의 다른 실행(전체·--path·--parent)과 겹치지 않게 함. 잠금은 곳마다 따로라 서로 다른 곳은 대기 없이 진행.
# 잠금 보유 프로세스는 python 하나(kernel flock): 이 스크립트가 죽으면 부모가 바뀐 것을 보고 스스로 끝나 잠금이 풀림. 잠금 파일은 지우지 않음.
# (macOS bash 3.2 는 coproc 이 없어 FIFO 로 "잡음" 신호만 받음)
LOCK_PY='import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o644)
end = time.time() + float(sys.argv[2])
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except OSError:
        if time.time() >= end:
            print("busy", flush=True); sys.exit(0)
        time.sleep(0.2)
print("ok", flush=True)
ppid = os.getppid()
while os.getppid() == ppid:
    time.sleep(1)'
LK_PID=""
place_lock() { # place_lock 경로 → 0 잡음, 1 대기 시간 초과
  [ "$APPLY" = 1 ] || return 0
  local key ans=""
  key="$(basename "$1")-$(printf '%s' "$1" | cksum | cut -d' ' -f1)"
  mkdir -p "$CFG_ARCHIVE/.ws_gc.locks" && rm -f "$TMP/lk.out" && mkfifo "$TMP/lk.out" || return 1
  "$PY" -c "$LOCK_PY" "$CFG_ARCHIVE/.ws_gc.locks/$key.flock" "$CFG_PLACE_LOCK_WAIT" > "$TMP/lk.out" &
  LK_PID=$!
  exec 9< "$TMP/lk.out"
  read -r -u 9 ans
  exec 9<&-
  [ "$ans" = ok ] && return 0
  wait "$LK_PID" 2>/dev/null; LK_PID=""; return 1
}
place_unlock() { [ -z "$LK_PID" ] || { kill "$LK_PID" 2>/dev/null; wait "$LK_PID" 2>/dev/null; LK_PID=""; }; }

MAIN_FOR="" MAIN_DIR=""  # same_as_main 캐시(곳마다 본체 경로 1회)
REASON="" DETAIL="" PR_LABEL="" N_NOISE=0 N_LIC=0 N_OUT=0 N_TRACKED=0 N_UNVERIFIED=0
# 변경 분류(확신 없으면 보존): 추적 수정·허용 목록 밖 파일(미추적·gitignore) → N_REAL(N_TRACKED·N_UNVERIFIED, 근거 $TMP/keep.txt),
# 허용 목록의 결과물 → $TMP/outputs.txt(보관 대상, 그중 미추적 파일 수 N_OUT), 확인된 부산물 → $TMP/noise.txt(근거 로그용).
# 한 줄 = 종류 TAB 경로. 종류: N 부산물·L LICENSE 후보·O 미추적 결과물·G 무시 결과물·C 캐시·U 미확인 미추적·I 미확인 무시·R 추적 수정
CLASSIFY_AWK='
  function allowed(q) { return (q ~ ENVIRON["DZ"] || tolower(q) ~ ENVIRON["RZ"]) && q !~ ENVIRON["SZ"] }
  skip { skip = 0; next }
  MODE_ == "tracked" {
    xy = substr($0, 1, 2); q = substr($0, 4); if (xy ~ /^[RC]/ || xy ~ /^.[RC]/) skip = 1
    # 부산물 예외는 미추적 파일에만. 추적 파일 수정은 확장자·폴더와 무관하게 R(보존)
    if (xy == "??") print (q ~ ENVIRON["NZ"] ? "N" : (allowed(q) ? "O" : "U")) "\t" q
    else if (xy ~ /^[ M][ M]$/) print "L\t" q  # 수정만: 아래에서 줄바꿈만·다시쓰임을 내용으로 확인, 아니면 보존
    else print "R\t" q
    next }
  { q = $0; if (q == "") next
    if (substr(q, 1, 1) == "!") print "I\t" substr(q, 2)
    # 생성 .meta 예외는 소스 폴더 보존보다 먼저 봄(이 경로 파일만)
    else if (q ~ ENVIRON["MZ"]) print "C\t" q
    else if (q ~ ENVIRON["SZ"]) print "I\t" q
    else if (q ~ ENVIRON["CZ"] || q ~ ENVIRON["CGZ"]) print "C\t" q  # 상위 폴더째 풀린 경로가 생성 목록 안이면 캐시
    else print (allowed(q) ? "G" : "I") "\t" q }'
# gitignore 파일 목록. git 이 통째로 묶어 보여 주는 폴더(docs/ 처럼 안에 결과물만 든 경우 포함)는 허용·캐시·소스 판정이 서지 않으면 파일 단위로 풀어서 봄
ignored_entries() {
  local p="$1" e fs
  git -C "$p" ls-files -o -i --exclude-standard --directory -z 2>/dev/null | tr '\0' '\n' | while IFS= read -r e; do
    case "$e" in
      */) if [[ "$e" =~ $CZ ]]; then
            # 캐시 후보 폴더. 폴더째 생성 목록에 드는 곳(.dart_tool·android/.gradle·build 등)은 안을 열지 않음(파일 수천 개를 훑는 비용).
            # 일부만 생성 목록인 폴더(Library·.idea·obj)는 목록 밖 파일을 "!경로" 로 내보내 미확인 처리(이름만 믿지 않음)
            [[ "$e" =~ $CGZ ]] || (cd "$p" && find "${e%/}" \( -type f -o -type l \) -print 2>/dev/null) | GZ="$CFG_CACHE_GENERATED_RE" awk '$0 ~ ENVIRON["GZ"] { next } { print "!" $0 }'
            printf '%s\n' "$e"
          elif [[ "$e" =~ $DZ ]]; then printf '%s\n' "$e"
          elif [[ "$e" =~ $SZ ]]; then
            # 소스 폴더째 항목은 그대로 보존. 안이 전부 생성 .meta(CFG_GENERATED_META_RE)일 때만 파일로 풀어 캐시 판정에 넘김
            fs=$(git -C "$p" ls-files -o -i --exclude-standard -- "$e" 2>/dev/null)
            if [ -n "$fs" ] && ! printf '%s\n' "$fs" | grep -qvE "$MZ"; then printf '%s\n' "$fs"; else printf '%s\n' "$e"; fi
          else git -C "$p" ls-files -o -i --exclude-standard -z -- "$e" 2>/dev/null | tr '\0' '\n'; fi ;;
      *) printf '%s\n' "$e" ;;
    esac
  done
}
# 다시 쓰이는 추적 파일의 허용 줄 형식(바뀐 줄 하나하나가 이 형식이어야 부산물). 목록 밖 경로는 1(보존)
regen_line_re() {
  case "$1" in
    Assets/Plugins/Android/AndroidManifest.xml)  # Firebase 리졸버: scheme 치환·service 태그 한 줄로 합침
      printf '%s' '^[[:space:]]*(<data android:scheme="[^"]*"[[:space:]]*/>|<service android:name="com\.google\.firebase\.messaging\.MessageForwardingService"[^>]*>(</service>)?|</service>)[[:space:]]*$' ;;
    Assets/Plugins/Android/FirebaseApp.androidlib/res/values/google-services.xml)  # 설정 파일에서 다시 만든 문자열 값
      printf '%s' '^[[:space:]]*<string name="[a-z_]+" translatable="false">[^<]*</string>[[:space:]]*$' ;;
    "Assets/Plugins/Easy Save 3/Resources/ES3/ES3Defaults.asset")  # 어셈블리 이름 목록
      printf '%s' '^[[:space:]]*- [A-Za-z0-9_.-]+[[:space:]]*$' ;;
    Assets/Editor/SpineSettings.asset) printf '%s' '^[[:space:]]*textureSettingsReference:.*$' ;;
    ProjectSettings/ProjectSettings.asset) printf '%s' '^[[:space:]]*companyName: Basakansoft(-[A-Za-z0-9-]+)?[[:space:]]*$' ;;  # 스모크 실행이 회사 이름 뒤에 붙이는 꼬리
    *.meta) printf '%s' '^guid: [0-9a-f]{32}$' ;;  # .meta 를 지웠다 다시 만들어 guid 만 바뀐 경우
    *) return 1 ;;
  esac
}
# 미확인 파일(미추적·gitignore)이 같은 저장소 본체(메인 체크아웃)의 같은 경로 파일과 byte 단위로 같으면 0. 사본이 본체에 남으므로 지워도 잃는 것이 없음(인증 설정·IDE 설정 사본 등)
same_as_main() {
  local p="$1" f="$2" common
  if [ "$MAIN_FOR" != "$p" ]; then  # 본체 경로는 곳마다 1회만 계산(파일마다 git·cd 를 부르면 수천 건에서 분 단위)
    MAIN_FOR="$p"; MAIN_DIR=""
    if common=$(git -C "$p" rev-parse --path-format=absolute --git-common-dir 2>/dev/null); then
      MAIN_DIR=$(cd "$(dirname "$common")" 2>/dev/null && pwd -P) || MAIN_DIR=""
      [ "$MAIN_DIR" != "$(cd "$p" 2>/dev/null && pwd -P)" ] || MAIN_DIR=""
    fi
  fi
  [ -n "$MAIN_DIR" ] && [ -f "$p/$f" ] && [ ! -L "$p/$f" ] && [ -f "$MAIN_DIR/$f" ] && cmp -s -- "$p/$f" "$MAIN_DIR/$f"
}
# 추적 파일의 바뀐 줄(줄바꿈 차이 무시)이 전부 허용 형식이면 0. 바뀐 줄을 못 읽거나 하나라도 밖이면 1
regen_ok() {
  local p="$1" f="$2" re lines
  re=$(regen_line_re "$f") || return 1
  lines=$(git -C "$p" diff HEAD --ignore-cr-at-eol -U0 -- "$f" 2>/dev/null | awk '/^@@/ { h = 1; next } h && /^[+-]/ { print substr($0, 2) }') || return 1
  [ -n "$lines" ] || return 1
  ! printf '%s\n' "$lines" | grep -Evq -- "$re"
}
# LFS 추적 파일의 작업 사본 sha256 이 HEAD 포인터의 oid 와 같으면 0(내려받은 실파일·포인터 그대로 두 경우 모두 내용 동일)
lfs_same() {
  local p="$1" f="$2" oid ptr
  [ "$(git -C "$p" check-attr filter -- "$f" 2>/dev/null | awk '{print $NF}')" = lfs ] || return 1
  ptr=$(git -C "$p" cat-file -p "HEAD:$f" 2>/dev/null | head -c 400) || return 1
  oid=$(printf '%s\n' "$ptr" | awk '/^oid sha256:/ { sub(/^oid sha256:/, ""); print; exit }')
  [ -n "$oid" ] && [ -f "$p/$f" ] || return 1
  [ "$(shasum -a 256 -- "$p/$f" | cut -d' ' -f1)" = "$oid" ] && return 0
  git -C "$p" cat-file -p "HEAD:$f" 2>/dev/null | cmp -s - "$p/$f"
}
# 꺼낸 시험 사본이 저장돼 있으면 0. 저장 안 한 수정·새 시험, 브랜치가 없는 저장소는 1(보존)
suite_saved() {
  local p="$1" f="$2" blob
  case "$f" in .lrm-local/suite/*) ;; *) return 1 ;; esac
  [ -f "$p/$f" ] && [ ! -L "$p/$f" ] || return 1
  if [ "$SUITE_FOR" != "$p" ]; then  # 저장 이력의 객체 목록은 곳마다 1회만 읽음
    SUITE_FOR="$p"; git -C "$p" rev-list --objects "refs/heads/$CFG_LRM_SUITE_BRANCH" -- > "$TMP/suite_objs.txt" 2>/dev/null || : > "$TMP/suite_objs.txt"
  fi
  blob=$(git -C "$p" hash-object "$p/$f" 2>/dev/null) || return 1
  grep -q "^$blob " "$TMP/suite_objs.txt"
}
classify_changes() {
  local p="$1" k path why
  : > "$TMP/noise.txt"; : > "$TMP/licenses.txt"; : > "$TMP/outputs.txt"; : > "$TMP/keep.txt"
  N_REAL=0 N_NOISE=0 N_LIC=0 N_OUT=0 N_TRACKED=0 N_UNVERIFIED=0 MAIN_FOR="" SUITE_FOR=""
  export NZ="$CFG_NOISE_RE" LZ="$CFG_LICENSE_RE" GZ="$CFG_REGEN_RE" CGZ="$CFG_CACHE_GENERATED_RE|$CFG_LRM_BUILD_RE" DZ="$CFG_OUTPUT_DIRS_RE" RZ="$CFG_OUTPUT_ROOT_RE" SZ="$CFG_SOURCE_DIR_RE" MZ="$CFG_GENERATED_META_RE" CZ="$CFG_CACHE_RE"
  if [ -f "$p/ProjectSettings/ProjectVersion.txt" ]; then CGZ="$CGZ|$CFG_UNITY_CACHE_RE"; CZ="$CZ|$CFG_UNITY_CACHE_RE"; fi
  if ! { git -C "$p" status --porcelain=v1 -z --untracked-files=all --ignore-submodules=all 2>/dev/null | tr '\0' '\n' | awk -v MODE_=tracked "$CLASSIFY_AWK" \
      && ignored_entries "$p" | awk -v MODE_=ignored "$CLASSIFY_AWK"; } > "$TMP/chg.tsv"; then
    N_REAL=1; return 1
  fi
  # 미추적 .meta 는 같은 이름 원본(파일 또는 폴더 안 파일)이 추적 중일 때만 부산물. 원본이 없거나 미추적이면 보존(새 에셋일 수 있음)
  awk -F'\t' '$1 == "N" && $2 ~ /\.meta$/ { print substr($2, 1, length($2) - 5) }' "$TMP/chg.tsv" > "$TMP/metasrc.txt"
  : > "$TMP/tracked_src.txt"
  if [ -s "$TMP/metasrc.txt" ]; then
    tr '\n' '\0' < "$TMP/metasrc.txt" | (cd "$p" && xargs -0 git ls-files --) > "$TMP/tracked_src.txt" 2>/dev/null || { N_REAL=1; return 1; }
  fi
  awk -F'\t' 'FILENAME == ARGV[1] { t[$0] = 1; n = split($0, a, "/"); d = ""; for (i = 1; i < n; i++) { d = d (i > 1 ? "/" : "") a[i]; t[d] = 1 }; next }
    $1 == "N" && $2 ~ /\.meta$/ && !(substr($2, 1, length($2) - 5) in t) { $1 = "U" } { print $1 "\t" $2 }' "$TMP/tracked_src.txt" "$TMP/chg.tsv" > "$TMP/chg2.tsv" && mv "$TMP/chg2.tsv" "$TMP/chg.tsv"
  while IFS=$'\t' read -r k path; do
    case "$k" in
      N) N_NOISE=$((N_NOISE + 1)); printf '부산물 %s\n' "$path" >> "$TMP/noise.txt" ;;
      L) why=""
         if [[ "$path" =~ $CFG_LICENSE_RE ]] && git -C "$p" diff HEAD --ignore-all-space --ignore-cr-at-eol --quiet -- "$path" 2>/dev/null; then why=줄바꿈만
         elif git -C "$p" -c core.fileMode=false diff HEAD --ignore-cr-at-eol --quiet -- "$path" 2>/dev/null; then why=줄바꿈만  # 내용은 같고 CRLF·실행 비트만 다름
         elif lfs_same "$p" "$path"; then why=LFS동일
         elif [[ "$path" =~ $CFG_REGEN_RE ]] && regen_ok "$p" "$path"; then why=다시쓰임; fi
         if [ -n "$why" ]; then
           N_LIC=$((N_LIC + 1)); printf '%s %s\n' "$why" "$path" >> "$TMP/noise.txt"
           printf '%s\n' "$path" >> "$TMP/licenses.txt"
         else N_REAL=$((N_REAL + 1)); N_TRACKED=$((N_TRACKED + 1)); printf '추적 수정 %s\n' "$path" >> "$TMP/keep.txt"; fi ;;
      O) N_OUT=$((N_OUT + 1)); printf '%s\n' "$path" >> "$TMP/outputs.txt" ;;
      G) printf '%s\n' "$path" >> "$TMP/outputs.txt" ;;
      C) ;;
      U|I) if same_as_main "$p" "$path"; then N_NOISE=$((N_NOISE + 1)); printf '본체와같음 %s\n' "$path" >> "$TMP/noise.txt"
           elif suite_saved "$p" "$path"; then N_NOISE=$((N_NOISE + 1)); printf '저장된시험 %s\n' "$path" >> "$TMP/noise.txt"
           else N_REAL=$((N_REAL + 1)); N_UNVERIFIED=$((N_UNVERIFIED + 1)); printf '%s %s\n' "$([ "$k" = U ] && echo '미확인 미추적' || echo '미확인 무시파일')" "$path" >> "$TMP/keep.txt"; fi ;;
      *) N_REAL=$((N_REAL + 1)); N_TRACKED=$((N_TRACKED + 1)); printf '추적 수정 %s\n' "$path" >> "$TMP/keep.txt" ;;
    esac
  done < "$TMP/chg.tsv"
  # 중복·폴더 안에 이미 든 항목 제거(같은 파일을 두 번 세지 않음)
  LC_ALL=C sort -u "$TMP/outputs.txt" | awk 'last != "" && index($0, last) == 1 { next } /\/$/ { last = $0 } { print }' > "$TMP/outputs.dedup" && mv "$TMP/outputs.dedup" "$TMP/outputs.txt"
}
# 서브모듈 안에 미커밋·미push 가 없으면 0. 서브모듈이 없어도 0
submodules_clean() {
  local p="$1" line sp
  [ -f "$p/.gitmodules" ] || return 0
  while IFS= read -r line; do
    case "$line" in -*) continue ;; esac            # 초기화 안 된 서브모듈은 작업물이 없음
    sp="$p/$(printf '%s' "$line" | sed -E 's/^.[0-9a-f]+ //; s/ \(.*\)$//')"
    # 서브모듈 안도 상위와 같은 분류를 적용(미추적·gitignore 코드 포함). 보관 대상은 상위 폴더만 보관하므로 결과물·부산물도 있으면 안 됨.
    # 서브셸에서 임시 폴더를 바꿔 호출해 상위 판정 상태를 건드리지 않음
    ( TMP="$TMP/sub"; mkdir -p "$TMP" && classify_changes "$sp" && [ "$N_REAL" = 0 ] && [ "$N_OUT" = 0 ] && [ "$N_NOISE" = 0 ] && [ "$N_LIC" = 0 ] && [ ! -s "$TMP/outputs.txt" ] ) || return 1
    [ "$(git -C "$sp" rev-list --count HEAD --branches --not --remotes 2>/dev/null || echo 1)" = 0 ] || return 1
  done < <(git -C "$p" submodule status --recursive 2>/dev/null)
  return 0
}
# 브랜치 PR 목록 조회 → 전역 prs·PR_LABEL. 실패면 1
pr_lookup() {
  prs=$(cd "$1" && gh pr list --head "$2" --state all --json number,state,headRefOid --limit 30 2>/dev/null) && echo "$prs" | jq -e 'type == "array"' >/dev/null 2>&1 || return 1
  PR_LABEL=$(echo "$prs" | jq -r 'map("#\(.number) \(.state)") | join(",")')
}
# HEAD 가 커밋 oid 에 포함되면 0. oid 가 로컬에 없으면(PR 에 원격에서 커밋이 더해짐: Update branch·다른 곳 push) fetch 없이 GitHub 비교로 확인.
# 비교 API 의 status 는 oid 가 HEAD 를 품으면 ahead·identical, PR 뒤 로컬 커밋이 있으면 diverged·behind. HEAD 가 원격에 없으면 404 → 1(보존)
head_in_commit() {
  local p="$1" oid="$2" head st
  if git -C "$p" cat-file -e "$oid^{commit}" 2>/dev/null; then git -C "$p" merge-base --is-ancestor HEAD "$oid" 2>/dev/null; return; fi
  head=$(git -C "$p" rev-parse HEAD 2>/dev/null) || return 1
  st=$(cd "$p" && gh api "repos/{owner}/{repo}/compare/$head...$oid" --jq .status 2>/dev/null) || return 1
  [ "$st" = ahead ] || [ "$st" = identical ]
}
# PR 이 하나 이상이고 전부 OPEN 이 아니며, HEAD 가 병합·닫힌 PR 의 마지막 커밋에 포함되면 0. PR 뒤에 쌓은 커밋이 있으면 1(새 작업일 수 있어 기존 규칙)
pr_done_check() {
  local p="$1" oid
  echo "$prs" | jq -e 'length > 0 and all(.[]; .state != "OPEN")' >/dev/null 2>&1 || return 1
  while IFS= read -r oid; do
    [ -n "$oid" ] && head_in_commit "$p" "$oid" && return 0
  done < <(echo "$prs" | jq -r '.[] | select(.state == "MERGED" or .state == "CLOSED") | .headRefOid // empty')
  return 1
}
# 로컬 병합 판정 → 0 이면 LOCAL_MERGED_INTO. HEAD 를 둘째 부모로 둔 병합 커밋이 기준 브랜치에 있을 때만.
# 단순 조상 판정은 막 만든 빈 브랜치(HEAD = main)도 병합으로 오인해 쓰지 않음(--no-ff 병합 전제)
local_merged() {
  local p="$1" head b
  head=$(git -C "$p" rev-parse -q --verify HEAD 2>/dev/null) || return 1
  for b in $CFG_MERGE_BASES; do
    git -C "$p" rev-parse -q --verify "$b^{commit}" >/dev/null 2>&1 || continue
    if git -C "$p" log --merges --format='%P' "$head..$b" 2>/dev/null | awk '{ for (i = 2; i <= NF; i++) print $i }' | grep -Fxq -- "$head"; then
      LOCAL_MERGED_INTO="$b" MERGE_KIND=로컬병합; return 0
    fi
  done
  return 1
}
# PR 없는 병합 판정 → 0 이면 LOCAL_MERGED_INTO. HEAD 가 원격에 있고, 브랜치가 만들어진 뒤 커밋이 있고, 기준 ref 의 조상일 때만.
# 생성 기록(reflog)이 없으면 막 만든 빈 브랜치와 구분할 수 없어 1(보존)
ancestor_merged() {
  local p="$1" br="$2" head made r
  head=$(git -C "$p" rev-parse -q --verify HEAD 2>/dev/null) || return 1
  [ "$(git -C "$p" rev-list --count HEAD --not --remotes 2>/dev/null || echo 1)" = 0 ] || return 1
  made=$(git -C "$p" reflog show --format=%H "refs/heads/$br" -- 2>/dev/null | tail -1)
  [ -n "$made" ] && [ "$made" != "$head" ] || return 1
  MERGE_KIND=병합포함
  for r in $MERGED_REF $CFG_MERGED_REFS; do
    git -C "$p" rev-parse -q --verify "$r^{commit}" >/dev/null 2>&1 || continue
    git -C "$p" merge-base --is-ancestor "$head" "$r" 2>/dev/null && { LOCAL_MERGED_INTO="$r"; return 0; }
  done
  return 1
}
# HEAD 가 원격 기본 브랜치(CFG_DEFAULT_REFS) 안에 있으면 0 → LOCAL_MERGED_INTO. 원격 ref 의 조상이라 미push 커밋이 없음
default_merged() {
  local p="$1" r
  for r in $CFG_DEFAULT_REFS; do
    git -C "$p" rev-parse -q --verify "$r^{commit}" >/dev/null 2>&1 || continue
    git -C "$p" merge-base --is-ancestor HEAD "$r" 2>/dev/null && { LOCAL_MERGED_INTO="$r" MERGE_KIND=기본포함; return 0; }
  done
  return 1
}
# 다른 브랜치의 PR 로 병합된 곳(통합 브랜치를 스쿼시 병합해 조상 관계가 끊긴 카드 브랜치 포함) → 0 이면 LOCAL_MERGED_INTO.
# HEAD 가 기본 브랜치(CFG_DEFAULT_REFS)로 병합된 PR 의 마지막 커밋에 포함되고, HEAD 를 담은 열린 PR 이 없을 때만.
# 병합 뒤 쌓은 커밋은 그 PR 에 없고, push 안 한 커밋은 조회 자체가 실패(422)해 둘 다 1(보존)
via_pr_merged() {
  local p="$1" head found num base oid
  head=$(git -C "$p" rev-parse -q --verify HEAD 2>/dev/null) || return 1
  found=$(cd "$p" && gh api "repos/{owner}/{repo}/commits/$head/pulls" 2>/dev/null) || return 1
  echo "$found" | jq -e 'type == "array" and all(.[]; .state != "open")' >/dev/null 2>&1 || return 1
  while IFS=$'\t' read -r num base oid; do
    case " $CFG_DEFAULT_REFS " in *" origin/$base "*) ;; *) continue ;; esac
    head_in_commit "$p" "$oid" && { LOCAL_MERGED_INTO="#${num}→${base}" MERGE_KIND=PR병합; return 0; }
  done < <(echo "$found" | jq -r '.[] | select(.merged_at != null) | [.number, .base.ref, .head.sha] | @tsv')
  return 1
}
# PR 병합 기록 없이(또는 남의 PR 로) 병합 판정한 곳: 추적 수정·미확인 파일은 작업물로 보고 보존함
keeps_sources() { [ "$CLEANUP_REASON" = merged_default ] || [ "$CLEANUP_REASON" = merged_pr ]; }
# 브랜치 위 자기 커밋이 있으면 0(reflog 첫 기록과 HEAD 가 다름). detached·생성 기록 없음·막 만든 빈 브랜치는 1
own_commits() {
  local made
  [ -n "$2" ] || return 1
  made=$(git -C "$1" reflog show --format=%H "refs/heads/$2" -- 2>/dev/null | tail -1)
  [ -n "$made" ] && [ "$made" != "$(git -C "$1" rev-parse -q --verify HEAD 2>/dev/null)" ]
}
# 보관 목록: 미추적(부산물 포함)·캐시가 아닌 gitignore 파일. 추적 변경은 patch 로 따로 남김. classify_changes 뒤에 부름
build_full_list() {
  awk -F'\t' '$1 ~ /^[NOUGI]$/ { print $2 }' "$TMP/chg.tsv" | LC_ALL=C sort -u | awk 'last != "" && index($0, last) == 1 { next } /\/$/ { last = $0 } { print }' > "$TMP/all.txt"
  N_TRACKED_ALL=$(awk -F'\t' '$1 == "L" || $1 == "R"' "$TMP/chg.tsv" | wc -l | tr -d ' ')
}
# 목록(작업 공간 기준 상대 경로)의 "파일 수 바이트". 폴더 항목은 안의 파일·링크를 셈
list_stats() {
  (cd "$1" 2>/dev/null && while IFS= read -r e; do find "${e%/}" \( -type f -o -type l \) -print0 2>/dev/null; done < "$2" | xargs -0 stat -f %z 2>/dev/null) \
    | awk '{ n++; s += $1 } END { printf "%d %d\n", n, s }'
}
# PR 닫힘 즉시 정리 판정. 0 후보(DETAIL·$TMP/all.txt), 1 건너뜀
evaluate_pr_done() {
  local p="$1" br="$2" pb st kb bytes context="PR 닫힘($PR_LABEL)"
  PATCH_ONLY=0
  [ "$CLEANUP_REASON" != hub_closed ] || context="마무리 허브"
  [ "$CLEANUP_REASON" != merged_default ] || context="PR 없이 $LOCAL_MERGED_INTO 포함"
  [ "$CLEANUP_REASON" != merged_pr ] || context="PR $LOCAL_MERGED_INTO 병합 포함"
  submodules_clean "$p" || { REASON=submodule; DETAIL="$context 이지만 서브모듈 안 미커밋·미push"; return 1; }
  if [ -e "$p/Temp/UnityLockfile" ] && lsof -t -- "$p/Temp/UnityLockfile" >/dev/null 2>&1; then REASON=unity_open; DETAIL="$context 이지만 Unity 가 열려 있음"; return 1; fi
  classify_changes "$p" || { REASON=dirty; DETAIL="$context 변경 목록을 못 읽음"; return 1; }
  # 기본 브랜치 포함·남의 PR 병합은 결과물·부산물·캐시만 남았을 때만 정리. 추적 소스 수정·미확인 파일은 작업물일 수 있어 보존
  if keeps_sources && [ "$N_REAL" -gt 0 ]; then
    REASON=merged_keep; DETAIL="$context 이지만 미커밋 ${N_REAL}건(추적 수정 ${N_TRACKED}·미확인 ${N_UNVERIFIED}) 보존"; return 1
  fi
  build_full_list
  pb=$(git -C "$p" diff --binary HEAD 2>/dev/null | wc -c | tr -d ' ')
  st=$(list_stats "$p" "$TMP/all.txt")
  bytes=$(( ${st#* } + pb )); kb=$(( (bytes + 1023) / 1024 ))
  PR_DONE_INFO="보관예정 파일 ${st% *}개·추적 변경 ${N_TRACKED_ALL}건(patch $(human $(( (pb + 1023) / 1024 ))))·합계 $(human "$kb")"
  if [ "$bytes" -gt $((CFG_PR_DONE_MAX_MB * 1048576)) ]; then
    # patch 만 보관: 미확인 파일(작업물일 수 있음)이 없을 때만. patch 자체가 상한을 넘으면 건너뜀
    if [ "$CFG_BIG_MODE" = patch ] && [ "$N_UNVERIFIED" = 0 ] && [ "$pb" -le $((CFG_PR_DONE_MAX_MB * 1048576)) ]; then
      PATCH_ONLY=1; PR_DONE_INFO="$PR_DONE_INFO 상한 ${CFG_PR_DONE_MAX_MB}MB 초과 → patch·상태만 보관, 결과물 ${st% *}개 버림"
    else REASON=archive_big; DETAIL="$context 이지만 $PR_DONE_INFO 이 상한 ${CFG_PR_DONE_MAX_MB}MB 초과"; return 1; fi
  fi
  DETAIL="$CLEANUP_REASON PR $PR_LABEL 병합·닫힘 → 활동 대기 생략 branch=${br:-detached} $PR_DONE_INFO"
  [ "$CLEANUP_REASON" != merged_default ] || DETAIL="merged_default PR 없음·HEAD 가 $LOCAL_MERGED_INTO 에 포함 branch=${br:-detached} $PR_DONE_INFO"
  [ "$CLEANUP_REASON" != merged_pr ] || DETAIL="merged_pr HEAD 가 병합된 PR $LOCAL_MERGED_INTO 에 포함 branch=${br:-detached} $PR_DONE_INFO"
  return 0
}
protected_branch() { local b="$1" x; for x in $CFG_PROTECTED_BRANCHES; do [ "$b" = "$x" ] && return 0; done; case "$b" in release/*) return 0 ;; esac; return 1; }

closed_hub() {
  CLOSED_AT=$(closed_hubs_registry read "$CFG_CLOSED_HUBS" "$1") || return 1
  [ -n "$CLOSED_AT" ] || return 1
  if [ "$CLOSED_AT" = legacy ]; then
    log "CLOSED_HUBS_WARN $1 — 마무리 시각 없음·형식 오류, 허브 보존"; return 1
  fi
}
closed_hub_clear() {
  [ "$APPLY" = 1 ] || return 0
  closed_hubs_registry clear "$CFG_CLOSED_HUBS" "$HUB_CANONICAL" "$CLOSED_AT"
}

# 수거 표시: 경로<TAB>표시 시각. 시험 모드(dry-run)는 표시를 쓰지도 지우지도 않음
mark_at() { [ -f "$CFG_MARKS" ] && awk -F'\t' -v p="$1" '$1 == p { print $2; exit }' "$CFG_MARKS"; }
mark_set() { [ "$APPLY" = 1 ] || return 0; mkdir -p "$(dirname "$CFG_MARKS")"; printf '%s\t%s\n' "$1" "$NOW" >> "$CFG_MARKS"; }
mark_clear() {
  [ "$APPLY" = 1 ] && [ -f "$CFG_MARKS" ] && grep -Fq -- "$1"$'\t' "$CFG_MARKS" || return 0
  awk -F'\t' -v p="$1" '$1 != p' "$CFG_MARKS" > "$TMP/marks.new" && cat "$TMP/marks.new" > "$CFG_MARKS"
}
# 창이 붙은 곳의 수거 판정(sweep_ready 경로 유휴분). PR 이 전부 병합이고 한동안 활동이 없으면 이번 회차에 표시만 하고, 표시한 지 CFG_MARK_MIN 분이 지난 회차에 치움.
# 표시와 치우기 사이에 사용자가 창을 다시 쓰면(유휴 조건이 깨짐) 표시를 지움. 0 치워도 됨(CLOSE_TERMS=1) · 1 건너뜀(REASON·DETAIL)
sweep_ready() {
  local p="$1" idle="$2" at waited
  if ! echo "$prs" | jq -e 'all(.[]; .state == "MERGED")' >/dev/null 2>&1 || { [ -z "$MERGED_REF" ] && [ "$idle" -lt "$CFG_MERGED_LIVE_IDLE_MIN" ]; }; then mark_clear "$p"; REASON=live; return 1; fi
  if [ -n "$MERGED_REF" ]; then CLOSE_TERMS=1; return 0; fi  # PR 병합 즉시 정리: 일하는 워커가 없는 창만 붙은 곳이라 기다리지 않음
  at=$(mark_at "$p")
  if [ -z "$at" ]; then
    mark_set "$p"; REASON=live_marked; DETAIL="PR $PR_LABEL 병합·${idle}분 활동 없음 → 표시함, 다음 회차에 창을 닫고 정리"; return 1
  fi
  waited=$(( (NOW - at) / 60 ))
  if [ "$waited" -lt "$CFG_MARK_MIN" ]; then REASON=live_marked; DETAIL="표시 후 ${waited}분(${CFG_MARK_MIN}분 뒤 정리)"; return 1; fi
  CLOSE_TERMS=1; return 0
}

# evaluate 경로 최근활동ms 살아있는하위수 → 0 후보, 1 건너뜀(REASON·DETAIL)
evaluate() {
  local p="$1" last_ms="$2" kids="$3" br last_c last age prs keep_br hub=0 reopen_after
  REASON="" DETAIL="" PR_LABEL="" UNMERGED_KEPT=0 keep_br=0 PR_DONE=0 PRS_OK=0 prs="" LIVE_TERM=0 CLOSE_TERMS=0
  CLEANUP_REASON=pr_done HUB_CANONICAL="" PATCH_ONLY=0 LOCAL_MERGED_INTO=""
  case "$(basename "$p")" in "$CFG_HUB_PREFIX"*)
    closed_hub "$p" || { REASON=hub; return 1; }
    hub=1; HUB_CANONICAL=$(cd "$p" && pwd -P)
    last_c=$(git -C "$p" log -1 --format=%ct 2>/dev/null || echo 0)
    reopen_after=$((CLOSED_AT + CFG_HUB_REOPEN_GRACE_MIN * 60))
    if [ "$last_ms" -gt $((reopen_after * 1000)) ] || [ "$last_c" -gt "$reopen_after" ]; then
      REASON=hub_reopened; DETAIL="마무리 유예 뒤 활동 — 허브 보존·마무리 목록 해제"
      closed_hub_clear || { N_FAIL=$((N_FAIL + 1)); log "CLOSED_HUBS_FAIL $p — 목록 갱신 실패"; }
      return 1
    fi
    if grep -Fxq -- "$p" "$TMP/terms.tsv.paths" || grep -Fxq -- "$p" "$TMP/live_workers"; then REASON=live; return 1; fi
    ;; esac
  [ -e "$p/.git" ] || { REASON=missing; return 1; }
  case "$PWD/" in "$p"/*) REASON=current; return 1 ;; esac
  [ "$kids" -gt 0 ] && { REASON=children; DETAIL="하위 $kids"; return 1; }
  # .claude/ 는 캐시로 지우므로 그 안 에이전트 작업 공간(git worktree)이 있으면 보존
  [ -n "$(ls -A "$p/.claude/worktrees" 2>/dev/null)" ] && { REASON=children; DETAIL=".claude/worktrees 에 에이전트 작업 공간"; return 1; }
  if grep -Fxq -- "$p" "$TMP/live"; then
    # 창만 붙은 곳(일하는 워커 없음)은 아래에서 PR 이 전부 병합인지 더 봄. 그 밖은 사용 중
    if [ "$CFG_MERGED_LIVE" = 1 ] && ! grep -Fxq -- "$p" "$TMP/live_workers"; then LIVE_TERM=1; else mark_clear "$p"; REASON=live; return 1; fi
  else
    mark_clear "$p"  # 창이 없어진 곳의 옛 표시
  fi
  br=$(git -C "$p" symbolic-ref -q --short HEAD 2>/dev/null) || br=""
  protected_branch "$br" && { REASON=protected; DETAIL="$br"; return 1; }
  if [ "$hub" = 1 ]; then
    [ -n "$br" ] && git -C "$p" show-ref --verify --quiet "refs/heads/$br" || { REASON=unmerged; DETAIL="이름 있는 로컬 브랜치 없음"; return 1; }
    PR_DONE=1; CLEANUP_REASON=hub_closed
    evaluate_pr_done "$p" "$br" || return 1
    DETAIL="hub_closed 마무리 유예 뒤 활동 없음 → PR 조회 생략 branch=$br $PR_DONE_INFO"
    return 0
  fi
  last_c=$(git -C "$p" log -1 --format=%ct 2>/dev/null || echo 0)
  last=$((last_ms / 1000)); [ "$last_c" -gt "$last" ] && last="$last_c"
  age=$(( (NOW - last) / 86400 ))
  # 브랜치가 로컬에 남는 곳(이름 있는 브랜치)은 공간을 지워도 커밋을 잃지 않음 → 미병합·최근 활동이어도 후보(유예 CFG_FRESH_GRACE_MIN 분만 둠)
  keep_br=0; [ -n "$br" ] && git -C "$p" show-ref --verify --quiet "refs/heads/$br" && keep_br=1
  local grace="$CFG_PR_DONE_GRACE_MIN"; [ -z "$MERGED_REF" ] || grace=0  # PR 병합 즉시 정리는 활동 유예 없음
  # PR 이 병합·닫힌 곳은 활동 일수·미커밋을 기다리지 않음(보관 뒤 삭제). 조회 실패·PR 없음·PR 뒤 새 커밋이면 아래 기존 규칙
  if [ "$keep_br" = 1 ] && pr_lookup "$p" "$br"; then
    PRS_OK=1
    if pr_done_check "$p" && [ $(( (NOW - last) / 60 )) -ge "$grace" ]; then
      if [ "$LIVE_TERM" = 1 ]; then sweep_ready "$p" $(( (NOW - last) / 60 )) || return 1; fi
      PR_DONE=1; evaluate_pr_done "$p" "$br"; return $?
    fi
    # PR 없이 병합된 브랜치(로컬 main 병합, 또는 통합 브랜치를 거쳐 dev 에 들어간 카드 브랜치)도 PR 병합과 같게 처리. PR 이 하나라도 있으면 위 PR 규칙만 따름
    if echo "$prs" | jq -e 'length == 0' >/dev/null 2>&1 && { local_merged "$p" || ancestor_merged "$p" "$br"; } && [ $(( (NOW - last) / 60 )) -ge "$grace" ]; then
      PR_LABEL="$MERGE_KIND($LOCAL_MERGED_INTO)"
      if [ "$LIVE_TERM" = 1 ]; then sweep_ready "$p" $(( (NOW - last) / 60 )) || return 1; fi
      PR_DONE=1; evaluate_pr_done "$p" "$br"; return $?
    fi
  fi
  # PR 이 없는데(detached 는 브랜치 PR 이 없음) HEAD 가 기본 브랜치 안이거나 병합된 PR 에 담김: 병합됨.
  # 자기 커밋이 없는 곳(막 만든 빈 브랜치·detached)은 --days 만큼 쉬어야 함. 창이 붙은 곳은 대상 아님(일하는 중일 수 있음)
  if [ "$LIVE_TERM" = 0 ] && { [ -z "$br" ] || echo "$prs" | jq -e 'length == 0' >/dev/null 2>&1; }; then
    local how=""
    if default_merged "$p"; then how=merged_default
    elif via_pr_merged "$p"; then how=merged_pr; fi
    if [ -n "$how" ] && { { own_commits "$p" "$br" && [ $(( (NOW - last) / 60 )) -ge "$grace" ]; } || [ "$age" -ge "$DAYS" ]; }; then
      PR_LABEL="$MERGE_KIND($LOCAL_MERGED_INTO)" PR_DONE=1 CLEANUP_REASON="$how"
      evaluate_pr_done "$p" "$br"; return $?
    fi
  fi
  if [ "$LIVE_TERM" = 1 ]; then mark_clear "$p"; REASON=live; return 1; fi  # 창이 붙은 곳은 위 병합 경로로만 정리
  if [ "$age" -lt "$DAYS" ]; then
    if [ "$keep_br" = 0 ] || [ $(( (NOW - last) / 60 )) -lt "$CFG_FRESH_GRACE_MIN" ]; then REASON=idle; DETAIL="${age}일 전 활동"; return 1; fi
  fi
  classify_changes "$p"
  if [ "$N_REAL" -gt 0 ]; then REASON=dirty; DETAIL="미커밋 ${N_REAL}건(추적 수정 ${N_TRACKED}·미확인 ${N_UNVERIFIED})"; return 1; fi
  if [ -n "$br" ]; then
    [ "$PRS_OK" = 1 ] || pr_lookup "$p" "$br" || { REASON=gh_fail; DETAIL="gh pr list 실패(로그인·네트워크 확인)"; return 1; }
    if echo "$prs" | jq -e 'any(.[]; .state == "OPEN")' >/dev/null; then REASON=pr_open; DETAIL="$PR_LABEL"; return 1; fi
  fi
  # PR 상태와 별개로 현재 HEAD 가 원격에 올라가 있어야 함(병합된 PR 뒤에 쌓은 push 안 한 커밋 보호).
  # 원격 ref 에 없어도 HEAD 가 병합된 PR 의 마지막 커밋과 같으면 원격 브랜치가 지워진 경우라 허용
  if [ "$(git -C "$p" rev-list --count HEAD --not --remotes 2>/dev/null || echo 1)" != 0 ]; then
    head_sha=$(git -C "$p" rev-parse HEAD 2>/dev/null)
    if [ "$keep_br" = 1 ]; then UNMERGED_KEPT=1
    elif [ -z "$PR_LABEL" ] || ! echo "$prs" | jq -e --arg h "$head_sha" 'any(.[]; .state == "MERGED" and .headRefOid == $h)' >/dev/null 2>&1; then
      REASON=unmerged; DETAIL="${PR_LABEL:+PR $PR_LABEL 이후 }origin 에 없는 커밋 있음"; return 1
    fi
  fi
  submodules_clean "$p" || { REASON=submodule; DETAIL="서브모듈 안 미커밋·미push"; return 1; }
  DETAIL="idle=${age}d branch=${br:-detached} pr=${PR_LABEL:--}"
  [ "$UNMERGED_KEPT" = 1 ] && DETAIL="$DETAIL 미병합(브랜치 유지)"
  [ "$N_OUT" -gt 0 ] && DETAIL="$DETAIL 결과물=$N_OUT"
  return 0
}

# 결과물 보관: $TMP/outputs.txt 의 경로를 tar 로 복제한 뒤 항목마다 원본과 byte 단위로 대조(파일 cmp·폴더 diff -r).
# 복사 실패·내용 불일치·보관본에 남는 파일은 모두 1(삭제하지 않음). 성공하면 ARCHIVED_FILES 에 파일 수
# 원본·보관본 폴더가 파일 수·내용까지 같으면 0. diff -r 은 이름 바이트로 짝을 지어, tar 가 한글 이름을 NFC→NFD 로 바꿔 푼 보관본(APFS 는 같은 이름으로 취급)을
# 오탐함(11-16 TestResults 한글 파일 2곳 archive_fail). 어긋나면 경로 조회(정규화 무시)로 파일마다 직접 대조
tree_same() {
  local s="$1" d="$2" f
  diff -rq "$s" "$d" >/dev/null 2>&1 && return 0
  [ "$(count_files "$s")" = "$(count_files "$d")" ] || return 1
  while IFS= read -r -d '' f; do
    f="${f#"$s"/}"
    if [ -L "$s/$f" ]; then [ "$(readlink "$s/$f")" = "$(readlink "$d/$f" 2>/dev/null)" ] || return 1
    else [ -f "$d/$f" ] && [ ! -L "$d/$f" ] && cmp -s -- "$s/$f" "$d/$f" || return 1; fi
  done < <(find "$s" \( -type f -o -type l \) -print0)
  return 0
}
archive_outputs() { # 작업공간 보관폴더 [목록(기본 결과물)] [verify: 복제 없이 대조만]
  local p="$1" dest="$2" list="${3:-$TMP/outputs.txt}" mode="${4:-}" e src n total=0
  ARCHIVED_FILES=0
  [ -s "$list" ] || return 0
  if [ "$mode" != verify ]; then
    mkdir -p "$dest" || { log "ARCHIVE_MISMATCH 보관 폴더 생성 실패 → $dest"; return 1; }
    (cd "$p" && tar -cf - -T "$list") 2>/dev/null | tar -xf - -C "$dest" 2>/dev/null || { log "ARCHIVE_MISMATCH 복제 실패 → $dest"; return 1; }
  fi
  while IFS= read -r e; do
    e="${e%/}"; src="$p/$e"
    if [ -L "$src" ]; then [ "$(readlink "$src")" = "$(readlink "$dest/$e" 2>/dev/null)" ] || { log "ARCHIVE_MISMATCH $e 링크가 다름"; return 1; }; n=1
    elif [ -d "$src" ]; then tree_same "$src" "$dest/$e" || { log "ARCHIVE_MISMATCH $e 원본 $(count_files "$src")개와 보관본의 내용·파일 수가 다름"; return 1; }; n=$(count_files "$src")
    elif [ -f "$src" ]; then cmp -s "$src" "$dest/$e" || { log "ARCHIVE_MISMATCH $e 원본과 보관본의 내용이 다름"; return 1; }; n=1
    else log "ARCHIVE_MISMATCH $e 원본이 사라짐"; return 1; fi
    total=$((total + n)); [ "$mode" = verify ] || log "ARCHIVE $e 파일 $n → $dest/$e"
  done < "$list"
  ARCHIVED_FILES=$total
  return 0
}
# 보관 대상 미리보기(dry-run 용)
preview_outputs() { tr '\n' ',' < "$TMP/outputs.txt" | sed 's/,$//'; }
# 허브 폴더 coord-<slug>-hub → slug. 부모가 없으면 _none
hub_slug() { local b; [ -n "$1" ] || { echo _none; return; }; b=$(basename "$1"); b="${b#"$CFG_HUB_PREFIX"}"; echo "${b%-hub}"; }
# 허브 색인에 한 줄(시각·작업 공간·보관 경로·파일 수). 실패해도 삭제 결과에 영향 없음
inbox_add() { # 부모경로 이름 보관경로 파일수
  local slug; slug=$(hub_slug "$1")
  mkdir -p "$CFG_INBOX" && printf '%s\t%s\t%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S')" "$2" "$3" "$4" >> "$CFG_INBOX/$slug.tsv" \
    && log "INBOX $slug $2 파일 $4" || log "INBOX_FAIL $CFG_INBOX/$slug.tsv 기록 실패(권한 확인). 보관본은 남음"
}

# PR 닫힘 보관 폴더 <archive>/<폴더>-<YYYYMMDD-HHMM>(같은 분에 이미 있으면 -2, -3 …)
pr_done_dest() {
  local base n=1 d root="$CFG_ARCHIVE"
  ! keeps_sources || root="$CFG_BACKUP"
  base="$root/$(basename "$1")-$(date '+%Y%m%d-%H%M')"; d="$base"
  while [ -e "$d" ]; do n=$((n + 1)); d="$base-$n"; done
  printf '%s\n' "$d"
}
# 보관본이 지금 작업 공간과 같으면 0: 목록·patch 두 개·파일 수·바이트·내용. 다르면 지우지 않음(보관 뒤 생긴 변경은 보관본에 없음)
verify_full() {
  local p="$1" dest="$2" src dst
  classify_changes "$p" || { log "ARCHIVE_MISMATCH 변경 목록을 못 읽음"; return 1; }
  build_full_list
  if [ "$PATCH_ONLY" = 1 ]; then cmp -s "$TMP/all.txt" "$dest/dropped.txt" || { log "ARCHIVE_MISMATCH 보관 뒤 버릴 목록이 바뀜 → $dest"; return 1; }; : > "$TMP/all.txt"; fi
  cmp -s "$TMP/all.txt" "$dest/list.txt" || { log "ARCHIVE_MISMATCH 보관 뒤 미커밋 목록이 바뀜 → $dest"; return 1; }
  git -C "$p" diff --binary HEAD 2>/dev/null | cmp -s - "$dest/tracked.patch" || { log "ARCHIVE_MISMATCH tracked.patch 가 지금 추적 변경과 다름"; return 1; }
  git -C "$p" diff --binary --cached 2>/dev/null | cmp -s - "$dest/staged.patch" || { log "ARCHIVE_MISMATCH staged.patch 가 지금 스테이징과 다름"; return 1; }
  src=$(list_stats "$p" "$TMP/all.txt"); dst=$(list_stats "$dest/files" "$TMP/all.txt")
  [ "$src" = "$dst" ] || { log "ARCHIVE_MISMATCH 파일 수·바이트 불일치 원본 $src 보관 $dst"; return 1; }
  archive_outputs "$p" "$dest/files" "$TMP/all.txt" verify || return 1
  ARCHIVE_STATS="$src"
}
# 미커밋 전부 보관: patch·상태·메타는 dest 바로 아래, 파일은 dest/files/<원래 경로>. 대조까지 통과해야 0
archive_all() {
  local p="$1" dest="$2" br
  br=$(git -C "$p" symbolic-ref -q --short HEAD 2>/dev/null)
  mkdir -p "$dest/files" || { log "ARCHIVE_MISMATCH 보관 폴더 생성 실패 → $dest"; return 1; }
  # patch 만 보관: 버리는 결과물 이름만 dropped.txt 에 남기고 파일은 복제하지 않음
  if [ "$PATCH_ONLY" = 1 ]; then cp "$TMP/all.txt" "$dest/dropped.txt" && : > "$TMP/all.txt" || return 1; fi
  cp "$TMP/all.txt" "$dest/list.txt" \
    && git -C "$p" diff --binary HEAD > "$dest/tracked.patch" 2>/dev/null \
    && git -C "$p" diff --binary --cached > "$dest/staged.patch" 2>/dev/null \
    && git -C "$p" status --porcelain=v1 --untracked-files=all > "$dest/status.txt" 2>/dev/null \
    && printf 'path\t%s\nbranch\t%s\nhead\t%s\npr\t%s\nat\t%s\nrestore\tgit worktree add <경로> %s && git -C <경로> apply --binary tracked.patch && cp -R files/. <경로>/ (staged.patch 는 스테이징했던 부분 기록)\n' \
      "$p" "$br" "$(git -C "$p" rev-parse HEAD 2>/dev/null)" "$PR_LABEL" "$(date '+%Y-%m-%dT%H:%M:%S')" "$br" > "$dest/meta.txt" \
    || { log "ARCHIVE_MISMATCH patch·상태 기록 실패 → $dest"; return 1; }
  archive_outputs "$p" "$dest/files" "$TMP/all.txt" || return 1
  verify_full "$p" "$dest" || return 1
  log "ARCHIVE_OK 파일 수·바이트 ${ARCHIVE_STATS} 일치, tracked.patch $(wc -c < "$dest/tracked.patch" | tr -d ' ')바이트 → $dest"
}
remove_pr_done() {
  local p="$1" dest="$2" out
  out=$(orca worktree rm --worktree "path:$p" --json 2>&1) && return 0
  if printf '%s' "$out" | grep -Eiq -- "$CFG_RM_DIRTY_RE" || printf '%s' "$out" | grep -Eq -- "$CFG_RM_DIRTY_STATUS_RE"; then
    # 미커밋 거부: 보관 뒤 바뀐 것이 없음을 다시 확인한 뒤에만 강제 삭제
    verify_full "$p" "$dest" || return 1
    log "RM_RETRY_FORCE PR 닫힘·보관본 대조 일치(${ARCHIVE_STATS}) → --force"
    orca worktree rm --worktree "path:$p" --force --json >/dev/null 2>&1 && return 0
  fi
  log "RM_FAIL $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-200)"
  return 1
}

remove_ws() {
  local p="$1" dest="$2" out path
  classify_changes "$p"
  [ "$N_REAL" = 0 ] || return 1
  # 판정 뒤 새로 생긴 결과물도 지우기 전에 보관·대조(복제는 되풀이해도 같은 결과)
  archive_outputs "$p" "$dest" || return 1
  while IFS= read -r path; do
    git -C "$p" -c core.autocrlf=false checkout -- "$path" >/dev/null 2>&1 || return 1
  done < "$TMP/licenses.txt"
  cp "$TMP/noise.txt" "$TMP/noise0.txt"
  out=$(orca worktree rm --worktree "path:$p" --json 2>&1) && return 0
  # 거부 사유가 미커밋 변경 계열일 때만 force. 잠금·사용 중 같은 다른 사유는 우회하지 않음.
  if printf '%s' "$out" | grep -Eiq -- "$CFG_RM_DIRTY_RE" || printf '%s' "$out" | grep -Eq -- "$CFG_RM_DIRTY_STATUS_RE"; then
    # 혼합 줄바꿈 index 와 eol=lf 속성은 checkout 후에도 dirty. 강제 삭제 전 보관·변경 재확인 필요.
    classify_changes "$p"
    [ "$N_REAL" = 0 ] || return 1
    cp "$TMP/outputs.txt" "$TMP/outputs0.txt"
    archive_outputs "$p" "$dest" || return 1
    classify_changes "$p"
    # 기존 부산물은 허용, 거부 뒤 새로 생긴 부산물·보관 뒤 새로 생긴 결과물은 차단
    [ "$N_REAL" = 0 ] && [ -z "$(sort "$TMP/noise.txt" | comm -13 <(sort "$TMP/noise0.txt") -)" ] && cmp -s "$TMP/outputs0.txt" "$TMP/outputs.txt" && submodules_clean "$p" || return 1
    if [ "$N_LIC" -gt 0 ] || [ "$N_OUT" -gt 0 ] || [ "$N_NOISE" -gt 0 ] || [ -f "$p/.gitmodules" ]; then
      log "RM_RETRY_FORCE 보관 파일 수 일치·실변경 0·새 부산물 0·서브모듈 clean 확인, LICENSE ${N_LIC}건·결과물 ${N_OUT}건 → --force"
      orca worktree rm --worktree "path:$p" --force --json >/dev/null 2>&1 && return 0
    fi
  fi
  log "RM_FAIL $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-200)"
  return 1
}
release_workers() { # 이 워크스페이스에 붙었던 쉬는 워커 기록 정리(기록 정리 실패는 삭제 결과에 영향 없음)
  local p="$1" d st h wp
  while IFS=$'\t' read -r d st h wp; do
    [ "$wp" = "$p" ] && [ "$st" = reclaimable ] || continue
    if orca orchestration worker-release --dispatch "$d" --json >/dev/null 2>&1; then log "WORKER_RELEASE $d"; else log "WORKER_RELEASE_FAIL $d (워커 기록은 Orca 가 자동 해제)"; fi
  done < "$TMP/workers.tsv"
}

# create_worker_ws.sh 의 부모 연결이 경합으로 빠지면(11-13 실측) 허브 하위가 아닌 채 남음. 같은 티켓(LRM-n)을 가진 다른 작업 공간들의
# 부모 허브가 하나로 정해지면 그 허브에 연결하고, 근거가 없거나 허브가 갈리면 연결하지 않고 경고만 남김. 전체 점검에서만 실행(--only·--path·--parent 제외)
adopt_orphans() {
  echo "$WL" | jq -r --arg root "$CFG_ROOT/$CFG_GAME_REPO_DIR/" --arg hub "$CFG_HUB_PREFIX" --arg tre "$CFG_TICKET_RE" '
    ([.result.worktrees[] | .path as $pp | (.childWorktreeIds // [])[] | {key: ., value: $pp}] | from_entries) as $par
    | def base: split("/") | last;
    def ticket: ([.displayName, .branch, (.path | base)] | map(. // "") | join(" ") | capture("(?<t>" + $tre + ")") | .t) // "";
    [.result.worktrees[] | {id, path, t: ticket, par: ($par[.id] // "")}] as $all
    | $all[] | select((.path | startswith($root)) and (.path | base | startswith($hub) | not) and .par == "" and .t != "") as $o
    | [$all[] | select(.t == $o.t and .par != "" and (.par | base | startswith($hub))) | .par] | unique as $hubs
    | [$o.path, $o.t, ($hubs | join(","))] | @tsv' | while IFS=$'\t' read -r op ot oh; do
    [ -n "$op" ] || continue
    case "$oh" in
      "") log "WARN_NO_PARENT ${op#"$CFG_ROOT"/} — 부모 없음, 같은 티켓($ot) 작업 공간에서 허브 근거를 못 찾아 연결 안 함"
          echo "⚠️ 부모 없는 작업 공간: $op — 허브를 정해 수동 연결: orca worktree set --worktree path:$op --parent-worktree path:<허브 경로>" >&2 ;;
      *,*) log "WARN_PARENT_SPLIT ${op#"$CFG_ROOT"/} — 같은 티켓($ot) 작업 공간의 허브가 갈려 연결 안 함: $oh"
          echo "⚠️ 부모 없는 작업 공간: $op — 같은 티켓($ot)의 허브가 여럿($oh). 하나를 골라 수동 연결: orca worktree set --worktree path:$op --parent-worktree path:<허브 경로>" >&2 ;;
      *)  if [ "$APPLY" = 0 ]; then log "ADOPT_CANDIDATE ${op#"$CFG_ROOT"/} → ${oh#"$CFG_ROOT"/} (티켓 $ot, 시험이라 연결 안 함)"
          elif orca worktree set --worktree "path:$op" --parent-worktree "path:$oh" --json >/dev/null 2>&1; then
            log "ADOPT ${op#"$CFG_ROOT"/} → ${oh#"$CFG_ROOT"/} (같은 티켓 $ot 의 부모 허브)"
            echo "⚠️ 부모 없던 작업 공간을 같은 티켓($ot) 허브에 연결함: $op → $oh" >&2
          else log "ADOPT_FAIL ${op#"$CFG_ROOT"/} → $oh — orca worktree set 실패, 수동 연결 필요"
            echo "⚠️ 부모 연결 실패: orca worktree set --worktree path:$op --parent-worktree path:$oh" >&2; fi ;;
    esac
  done
}
[ -n "$ONLY$ONLYPATH$PARENT" ] || adopt_orphans

: > "$TMP/skips"; : > "$TMP/items.jsonl"; : > "$TMP/keepcode.jsonl"; : > "$TMP/failed.txt"
N_CAND=0 N_CAND_OUT=0 N_DEL=0 N_DEL_OUT=0 N_FAIL=0 FREED_KB=0 CAND_KB=0 N_PRDONE=0 N_HUBCLOSED=0 N_MERGEDDEF=0 N_MERGEDPR=0
# 작업 공간별 결과 한 줄(--json 의 items). 판정: skip·candidate·deleted·failed
item() { jq -nc --arg n "$name" --arg p "$p" --arg v "$1" --arg r "$2" --arg d "$3" '{name:$n,path:$p,verdict:$v,reason:$r,detail:$d}' >> "$TMP/items.jsonl"; }
log "START root=$CFG_ROOT days=$DAYS only=${ONLY:--} path=${ONLYPATH:--} parent=${PARENT:--} merged_ref=${MERGED_REF:--}"

# 등록되지 않은 폴더(Orca 밖)는 건드리지 않고 사유만 셈. 한 곳·한 허브만 보는 호출에서는 생략
[ -n "$ONLYPATH$PARENT" ] || for d in "$CFG_ROOT"/*/*/; do
  d="${d%/}"; [ -d "$d" ] || continue
  { [ -e "$d/.git" ] && ! grep -Fxq -- "$d" "$TMP/registered"; } && { echo not_orca >> "$TMP/skips"; log "SKIP not_orca ${d#"$CFG_ROOT"/}"; }
done

# 한 곳의 판정·보관·삭제. 호출 쪽이 place_lock 을 잡고 부름(전역 p·parent·last_ms·kids·name 사용)
process_place() {
  name="${p#"$CFG_ROOT"/}"
  if ! evaluate "$p" "$last_ms" "$kids"; then
    echo "$REASON" >> "$TMP/skips"; log "SKIP $REASON $name ${DETAIL:+— $DETAIL}"
    item skip "$REASON" "$DETAIL"
    [ "$REASON" = dirty ] && [ "$N_NOISE$N_LIC" != 00 ] && log "NOISE $name 부산물 ${N_NOISE}건·줄바꿈만 ${N_LIC}건은 제외하고 셈"
    if [ "$REASON" = dirty ] || [ "$REASON" = merged_keep ]; then
      log "KEEP_CODE $name 추적 수정 ${N_TRACKED}·미확인 ${N_UNVERIFIED}: $(head -n "$CFG_KEEP_CODE_LOG_MAX" "$TMP/keep.txt" | tr '\n' ',' | sed 's/,$//')"
      jq -nc --arg n "$name" --argjson t "$N_TRACKED" --argjson u "$N_UNVERIFIED" --rawfile f "$TMP/keep.txt" --argjson max "$CFG_KEEP_CODE_LOG_MAX" \
        '{name:$n, tracked:$t, unverified:$u, files:($f | split("\n") | map(select(length > 0)) | .[:$max])}' >> "$TMP/keepcode.jsonl"
    fi
    return 0
  fi
  N_CAND=$((N_CAND + 1)); [ "$N_OUT" -gt 0 ] && N_CAND_OUT=$((N_CAND_OUT + 1))
  size_kb=$(du -sk "$p" 2>/dev/null | cut -f1); size_kb="${size_kb:-0}"; CAND_KB=$((CAND_KB + size_kb))
  if [ "$PR_DONE" = 1 ]; then process_pr_done; return 0; fi
  if [ "$N_NOISE$N_LIC" != 00 ]; then
    log "NOISE $name 미커밋 0 으로 친 부산물 ${N_NOISE}건·줄바꿈만 ${N_LIC}건"
    head -n "$CFG_NOISE_LOG_MAX" "$TMP/noise.txt" | while IFS= read -r l; do log "NOISE   $l"; done
    extra=$(( $(wc -l < "$TMP/noise.txt" | tr -d ' ') - CFG_NOISE_LOG_MAX )); [ "$extra" -gt 0 ] && log "NOISE   …외 ${extra}건"
  fi
  if [ "$APPLY" = 0 ]; then
    log "CANDIDATE $name $DETAIL size=$(human "$size_kb") 보관예정=[$(preview_outputs "$p")]"
    item candidate ok "$DETAIL"
    return 0
  fi
  dest="$CFG_ARCHIVE/$(dirname "$name")/$(basename "$name")"
  ARCHIVED_FILES=0
  if ! archive_outputs "$p" "$dest"; then echo archive_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); log "SKIP archive_fail $name — 보관 복제·대조 실패, 삭제 안 함(디스크 여유 확인)"; echo "$name" >> "$TMP/failed.txt"; item failed archive_fail "보관 복제·대조 실패"; return 0; fi
  if remove_ws "$p" "$dest"; then
    N_DEL=$((N_DEL + 1)); FREED_KB=$((FREED_KB + size_kb)); [ "$N_OUT" -gt 0 ] && N_DEL_OUT=$((N_DEL_OUT + 1))
    log "DELETE $name $DETAIL size=$(human "$size_kb") 보관파일=$ARCHIVED_FILES (브랜치는 유지)"
    item deleted ok "$DETAIL 보관파일=$ARCHIVED_FILES"
    [ "$ARCHIVED_FILES" -gt 0 ] && inbox_add "$parent" "$name" "$dest" "$ARCHIVED_FILES"
    release_workers "$p"
  else
    echo rm_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); log "SKIP rm_fail $name — orca worktree rm 거부, 보관본은 남음"
    echo "$name" >> "$TMP/failed.txt"; item failed rm_fail "orca worktree rm 거부"
  fi
}
# PR 닫힘 즉시 정리 후보의 보관·삭제(process_place 에서 부름)
process_pr_done() {
  local context="PR 닫힘"
  [ "$CLEANUP_REASON" != hub_closed ] || context="마무리 허브"
  [ "$CLEANUP_REASON" != merged_default ] || context="기본 브랜치 포함"
  [ "$CLEANUP_REASON" != merged_pr ] || context="병합 PR 포함"
  case "$CLEANUP_REASON" in hub_closed) N_HUBCLOSED=$((N_HUBCLOSED + 1)) ;; merged_default) N_MERGEDDEF=$((N_MERGEDDEF + 1)) ;; merged_pr) N_MERGEDPR=$((N_MERGEDPR + 1)) ;; *) N_PRDONE=$((N_PRDONE + 1)) ;; esac
  if [ "$APPLY" = 0 ]; then
    log "CANDIDATE $name $DETAIL size=$(human "$size_kb")"
    item candidate "$CLEANUP_REASON" "$DETAIL"
    return 0
  fi
  if [ "$CLOSE_TERMS" = 1 ]; then
    # 창을 먼저 닫음: 열려 있으면 보관 뒤에 파일이 바뀔 수 있고 orca 가 삭제를 거부함
    if orca terminal close --worktree "path:$p" --all --json >/dev/null 2>&1; then
      log "TERM_CLOSE $name — $([ -n "$MERGED_REF" ] && echo "PR 병합 즉시 정리(일하는 워커 없음)" || echo "PR 병합·표시 뒤 한 회차 지남"), 붙어 있던 창을 닫음"
    else
      echo term_close_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); log "SKIP term_close_fail $name — 창 닫기 실패, 삭제 안 함(orca terminal close 확인)"
      echo "$name" >> "$TMP/failed.txt"; item failed term_close_fail "창 닫기 실패"; return 0
    fi
  fi
  dest=$(pr_done_dest "$p")
  if ! archive_all "$p" "$dest"; then
    echo archive_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); log "SKIP archive_fail $name — $context 보관·대조 실패, 삭제 안 함(보관본 $dest 확인)"
    echo "$name" >> "$TMP/failed.txt"; item failed archive_fail "$context 보관·대조 실패"; return 0
  fi
  if remove_pr_done "$p" "$dest"; then
    N_DEL=$((N_DEL + 1)); FREED_KB=$((FREED_KB + size_kb))
    log "DELETE $name $DETAIL size=$(human "$size_kb") 보관=$dest (브랜치는 유지)"
    item deleted "$CLEANUP_REASON" "$DETAIL 보관=$dest"
    if [ "$CLEANUP_REASON" = hub_closed ] && ! closed_hub_clear; then
      N_FAIL=$((N_FAIL + 1)); log "CLOSED_HUBS_FAIL $name — 삭제 완료, 마무리 목록 갱신 실패"
    fi
    inbox_add "$parent" "$name" "$dest" "${ARCHIVE_STATS% *}"
    release_workers "$p"
    mark_clear "$p"
  else
    echo rm_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); log "SKIP rm_fail $name — $context 정리 중 삭제 거부·보관 뒤 변경, 보관본은 남음($dest)"
    echo "$name" >> "$TMP/failed.txt"; item failed rm_fail "$context 정리 중 삭제 거부"
  fi
}
while IFS=$'\t' read -r p last_ms kids parent; do
  [ -n "$p" ] || continue
  [ -z "$ONLY" ] || case "$p" in *"$ONLY"*) ;; *) continue ;; esac
  [ -z "$ONLYPATH" ] || [ "$p" = "$ONLYPATH" ] || continue
  [ -z "$PARENT" ] || [ "$parent" = "$PARENT" ] || continue
  name="${p#"$CFG_ROOT"/}"
  # 곳마다 잠그고 풀어 --path 가 전체 실행 사이에 끼어들 수 있게 함. 잠금 안에서 판정하므로 다른 실행이 먼저 지운 곳은 missing 으로 건너뜀
  if ! place_lock "$p"; then
    echo lock_busy >> "$TMP/skips"; log "SKIP lock_busy $name — 같은 곳을 다른 실행이 ${CFG_PLACE_LOCK_WAIT}초 넘게 처리 중"; item skip lock_busy "다른 실행이 처리 중"; continue
  fi
  process_place
  place_unlock
done < "$TMP/rows.tsv"

# Orca 가 모르는 곳이라 창·워커 정보가 없음 → 조건을 좁힘: 로컬 병합·미커밋 0(미추적 포함)·프로세스 cwd 없음·유휴. 브랜치는 유지
plain_skip() { echo "$1" >> "$TMP/skips"; log "SKIP $1 $name${2:+ — $2}"; item skip "$1" "${2:-}"; }
sweep_plain() {
  local d="$1" br last_c
  name="plain:${d#"$HOME"/}" p="$d"
  [ -f "$d/.git" ] || return 0                                        # 메인 체크아웃(.git 폴더)·비저장소는 대상 아님
  grep -Fxq -- "$d" "$TMP/registered" && return 0                     # Orca 등록 곳은 위 본 경로가 맡음
  case "$PWD/" in "$d"/*) plain_skip current; return 0 ;; esac
  br=$(git -C "$d" symbolic-ref -q --short HEAD 2>/dev/null) || { plain_skip unmerged "detached HEAD"; return 0; }
  protected_branch "$br" && { plain_skip protected "$br"; return 0; }
  local_merged "$d" || { plain_skip unmerged "$br 이 ${CFG_MERGE_BASES// /·} 어디에도 병합 안 됨"; return 0; }
  [ -z "$(git -C "$d" status --porcelain 2>/dev/null)" ] || { plain_skip dirty "미커밋·미추적 있음"; return 0; }
  last_c=$(git -C "$d" log -1 --format=%ct 2>/dev/null || echo 0)
  if [ $(( (NOW - last_c) / 60 )) -lt "$CFG_PLAIN_IDLE_MIN" ] || [ -n "$(find "$d" -path "$d/.git" -prune -o -type f -mmin -"$CFG_PLAIN_IDLE_MIN" -print -quit 2>/dev/null)" ]; then
    plain_skip idle "${CFG_PLAIN_IDLE_MIN}분 안에 활동"; return 0
  fi
  lsof -a -d cwd -Fn 2>/dev/null | grep -Eq "^n$(printf '%s' "$d" | sed 's/[][\.*^$+?(){}|]/\\&/g')(/|\$)" && { plain_skip live "이 폴더에서 도는 프로세스 있음"; return 0; }
  N_CAND=$((N_CAND + 1))
  if [ "$APPLY" = 0 ]; then log "CANDIDATE $name 로컬병합($LOCAL_MERGED_INTO) branch=$br"; item candidate local_merged "$br"; return 0; fi
  if git -C "$d" worktree remove -- "$d" 2>>"$CFG_LOG"; then
    N_DEL=$((N_DEL + 1)); log "DELETE $name 로컬병합($LOCAL_MERGED_INTO) branch=$br (브랜치는 유지)"; item deleted local_merged "$br"
  else
    echo rm_fail >> "$TMP/skips"; N_FAIL=$((N_FAIL + 1)); echo "$name" >> "$TMP/failed.txt"
    log "SKIP rm_fail $name — git worktree remove 거부"; item failed rm_fail "git worktree remove 거부"
  fi
}
[ -n "$ONLYPATH$PARENT" ] || for r in $CFG_PLAIN_ROOTS; do
  for d in "$r"/*/; do
    d="${d%/}"; [ -d "$d" ] || continue
    [ -z "$ONLY" ] || case "$d" in *"$ONLY"*) ;; *) continue ;; esac
    sweep_plain "$d"
  done
done

label() { case "$1" in
  hub) echo 허브 ;; hub_reopened) echo 허브재개 ;; current) echo 현재작업 ;; children) echo 하위있음 ;; live) echo 터미널·워커 ;; idle) echo 최근활동 ;; dirty) echo 미커밋 ;; merged_keep) echo 병합·작업물보존 ;;
  pr_open) echo PR열림 ;; unmerged) echo 미병합 ;; gh_fail) echo PR조회실패 ;; protected) echo 보호브랜치 ;; submodule) echo 서브모듈 ;;
  not_orca) echo 미등록 ;; missing) echo 폴더없음 ;; archive_fail) echo 보관실패 ;; lock_busy) echo 잠금대기 ;; rm_fail) echo 삭제실패 ;;
  archive_big) echo 보관과대 ;; unity_open) echo Unity열림 ;; live_marked) echo 정리예정 ;; term_close_fail) echo 창닫기실패 ;; *) echo "$1" ;; esac; }
SKIP_TXT=$(sort "$TMP/skips" | uniq -c | while read -r n r; do printf '%s %s·' "$(label "$r")" "$n"; done | sed 's/·$//')
N_SKIP=$(wc -l < "$TMP/skips" | tr -d ' ')
N_KEEP_CODE=$(wc -l < "$TMP/keepcode.jsonl" | tr -d ' ')
if [ "$APPLY" = 1 ]; then RESULT="삭제 ${N_DEL}개(결과물만 ${N_DEL_OUT}개)·줄인 용량 $(human "$FREED_KB")"; else RESULT="삭제 후보 ${N_CAND}개(결과물만 ${N_CAND_OUT}개)·예상 용량 $(human "$CAND_KB")(시험, 삭제 없음)"; fi
[ "$N_PRDONE" -gt 0 ] && RESULT="$RESULT · PR 닫힘 즉시 정리 ${N_PRDONE}개"
[ "$N_MERGEDDEF" -gt 0 ] && RESULT="$RESULT · PR 없이 기본 브랜치 포함 정리 ${N_MERGEDDEF}개"
[ "$N_MERGEDPR" -gt 0 ] && RESULT="$RESULT · 다른 브랜치 PR 로 병합 정리 ${N_MERGEDPR}개"
[ "$N_HUBCLOSED" -gt 0 ] && RESULT="$RESULT · 허브 마무리 정리 ${N_HUBCLOSED}개"
log "END $RESULT 건너뜀 ${N_SKIP}곳: ${SKIP_TXT:-없음} (코드 변경으로 보존 ${N_KEEP_CODE}곳)"

if [ "$JSON" = 1 ]; then
  jq -n --arg mode "$MODE" --argjson cand "$N_CAND" --argjson candout "$N_CAND_OUT" --argjson del "$N_DEL" --argjson delout "$N_DEL_OUT" --argjson fail "$N_FAIL" --argjson freed "$FREED_KB" --argjson candkb "$CAND_KB" \
    --argjson skips "$(sort "$TMP/skips" | uniq -c | awk '{printf "%s\"%s\":%d", (n++ ? "," : "{"), $2, $1} END{print n ? "}" : "{}"}')" \
    --slurpfile keep "$TMP/keepcode.jsonl" --slurpfile items "$TMP/items.jsonl" \
    '{mode:$mode, candidates:$cand, candidates_outputs_only:$candout, deleted:$del, deleted_outputs_only:$delout, failed:$fail, freed_kb:$freed, candidate_kb:$candkb, skipped:$skips, keep_code:$keep, items:$items}'
fi

# Slack: 삭제 또는 지난번과 다른 실패만 전송함. 미리보기의 영구 쓰기 방지.
# 30분마다 도는 실삭제에서 같은 실패가 반복돼도 다시 보내지 않도록 실패 목록을 .ws_gc.lastfail 에 남겨 대조함. 전송 실패는 정리 결과에 영향 없음
FAIL_SIG=$(sort -u "$TMP/failed.txt" | tr '\n' ',')
SEND=0
if [ "$APPLY" = 1 ]; then
  [ "$N_DEL" -gt 0 ] && SEND=1
  if [ "$N_FAIL" -gt 0 ] && [ "$FAIL_SIG" != "$(cat "$CFG_ARCHIVE/.ws_gc.lastfail" 2>/dev/null)" ]; then SEND=1; fi
  [ -n "$ONLYPATH$PARENT" ] || printf '%s' "$FAIL_SIG" > "$CFG_ARCHIVE/.ws_gc.lastfail"
fi
if [ "$SLACK" = 1 ] && [ "$SEND" = 1 ]; then
  TITLE="워크스페이스 자동 정리 완료"
  MSG="$TITLE"$'\n\n'"• 결과: $RESULT, 건너뜀 ${N_SKIP}곳(${SKIP_TXT:-없음})"
  [ "$N_KEEP_CODE" -gt 0 ] && MSG="$MSG"$'\n'"• 코드 변경이 있어 남긴 곳 ${N_KEEP_CODE}곳(허브가 커밋 또는 정리)"
  [ "$N_FAIL" -gt 0 ] && MSG="$MSG"$'\n'"• 삭제 못 한 곳 ${N_FAIL}곳(보관본은 남음)"
  if [ -x "$CFG_NOTIFY" ] || command -v "$CFG_NOTIFY" >/dev/null 2>&1; then
    "$CFG_NOTIFY" --tag "$CFG_SLACK_TAG" --kind progress --from ws_gc --state "${FAIL_SIG:-ok}" "$MSG" >/dev/null 2>&1 && log "SLACK sent" || log "SLACK_FAIL 전송 실패(토큰·네트워크 확인). 정리 결과는 유효"
  else log "SLACK_SKIP 전송 스크립트 없음: $CFG_NOTIFY"; fi
fi
[ "$N_FAIL" -eq 0 ] || exit 1
exit 0
