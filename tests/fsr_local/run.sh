#!/usr/bin/env bash
# fsr-local 검증. 임시 폴더의 가짜 원본 저장소·가짜 Unity 프로젝트만 씀(네트워크·실제 캐시 안 건드림).
# 확인: 사본 손질(업데이트 확인 제거·UNITY_EDITOR 전용), on/off/status 왕복과 반복 실행, git status 무변화,
#       공유 info/exclude, 거절 조건(에디터 열림·남의 폴더·이미 설치된 FSR·추적 파일), 종료 코드
set -uo pipefail

REPO=$(cd "$(dirname "$0")/../.." && pwd -P)
CLI=${FSR_LOCAL_BIN:-$REPO/tools/fsr-local/fsr-local}
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else ko "$name" "$*"; fi; }

SB=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/cc-fsr.XXXXXX")" && pwd -P)
HOLDER=""
trap '[ -n "$HOLDER" ] && kill "$HOLDER" 2>/dev/null; rm -rf "${SB:?}"' EXIT
export GIT_CONFIG_GLOBAL="$SB/gitconfig" GIT_CONFIG_SYSTEM=/dev/null
printf '[user]\n name = t\n email = t@example.invalid\n[init]\n defaultBranch = main\n' > "$GIT_CONFIG_GLOBAL"

run() { out=$("$CLI" "$@" 2>&1); rc=$?; }
expect() { [ "$rc" = "$2" ] && [[ $out == *"$3"* ]] && ok "$1" || ko "$1" "rc=$rc $out"; }

# ── 가짜 원본: 손질 대상 모양만 흉내 ──
UP="$SB/upstream"; A="$UP/Assets"
mkdir -p "$A/Plugins/Harmony" "$A/Plugins/Roslyn" "$A/Scripts/Editor" "$A/Scripts/Runtime" "$A/Tests"
touch "$A/LICENSE.md" "$A/LICENSE.md.meta" "$A/Plugins.meta" "$A/Scripts.meta" "$A/Tests/T.cs"
cat > "$A/Scripts/Editor/FastScriptReloadWelcomeScreen.cs" <<'CS'
class Init {
    static Init() {
        HandleUnityStartup(
            () => Open(),
            Url(userId),
            (isFirstRun) =>
            {
                Migrate();
            }
        );

        InitCommon();
    }
    static void InitCommon() {
        EnsureUserAwareOfAutoRefresh();
    }
    private static void EnsureUserAwareOfAutoRefresh() { }
}
CS
echo '{"name":"FastScriptReload.Editor","includePlatforms":["Editor"]}' > "$A/Scripts/Editor/E.asmdef"
echo '{"name":"FastScriptReload.Runtime","includePlatforms":[],"defineConstraints":["UNITY_EDITOR || LiveScriptReload_IncludeInBuild_Enabled"]}' \
  > "$A/Scripts/Runtime/FastScriptReload.Runtime.asmdef"
meta() { printf 'fileFormatVersion: 2\nguid: %s\nPluginImporter:\n%b  isPreloaded: 0\n' "$2" "$3" > "$1"; }
echo dll > "$A/Plugins/Harmony/0Harmony.dll"
meta "$A/Plugins/Harmony/0Harmony.dll.meta" a1 "  defineConstraints:\n  - UNITY_EDITOR || LiveScriptReload_IncludeInBuild_Enabled\n"
echo dll > "$A/Plugins/Roslyn/Unsafe.dll"
meta "$A/Plugins/Roslyn/Unsafe.dll.meta" a2 "  defineConstraints:\n  - UNITY_2021_1_OR_NEWER\n"
echo dll > "$A/Plugins/Roslyn/Bare.dll"
meta "$A/Plugins/Roslyn/Bare.dll.meta" a3 "  defineConstraints: []\n"
git -C "$UP" init -q && git -C "$UP" add -A && git -C "$UP" commit -qm up
export LRM_FSR_SOURCE="$UP" LRM_FSR_HOME="$SB/cache"
LRM_FSR_COMMIT=$(git -C "$UP" rev-parse HEAD); export LRM_FSR_COMMIT
CACHE="$LRM_FSR_HOME/${LRM_FSR_COMMIT:0:7}"

