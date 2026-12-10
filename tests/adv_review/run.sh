#!/usr/bin/env bash
# adv_review.py 시험. 가짜 claude·gh·알림·orca, 임시 폴더만 사용
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P); S="$HERE/../../hubs/scripts"; CW="$HERE/../ci_watch"
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); echo "PASS  $1"; }
ko() { FAIL=$((FAIL + 1)); echo "FAIL  $1 — ${2:-}"; }
D=$(mktemp -d "${TMPDIR:-/tmp}/cc-adv.XXXXXX"); trap 'rm -rf "$D"' EXIT
chmod +x "$HERE"/fake_*.sh "$CW"/fake_*.sh
export FAKE_DIR="$D" LRM_HUB_DIR="$D" LRM_GH="$HERE/fake_gh.sh" LRM_CLAUDE="$HERE/fake_claude.sh" LRM_NOTIFY="$CW/fake_send.sh" LRM_ORCA="$CW/fake_orca.sh" LRM_MAIN_ENV="$D/main.env"
echo "MAIN_TERMINAL=term_abc" > "$D/main.env"; cp "$HERE/../../hubs/ci-review-hubs.tsv" "$D/"
mk() { : > "$D/diff.txt"; for i in $(seq 1 "$1"); do printf 'diff --git a/f%s b/f%s\n' "$i" "$i" >> "$D/diff.txt"; seq 1 "$2" | sed 's/^/+/' >> "$D/diff.txt"; done; }
adv() { python3 "$S/adv_review.py" --pr 700 --head 1234567890abcdef --force "$@" > "$D/out" 2>&1; RC=$?; }

mk 2 10; adv
f="$D/ci-review/PR-700-1234567890ab-adv.md"
[ "$RC" = 0 ] && grep -q "확인 지적 1건" "$f" && grep -q "널 참조" "$f" && ! grep -q "가짜" "$f" && ok "검증 통과 지적만 남김" || ko "검증 필터" "$(cat "$D/out")"
grep -q "claude-fable-5-2" "$D/models.log" && ! grep -q opus "$D/models.log" && ok "기본 모델 Fable 5.2" || ko "모델" "$(cat "$D/models.log")"
grep -q "적대적 리뷰 지적 1건(high 1·medium 0) PR#700 · 담당 허브 VFX" "$D/hub-inbox/main.jsonl" && grep -q '"source":"adv_review"' "$D/hub-inbox/main.jsonl" && ! grep -q "^terminal send" "$D/orca.log" && grep -q -- "--kind warn" "$D/sent.log" && ok "메인 받은 편지함 기록(터미널 send 없음) + Slack warn" || ko "전달" "$(cat "$D/hub-inbox/main.jsonl")"
grep -q "POST repos/Basakansoft/LoveRevolutionMaker/issues/700/comments" "$D/comment.log" && grep -q "adv-review -->" "$D/comment.log" && ok "PR 에 결과 댓글" || ko "PR 댓글" "$(cat "$D/comment.log" 2>/dev/null)"
: > "$D/comment.log"; adv; grep -q "PATCH repos/Basakansoft/LoveRevolutionMaker/issues/comments/99" "$D/comment.log" && ! grep -q POST "$D/comment.log" && ok "다시 돌면 같은 댓글 갱신" || ko "댓글 갱신" "$(cat "$D/comment.log")"
: > "$D/models.log"; python3 "$S/adv_review.py" --pr 700 --head 1234567890abcdef > "$D/out" 2>&1; [ ! -s "$D/models.log" ] && grep -q "이미 리뷰함" "$D/out" && ok "같은 커밋은 다시 안 돌림(--force 없으면)" || ko "같은 커밋" "$(cat "$D/out")"
FAKE_FAIL_MODEL=all python3 "$S/adv_review.py" --pr 700 --head ffff000011112222 > "$D/out" 2>&1; RC=$?
[ "$RC" = 1 ] && [ ! -e "$D/ci-review/PR-700-ffff00001111-adv.md" ] && python3 "$S/adv_review.py" --pr 700 --head ffff000011112222 > "$D/out" 2>&1 && [ -e "$D/ci-review/PR-700-ffff00001111-adv.md" ] && ok "모델 실패한 커밋은 다시 돌리면 리뷰됨(영구 막힘 없음)" || ko "실패 뒤 재실행" "$(cat "$D/out")"

