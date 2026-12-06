#!/usr/bin/env bash
# lrm-verify 시험: 가짜 게임 저장소(asmdef·순수/Unity 파일)로 순수 찾기·이동 유연성·시험 모음·경계값 표·영향 표·push 차단을 확인. 임시 폴더만 씀.
# dotnet SDK 와 NuGet 캐시(NUnit 4·FsCheck)가 필요. 없으면 해당 줄을 SKIP.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P); REPO=$(cd "$HERE/../.." && pwd -P)
LV="$REPO/tools/lrm-verify/lrm_verify.py"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
ko() { FAIL=$((FAIL + 1)); printf 'FAIL  %s — %s\n' "$1" "${2:-}"; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/lv-test.XXXXXX"); trap 'rm -rf "${SB:?}"' EXIT
export GIT_CONFIG_SYSTEM=/dev/null GIT_CONFIG_GLOBAL="$SB/gitconfig" LRM_VERIFY_CACHE="$SB/cache" \
  GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
G="$SB/game"; git init -q -b dev "$G"; cd "$G" || exit 2
mkdir -p Assets/Game/Domain Assets/Game/View
printf '{"name":"Game","references":[]}' > Assets/Game/Game.asmdef
printf 'fileFormatVersion: 2\nguid: aaaa1111\n' > Assets/Game/Game.asmdef.meta
cat > Assets/Game/Domain/Wallet.cs <<'C'
namespace Game.Domain
{
    public interface IWallet { int Add(int amount); }
    public sealed class Wallet : IWallet
    {
        private int _coins;
        public int Add(int amount) { if (amount < 0) { return _coins; } _coins += amount; return _coins; }
    }
}
C
cat > Assets/Game/Domain/UsesView.cs <<'C'
namespace Game.Domain { public class UsesView { public Game.View.Hud Hud; } }
C
cat > Assets/Game/View/Hud.cs <<'C'
using UnityEngine;
namespace Game.View { public class Hud : MonoBehaviour { } }
C
printf 'fileFormatVersion: 2\nguid: bbbb2222\n' > Assets/Game/View/Hud.cs.meta
mkdir -p Assets/Game/Scenes; printf 'm_Script: {fileID: 11500000, guid: bbbb2222, type: 3}\n' > Assets/Game/Scenes/Main.prefab
git add -A; git commit -qm init; git update-ref refs/remotes/origin/dev HEAD
git checkout -qb feat/x

# 1) 순수 찾기: Unity using 파일과 그 파일에 기대는 파일은 빠짐
out=$(python3 "$LV" pure-set 2>&1)
echo "$out" | grep -q 'Domain/Wallet.cs' && ! echo "$out" | grep -q 'UsesView.cs' && ! echo "$out" | grep -q 'Hud.cs' \
  && ok "순수 찾기: Unity 의존(직접·간접) 제외" || ko "순수 찾기" "$out"

# 2) 이동·asmdef 분리 뒤에도 하드코딩 없이 다시 찾음
mkdir -p Assets/Game/Economy; git mv Assets/Game/Domain/Wallet.cs Assets/Game/Economy/Wallet.cs
printf '{"name":"Game.Economy","references":[],"noEngineReferences":true}' > Assets/Game/Economy/Game.Economy.asmdef
out=$(python3 "$LV" pure-set 2>&1)
echo "$out" | grep -q 'Economy/Wallet.cs' && echo "$out" | grep -q 'Game.Economy' && ok "이동·asmdef 분리 따라감" || ko "이동" "$out"

# 3) 시험 모음: 브랜치 없으면 템플릿, save 는 체크아웃 없이 커밋
python3 "$LV" suite pull >/dev/null && [ -f .lrm-local/suite/Tests.Local/_Shared/Build.cs ] && ok "suite pull: 템플릿 시작" || ko "suite pull"
grep -qx '/.lrm-local/' .git/info/exclude && ok ".lrm-local 은 git 무시" || ko "exclude"
T=.lrm-local/suite/Tests.Local/Wallet; mkdir -p "$T"
cat > "$T/WalletTests.cs" <<'C'
using Game.Domain;
using NUnit.Framework;
namespace Lrm.LocalTests.WalletSpec
{
    public class WalletTests
    {
        [Test] public void Negative_Ignored() { Assert.That(Build.Port<IWallet>().Add(-1), Is.EqualTo(0)); }
        [Test] public void Zero_NoChange() { Assert.That(Build.Port<IWallet>().Add(0), Is.EqualTo(0)); }
    }
}
C
br=$(git branch --show-current)
python3 "$LV" suite save -m "wallet" >/dev/null && [ "$(git branch --show-current)" = "$br" ] \
  && git ls-tree -r --name-only test/local-suite | grep -q 'Tests.Local/Wallet/WalletTests.cs' && ok "suite save: 현재 브랜치 유지·커밋" || ko "suite save"
git status --porcelain | grep -q lrm-local && ko "작업 트리 오염" || ok "작업 트리 깨끗"

# 4) 순수 시험: 바뀐 순수 코드 관련 시험만 실행
if command -v dotnet >/dev/null && ls ~/.nuget/packages/nunit/4.* >/dev/null 2>&1; then
  git add -A; git commit -qm move
  python3 "$LV" pure --report "$SB/p.json" >/dev/null 2>&1; rc=$?
  [ $rc = 0 ] && jq -e '.steps[0].tests_picked == ["WalletTests.cs"]' "$SB/p.json" >/dev/null && ok "pure: 관련 시험만 골라 통과" || ko "pure" "rc=$rc $(cat "$SB/p.json" 2>/dev/null | head -c 400)"
  # 이름 변경 → 컴파일 실패 + 새 이름 후보 안내
  sed -i '' 's/IWallet/IPurse/g' Assets/Game/Economy/Wallet.cs
  python3 "$LV" pure --report "$SB/p2.json" >/dev/null 2>&1; rc=$?
  [ $rc = 1 ] && jq -r '.steps[0].hints[]' "$SB/p2.json" | grep -q 'IWallet.*IPurse' && ok "이름 변경: 원인·후보 안내" || ko "이름 변경" "$(jq -c '.steps[0].hints' "$SB/p2.json")"
  git checkout -q -- Assets/Game/Economy/Wallet.cs
  # 비공개 상태 접근 시험은 실패
  printf 'namespace X { class P { object f = typeof(int).GetField("_x", System.Reflection.BindingFlags.NonPublic); } }\n' > "$T/Peek.cs"
  echo '// touch' >> Assets/Game/Economy/Wallet.cs
  python3 "$LV" pure --all --report "$SB/p3.json" >/dev/null 2>&1; rc=$?
  [ $rc = 1 ] && jq -r '.steps[0].findings[]' "$SB/p3.json" | grep -q '비공개' && ok "비공개 접근 시험 거부" || ko "lint" "$(jq -c '.steps[0]' "$SB/p3.json")"
  rm -f "$T/Peek.cs"; git checkout -q -- Assets/Game/Economy/Wallet.cs
else
  echo "SKIP  pure 실행(dotnet·NUnit 4 캐시 없음)"
fi

# 5) 경계값 표: 시험 없는 줄·빠진 종류는 실패
printf '| 종류 | 입력 | 기대 | 시험 |\n|---|---|---|---|\n| 0 | 0 | 그대로 | Zero_NoChange |\n| 음수 | -1 | 무시 | Nope |\n' > "$T/edges.md"
python3 "$LV" edges --report "$SB/e.json" >/dev/null 2>&1; rc=$?
[ $rc = 1 ] && jq -r '.steps[0].findings[]' "$SB/e.json" | grep -q "Nope" && jq -r '.steps[0].findings[]' "$SB/e.json" | grep -q "'연타'" && ok "경계값 표 누락 검출" || ko "edges" "$(cat "$SB/e.json")"

# 6) 정적 텍스트 규칙: 바뀐 줄만, allow 표시는 통과
cat > Assets/Game/View/Bad.cs <<'C'
using UnityEngine;
public class Bad : MonoBehaviour {
    async void Go() { }
    void A() { Foo.Changed += OnFoo; }
    void B() { var t = Task.Run(() => 1).Result; } // lrm-verify: allow sync-wait 시험용
}
C
python3 "$LV" static --report "$SB/s.json" >/dev/null 2>&1
ids=$(jq -r '[.steps[0].findings[].id] | sort | join(",")' "$SB/s.json" 2>/dev/null)
case "$ids" in *async-void*event-unsub*) [[ $ids != *sync-wait* ]] && ok "정적 규칙: async void·해제 누락 검출, allow 존중" || ko "allow" "$ids";; *) ko "정적 규칙" "$ids $(jq -c '.steps[0].note' "$SB/s.json")";; esac
rm -f Assets/Game/View/Bad.cs
# 경고 등급 규칙(null 무시·지연 매직 값)만 있으면 통과, 경고로 남김
printf 'public class Warn { void A(object o) { var s = o!.ToString(); } }\n' > Assets/Game/View/Warn.cs
python3 "$LV" static --report "$SB/w.json" >/dev/null 2>&1; rc=$?
[ $rc = 0 ] && jq -e '.steps[0].warnings | map(.id) | index("null-forgive")' "$SB/w.json" >/dev/null && ok "경고 등급 규칙은 차단 안 함" || ko "경고 등급" "rc=$rc $(cat "$SB/w.json")"
rm -f Assets/Game/View/Warn.cs