# ── 가짜 Unity 프로젝트 ──
WS="$SB/ws"
mkdir -p "$WS/Assets" "$WS/ProjectSettings" "$WS/Packages"
echo 'm_EditorVersion: 6000.3.16f1' > "$WS/ProjectSettings/ProjectVersion.txt"
echo '{"dependencies":{}}' > "$WS/Packages/manifest.json"
touch "$WS/Assets/.keep"
printf 'Temp/\n' > "$WS/.gitignore"
git -C "$WS" init -q && git -C "$WS" add -A && git -C "$WS" commit -qm ws
EXCLUDE="$WS/.git/info/exclude"
printf '# 기존 줄\n/mine/' > "$EXCLUDE"   # 끝 개행 없는 파일
cp "$EXCLUDE" "$SB/exclude.orig"
clean() { [ -z "$(git -C "$1" status --porcelain --untracked-files=all)" ]; }

run; expect "인자 없으면 명령 목록과 종료 2" 2 "status"
run on --help; expect "on --help 에 예시" 0 "예시:"
run on; expect "작업 공간 누락은 종료 2" 2 "workspace"
run status "$SB/없음"; expect "없는 경로는 종료 2" 2 "작업 공간 없음"
run status "$UP"; expect "Unity 프로젝트 아니면 종료 2" 2 "Unity 프로젝트가 아님"

run status "$WS"; expect "처음 상태는 꺼짐" 0 "꺼짐"
run on "$WS" --dry-run; expect "on --dry-run" 0 "미리보기"
[ ! -e "$WS/Assets/_FsrLocal" ] && [ ! -e "$CACHE" ] && cmp -s "$EXCLUDE" "$SB/exclude.orig" && ok "dry-run 은 아무것도 안 바꿈" || ko "dry-run 변경" ""

run on "$WS"; expect "on 성공" 0 "켬"
D="$WS/Assets/_FsrLocal"
check "git status 깨끗" clean "$WS"
check "업데이트 확인·창 호출 제거" sh -c "! grep -qE '^ *(HandleUnityStartup\(|EnsureUserAwareOfAutoRefresh\(\);)' '$D/Scripts/Editor/FastScriptReloadWelcomeScreen.cs'"
check "나머지 호출은 남음" grep -q 'InitCommon();' "$D/Scripts/Editor/FastScriptReloadWelcomeScreen.cs"
check "Runtime asmdef 는 에디터 전용" python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["includePlatforms"]==["Editor"] and d["defineConstraints"]==["UNITY_EDITOR"]' "$D/Scripts/Runtime/FastScriptReload.Runtime.asmdef"
for m in Harmony/0Harmony Roslyn/Unsafe Roslyn/Bare; do
  check "$m.dll 에 UNITY_EDITOR 제약" grep -qx '  - UNITY_EDITOR' "$D/Plugins/$m.dll.meta"
done
check "빌드 포함 예외 define 제거" sh -c "! grep -rq LiveScriptReload_IncludeInBuild '$D'"
check "기존 제약 유지" grep -qx '  - UNITY_2021_1_OR_NEWER' "$D/Plugins/Roslyn/Unsafe.dll.meta"
check "세션 설정 스크립트 설치" test -f "$D/Session/FsrLocalSession.cs"
check "테스트 폴더는 안 넣음" test ! -e "$D/Tests"
touch "$WS/Assets/_FsrLocal.meta" "$D/Session/FsrLocalSession.cs.meta"   # Unity 가 만드는 파일
check "Unity 가 만든 meta 도 제외" clean "$WS"

run on "$WS"; expect "on 반복 실행" 0 "이미 켜짐"
run status "$WS"; expect "status 켜짐" 0 "켜짐"
json=$("$CLI" status "$WS" --json)
check "status --json" python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["state"]=="on" and d["gitStatus"]==[]' "$json"