mkdir -p "$D/home/.local/bin" "$D/prof"; cp "$HERE/fake_claude.sh" "$D/home/.local/bin/claude"; echo "$D/prof" > "$D/selected-host"; : > "$D/models.log"; rm -f "$D/claude.config"
PYB=$(command -v python3); env -u LRM_CLAUDE -u CLAUDE_CONFIG_DIR HOME="$D/home" PATH=/usr/bin:/bin LRM_ORCA_CLAUDE_POINTER="$D/selected-host" "$PYB" "$S/adv_review.py" --pr 700 --head 1234567890abcdef --force > "$D/out" 2>&1; RC=$?
[ "$RC" = 0 ] && [ -s "$D/models.log" ] && [ "$(sort -u "$D/claude.config")" = "$D/prof" ] && ok "짧은 PATH 에서 claude 를 찾고 선택 프로필로 실행" || ko "짧은 PATH" "$(cat "$D/out")"

: > "$D/models.log"; FAKE_FAIL_MODEL=claude-fable-5-2 adv
grep -q "claude-opus-5-5" "$D/models.log" && [ "$RC" = 0 ] && ok "Fable 실패 → Opus 대체" || ko "대체" "$(cat "$D/models.log")"

: > "$D/models.log"; printf 'ADV_CHUNK_LINES=25\n' > "$D/adv-review.env"; mk 4 10; adv
[ "$(grep -c . "$D/models.log")" = 3 ] && ok "큰 diff 파일 단위 분할(덩어리 2 + 검증 1)" || ko "분할" "$(grep -c . "$D/models.log")"

printf 'ADV_CHUNK_LINES=25\nADV_MAX_CHUNKS=1\n' > "$D/adv-review.env"; : > "$D/models.log"; : > "$D/sent.log"; adv
[ ! -s "$D/models.log" ] && grep -q "덩어리 2개" "$D/sent.log" && grep -q "범위 초과로 생략" "$D/ci-review/PR-700-1234567890ab-adv.md" && grep -q "범위 초과로 생략" "$D/comment.log" && ok "덩어리 상한 초과 → 범위 초과로 생략을 결과·PR 에 남김" || ko "덩어리 상한"

printf 'ADV_DAILY_MAX=1\n' > "$D/adv-review.env"; rm -f "$D/adv-review.state.json"; mk 1 5; : > "$D/sent.log"
adv; : > "$D/models.log"; adv; adv
[ ! -s "$D/models.log" ] && [ "$(grep -c '하루 상한' "$D/sent.log")" = 1 ] && ok "하루 상한: 초과 건너뜀, 알림 1회" || ko "하루 상한" "$(cat "$D/sent.log")"
grep -q "상한 초과로 생략" "$D/ci-review/PR-700-1234567890ab-adv.md" && grep -q "상한 초과로 생략" "$D/comment.log" && ok "상한 초과 커밋도 생략 결과·PR 댓글(ready 안 막힘)" || ko "상한 생략 결과"

rm -f "$D/adv-review.env" "$D/adv-review.state.json"; mkdir "$D/adv-review.lock"; adv; [ "$RC" = 3 ] && ok "동시 실행 잠금" || ko "잠금" "$RC"; rmdir "$D/adv-review.lock"