# 6-1) dev 병합 push: 기준이 자기 브랜치 원격 끝이어도 dev 에서 들어온 남의 위반은 바뀐 줄이 아님
git add -A; git commit -qm wip; git update-ref refs/remotes/origin/feat/x HEAD
git checkout -q dev
printf 'public class Other { void A(bool b) { if (b) return; } async void Go() { } }\n' > Assets/Game/View/Other.cs
git add -A; git commit -qm other; git update-ref refs/remotes/origin/dev HEAD
git checkout -q feat/x; git merge -q --no-edit dev
python3 "$LV" static --base origin/feat/x --report "$SB/m.json" >/dev/null 2>&1; rc=$?
[ $rc = 0 ] && ok "dev 병합 push: 남의 위반으로 막히지 않음" || ko "dev 병합" "rc=$rc $(jq -c '.steps[0].findings' "$SB/m.json")"
printf 'public class Mine { async void Go() { } }\n' > Assets/Game/View/Mine.cs; git add -A; git commit -qm mine
python3 "$LV" static --base origin/feat/x --report "$SB/m2.json" >/dev/null 2>&1; rc=$?
[ $rc = 1 ] && jq -e '[.steps[0].findings[].file] == ["Assets/Game/View/Mine.cs"]' "$SB/m2.json" >/dev/null && ok "병합 뒤 내 위반은 그대로 차단" || ko "병합 뒤 내 위반" "rc=$rc $(jq -c '.steps[0].findings' "$SB/m2.json")"
git rm -q Assets/Game/View/Mine.cs; git commit -qm unmine