echo '// 손댐' >> "$D/Session/FsrLocalSession.cs"
run status "$WS"; expect "파일이 바뀌면 어긋남(종료 1)" 1 "바뀌거나 사라진 파일"
run on "$WS"; expect "어긋난 상태의 on 은 거절" 1 "off 후 다시 on"

# 다른 작업 트리도 켜 두면 공유 제외 줄을 남김
git -C "$WS" worktree add -q "$SB/ws2" -b two
run on "$SB/ws2"; expect "두 번째 작업 트리 on" 0 "켬"
run off "$WS"; expect "off 성공" 0 "끔"
check "폴더·meta 삭제" test ! -e "$D" -a ! -e "$WS/Assets/_FsrLocal.meta"
check "다른 작업 트리가 쓰면 제외 줄 유지" grep -q '^/Assets/_FsrLocal/$' "$EXCLUDE"
check "그 작업 트리는 계속 깨끗" clean "$SB/ws2"
run off "$SB/ws2"; expect "두 번째 off" 0 "끔"
printf '\n' >> "$SB/exclude.orig"
check "제외 파일 원래대로" cmp -s "$EXCLUDE" "$SB/exclude.orig"
run off "$WS"; expect "off 반복 실행" 0 "이미 꺼짐"
check "off 뒤 git status 깨끗" clean "$WS"

# 에디터 열림: 잠금 파일을 누가 잡고 있으면 거절
mkdir -p "$WS/Temp"; : > "$WS/Temp/UnityLockfile"
sleep 30 < "$WS/Temp/UnityLockfile" & HOLDER=$!
run on "$WS"; expect "에디터가 열려 있으면 종료 3" 3 "에디터를 닫은 뒤"
run off "$WS"; expect "off 도 종료 3" 3 "에디터"
kill "$HOLDER"; wait "$HOLDER" 2>/dev/null; HOLDER=""
run on "$WS"; expect "남은 잠금 파일만으로는 안 막음" 0 "켬"
run off "$WS"

mkdir -p "$D"; echo x > "$D/mine.cs"
run on "$WS"; expect "남의 폴더면 on 거절" 1 "표시가 없음"
run off "$WS"; expect "남의 폴더면 off 거절" 1 "표시가 없음"
check "남의 파일 보존" test -f "$D/mine.cs"
rm -rf "$D"

mkdir -p "$WS/Assets/FastScriptReload"
run on "$WS"; expect "이미 설치된 FSR 있으면 거절" 1 "이미 있음"
rmdir "$WS/Assets/FastScriptReload"

printf '!/Assets/_FsrLocal.meta\n' >> "$WS/.gitignore"; git -C "$WS" commit -qam neg
: > "$WS/Assets/_FsrLocal.meta"
run off "$WS"; expect "폴더 없이 meta 만 있으면 off 가 지움" 0 "끔"

# 사본 변조·원본 변화
echo '// 변조' >> "$CACHE/pkg/Scripts/Editor/FastScriptReloadWelcomeScreen.cs"
run on "$WS"; expect "사본이 바뀌면 거절" 1 "prepare --force"
run prepare --force; expect "prepare --force 로 복구" 0 "사본 만듦"
run prepare; expect "prepare 반복 실행" 0 "이미 준비됨"

sed -i '' 's/HandleUnityStartup(/SomethingElse(/' "$A/Scripts/Editor/FastScriptReloadWelcomeScreen.cs"
git -C "$UP" commit -qam changed
LRM_FSR_COMMIT=$(git -C "$UP" rev-parse HEAD) run prepare; expect "손질할 곳이 없으면 실패" 1 "원본이 예상과 다름"
LRM_FSR_SOURCE="$SB/없는원본" LRM_FSR_HOME="$SB/cache2" run on "$WS"; expect "원본을 못 받으면 종료 3" 3 "git fetch 실패"
check "실패 뒤 작업 공간 그대로" test ! -e "$D"

printf '\n%d 통과, %d 실패\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