# C# 정리 권고(pretty-code): .cs 만 따로 1회, 결함 칸과 분리
rm -f "$D/adv-review.lock"; printf 'diff --git a/A.cs b/A.cs\n+class A {}\ndiff --git a/X.g.cs b/X.g.cs\n+gen\ndiff --git a/f.py b/f.py\n+x\n' > "$D/diff.txt"; : > "$D/models.log"; adv
f="$D/ci-review/PR-700-1234567890ab-adv.md"
[ "$RC" = 0 ] && [ "$(grep -c . "$D/models.log")" = 4 ] && grep -q "## 정리 권고 1건 (pretty-code" "$f" && grep -q "\[이름\] 동사 사전 위반 — A.cs:4" "$f" && grep -q "확인 지적 1건" "$f" && ok "C# 변경 → 정리 권고 별도 칸(리뷰·검증·구조·정리 4회)" || ko "정리 권고" "$(cat "$D/out")"
grep -q "A.cs" "$D/tidy.in" && ! grep -q "X.g.cs\|f.py" "$D/tidy.in" && grep -q "1. 이름:" "$D/tidy.in" && ! grep -q "적용 순서" "$D/tidy.in" && ok "정리 판정엔 .cs(생성물 제외)와 SKILL 요약만 주입" || ko "정리 입력"
: > "$D/models.log"; echo "ADV_PRETTY=off" > "$D/adv-review.env"; adv; [ "$(grep -c . "$D/models.log")" = 3 ] && ! grep -q "정리 권고" "$f" && ok "ADV_PRETTY=off 면 생략" || ko "PRETTY off"; rm -f "$D/adv-review.env"
mk 1 5; : > "$D/models.log"; adv; [ "$(grep -c . "$D/models.log")" = 2 ] && ! grep -q "정리 권고" "$f" && ok "C# 없으면 정리 칸 없음" || ko "C# 없음"

# 300파일 초과: 파일 목록 API 에서 코드 파일만
printf '%s\n' '{"filename":"A.cs","patch":"@@ -1 +1 @@\n+class A {}"}' '{"filename":"img.png","patch":null}' '{"filename":"doc.md","patch":"+x"}' > "$D/files.jsonl"
: > "$D/models.log"; FAKE_BIG=1 adv; f="$D/ci-review/PR-700-1234567890ab-adv.md"
[ "$RC" = 0 ] && grep -q "300파일 초과 — 바뀐 코드 파일만" "$f" && grep -q "A.cs" "$D/tidy.in" && ! grep -q "doc.md" "$D/tidy.in" && ok "300파일 초과 → 코드 파일만 리뷰" || ko "300파일" "$(cat "$D/out")"
grep -q "## 구조 권고 1건" "$f" && grep -q "\[MVP\] View 에 규칙" "$f" && grep -q "MVP(View" "$D/struct.in" && ok "구조 리뷰(pretty-code 구조 단계 기준) 같은 실행에 포함" || ko "구조 리뷰" "$(cat "$f")"
mk 1 5; : > "$D/models.log"; env -u LRM_GH PATH=/usr/bin:/bin "$(command -v python3)" -c "import sys;sys.path.insert(0,'$S');import adv_review as a;print(a.GH)" > "$D/out" 2>&1; grep -q "/gh$" "$D/out" && ok "짧은 PATH 에서 gh 경로 찾음" || ko "gh 경로" "$(cat "$D/out")"