# 7) 영향 표: 지운 Unity 타입의 프리팹 GUID 참조
git rm -q Assets/Game/View/Hud.cs Assets/Game/View/Hud.cs.meta; git commit -qm rm
md=$(python3 "$LV" impact 2>/dev/null)
echo "$md" | grep -q '프리팹·씬 GUID.*Hud.cs.*삭제' && echo "$md" | grep -q '| 호출처 | Hud |' && ok "영향 표: 삭제 타입 호출처·GUID" || ko "impact" "$md"

# 8) push 차단: 시험 브랜치 자체 · 그 커밋을 품은 커밋 · Tests.Local 트리
GUARD="$REPO/claude/hooks/lib/local_suite_guard.sh"
z=0000000000000000000000000000000000000000
s=$(git rev-parse test/local-suite)
echo "refs/heads/test/local-suite $s refs/heads/test/local-suite $z" | bash "$GUARD" 2>/dev/null && ko "브랜치 push 차단" || ok "브랜치 push 차단"
git merge -q --allow-unrelated-histories --no-edit test/local-suite 2>/dev/null
h=$(git rev-parse HEAD)
echo "refs/heads/feat/x $h refs/heads/feat/x $z" | bash "$GUARD" 2>/dev/null && ko "병합 커밋 push 차단" || ok "병합 커밋 push 차단"
git reset -q --hard HEAD~1
h=$(git rev-parse HEAD)
echo "refs/heads/feat/x $h refs/heads/feat/x $z" | bash "$GUARD" 2>/dev/null && ok "일반 push 통과" || ko "일반 push 통과"

echo; echo "$PASS 통과 / $FAIL 실패"; [ "$FAIL" = 0 ]