# ci_watch 트리거
printf '#!/bin/bash\necho "$*" >> "%s/adv.log"\n' "$D" > "$D/fake_adv.sh"; chmod +x "$D/fake_adv.sh"
printf 'import subprocess,sys\nopen(sys.argv[0]+".log","a")\nopen("%s/adv.log","a").write(" ".join(sys.argv[1:])+"\\n")\n' "$D" > "$D/fake_adv.py"
export LRM_ADV="$D/fake_adv.py" LRM_GH="$CW/fake_gh.sh"
pr() { echo "[{\"number\":702,\"title\":\"t\",\"headRefName\":\"${3:-sprint/bundle-1}\",\"headRefOid\":\"$1\",\"isDraft\":$2,\"labels\":${4:-[]}}]" > "$D/prs.json"; echo '[]' > "$D/checks-702.json"; }
w() { python3 "$S/ci_watch.py" > /dev/null 2>&1; sleep 1; }
rm -f "$D/ci-watch.state.json"; pr aaaa false; w; [ ! -s "$D/adv.log" ] && ok "트리거: 처음 켤 때 기존 head 기록만" || ko "트리거 기준"
rm -f "$D/ci-watch.state.json"; pr aaaa true; w
pr bbbb true; w; [ ! -s "$D/adv.log" ] && ok "draft 묶음은 실행 안 함" || ko "draft"
pr bbbb false; w; grep -q -- "--pr 702 --head bbbb" "$D/adv.log" && ok "묶음 PR 게시(ready) → 1회 실행" || ko "게시" "$(cat "$D/adv.log" 2>/dev/null)"
pr cccc false; w; [ "$(grep -c -- '--pr 702' "$D/adv.log")" = 2 ] && ok "새 head 는 다시 1회(ready 관문이 머리 커밋 결과를 봄)" || ko "새 head" "$(cat "$D/adv.log")"
w; [ "$(grep -c -- '--pr 702' "$D/adv.log")" = 2 ] && ok "같은 head 는 재실행 없음" || ko "같은 head 재실행"
mkdir "$D/adv-review.lock"; pr dddd false; w; rmdir "$D/adv-review.lock"; n1=$(grep -c -- '--head dddd' "$D/adv.log"); w; [ "$n1" = 0 ] && [ "$(grep -c -- '--head dddd' "$D/adv.log")" = 1 ] && ok "잠금 중엔 head 안 적고 다음 주기에 띄움" || ko "잠금 재시도" "$n1"
rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr x1 true feat/LRM-1; w; pr x2 false feat/LRM-1; w; grep -q x2 "$D/adv.log" && ok "개별 PR 도 ready 시 1회(기본 all)" || ko "개별 PR"
export LRM_ADV_SCOPE=bundle; rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr y1 true feat/LRM-2; w; pr y2 false feat/LRM-2; w; [ ! -s "$D/adv.log" ] && ok "SCOPE=bundle: 개별 PR 제외" || ko "bundle 범위"
pr y3 false feat/LRM-2 '[{"name":"bundle"}]'; w; grep -q y3 "$D/adv.log" && ok "SCOPE=bundle: 라벨 bundle 은 대상" || ko "라벨"; unset LRM_ADV_SCOPE
# draft PR 의 CI 첫 통과 → ready 전 1회(코디네이터 밖 작업자 PR)
PASSCK='[{"name":"Run Unity validation / Unity validation","workflow":"PR Test Pipeline","bucket":"pass","link":""}]'
dpr() { pr "$1" true "${2:-feat/LRM-4}"; echo "$PASSCK" > "$D/checks-702.json"; }
export LRM_ADV_SCOPE=bundle; rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr d0 true feat/LRM-4; w
dpr d1; w; grep -q -- "--head d1" "$D/adv.log" && grep -q "시작 PR #702 d1 draft" "$D/adv-review.log" && ok "draft CI 첫 통과 → 1회 실행 + 로그(SCOPE=bundle 에서도)" || ko "draft 통과" "$(cat "$D/adv.log" 2>/dev/null)"
dpr d2; w; pr d2 false feat/LRM-4; w; [ "$(grep -c -- '--pr 702' "$D/adv.log")" = 2 ] && ok "draft 새 커밋은 1회 더, 같은 커밋 ready 에는 재실행 없음" || ko "draft 재실행" "$(cat "$D/adv.log")"
rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr e0 true sprint/bundle-2; w; dpr e1 sprint/bundle-2; w; grep -q e1 "$D/adv.log" && ok "묶음 draft 도 CI 통과 때 실행(ready 관문이 결과를 요구)" || ko "묶음 draft"
LRM_ADV_DRAFT=off; export LRM_ADV_DRAFT; rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr f0 true feat/LRM-5; w; dpr f1 feat/LRM-5; w; [ ! -s "$D/adv.log" ] && ok "ADV_DRAFT=off 면 draft 트리거 끔" || ko "ADV_DRAFT off"; unset LRM_ADV_DRAFT LRM_ADV_SCOPE
echo "ADV_SCOPE=bundle" > "$D/adv-review.env"; rm -f "$D/ci-watch.state.json" "$D/adv.log"; pr z1 true feat/LRM-3; w; pr z2 false feat/LRM-3; w; [ ! -s "$D/adv.log" ] && ok "설정 파일 ADV_SCOPE=bundle 적용" || ko "설정 파일 범위"; rm -f "$D/adv-review.env"
echo "통과 $PASS / 실패 $FAIL"; [ "$FAIL" = 0 ]
