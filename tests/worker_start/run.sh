#!/usr/bin/env bash
# worker_start.sh 시험: 문서 게시 안내 붙임, 난이도별 모델 전달, 기본 normal, 인자 오류, --model 직접 지정 거부
# 사용: tests/worker_start/run.sh   종료 코드: 0 전부 통과, 1 실패
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
WS="$HERE/../../hubs/scripts/worker_start.sh"
SB=$(mktemp -d); trap 'rm -rf -- "${SB:?}"' EXIT
PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); echo "PASS  $1"; }
ko() { FAIL=$((FAIL + 1)); echo "FAIL  $1 — $2"; }
printf 'build\tclaude-sonnet-5-5,claude-opus-5-5\thigh\t-\t구현\nreview\tclaude-opus-5-5,claude-sonnet-5-5\thigh\t-\t리뷰\nimage\tcodex/gpt-6.2-sol\tmedium\t-\t그림\nquick\tcopilot/auto\t-\t-\t조회\n' > "$SB/m.tsv"
printf 'build\tclaude-haiku-5-5:low\t-\tclaude-opus-5-5:xhigh\nreview\tclaude-sonnet-5-5:medium\t-\t-\n' > "$SB/d.tsv"
printf '#!/bin/sh\necho "$@" > "%s/args"\necho "dispatch ctx_$(od -An -N4 -tx1 /dev/urandom | tr -d " \\n")"\n' "$SB" > "$SB/orca"; chmod +x "$SB/orca"
run() { LRM_HUB_DIR="$SB/hub" LRM_ORCA="$SB/orca" LRM_MODELS="$SB/m.tsv" LRM_MODEL_DIFFICULTY="$SB/d.tsv" bash "$WS" "$@"; }

run --role build --difficulty hard -- --spec "x y" --agent claude 2>/dev/null
[ "$(head -1 "$SB/args")" = "orchestration worker-start --spec x y" ] && grep -q -- "--agent claude --model claude-opus-5-5 --effort xhigh" "$SB/args" && ok "hard → 표 모델로 worker-start" || ko "hard" "$(cat "$SB/args")"
run --role build -- --spec s --agent claude 2>"$SB/err"
grep -q -- "--model claude-sonnet-5-5 --effort high" "$SB/args" && grep -q "build · normal" "$SB/err" && ok "난이도 생략 = normal + stderr 한 줄" || ko "기본" "$(cat "$SB/args" "$SB/err")"
run --role review --difficulty easy --author claude-sonnet-5-5 -- --spec s 2>/dev/null
grep -q -- "--model claude-opus-5-5 --effort medium" "$SB/args" && ok "검수: 작성자 계열 건너뜀" || ko "검수" "$(cat "$SB/args")"
grep -q "\[문서 게시\] .*Claude Docs" "$SB/args" && ok "spec 에 문서 게시 안내 붙음" || ko "게시 안내" "$(cat "$SB/args")"
run --role build -- --spec "이미 [문서 게시] 있음" --agent claude 2>/dev/null
[ "$(grep -c "문서 게시" "$SB/args")" = 1 ] && ok "안내 중복 없음" || ko "중복" "$(cat "$SB/args")"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); r=[v for k, v in d.items() if k.startswith("work:worker:ctx_") and v.get("show") == "작업자 s"]; assert len(r) == 2 and ("fix", 15) in [(v["kind"], v["min"]) for v in r], d' "$SB/hub/orca-deadlines.json" 2>/dev/null \
  && ok "easy 작업자 시한 = 작은 수정 15분, 같은 spec 첫 줄도 줄 따로" || ko "시한" "$(cat "$SB/hub/orca-deadlines.json" 2>&1)"
run --role build --deadline 30 -- --spec "긴 일" 2>/dev/null
grep -q '"min": 30' "$SB/hub/orca-deadlines.json" && ok "--deadline 분 기록" || ko "--deadline" "$(cat "$SB/hub/orca-deadlines.json")"
printf '#!/bin/sh\nexit 3\n' > "$SB/orca-fail"; chmod +x "$SB/orca-fail"
N0=$(grep -c '"name"' "$SB/hub/orca-deadlines.json")
LRM_HUB_DIR="$SB/hub" LRM_ORCA="$SB/orca-fail" LRM_MODELS="$SB/m.tsv" LRM_MODEL_DIFFICULTY="$SB/d.tsv" bash "$WS" --role build -- --spec f >/dev/null 2>&1; RC=$?
[ "$RC" = 3 ] && [ "$(grep -c '"name"' "$SB/hub/orca-deadlines.json")" = "$N0" ] && ok "worker-start 실패면 종료 코드 그대로·시한 안 남김" || ko "실패 시한" "rc=$RC"
printf '#!/bin/sh\necho started\n' > "$SB/orca-noid"; chmod +x "$SB/orca-noid"
LRM_HUB_DIR="$SB/hub" LRM_ORCA="$SB/orca-noid" LRM_MODELS="$SB/m.tsv" LRM_MODEL_DIFFICULTY="$SB/d.tsv" bash "$WS" --role build -- --spec n >/dev/null 2>"$SB/err"; RC=$?
[ "$RC" = 0 ] && grep -q "dispatch id 를 못 찾아" "$SB/err" && ok "id 없는 출력도 기동 성공(종료 0)·경고" || ko "id 없음" "rc=$RC $(cat "$SB/err")"
LC_ALL=C LANG= run --role build -- --spec "$(printf '가나다라마바사아자차카타파하%.0s' 1 2 3 4 5)" >/dev/null 2>&1
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); want=("작업자 " + "가나다라마바사아자차카타파하" * 5)[:50]; assert [v for v in d.values() if v.get("show") == want], d' "$SB/hub/orca-deadlines.json" 2>/dev/null \
  && ok "C 로캘 긴 한글 spec 도 글자 단위로 잘라 기록" || ko "C 로캘" "$(tail -c 300 "$SB/hub/orca-deadlines.json")"
mkdir -p "$SB/coord-feat-shop-hub" && (cd "$SB/coord-feat-shop-hub" && run --role build -- --spec "허브에서" >/dev/null 2>&1)
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert [v for v in d.values() if v.get("show") == "작업자 허브에서" and v.get("hub") == "feat-shop"], d' "$SB/hub/orca-deadlines.json" 2>/dev/null \
  && ok "feat- 허브에서 띄운 작업자 시한은 그 허브로 알림" || ko "허브" "$(tail -c 300 "$SB/hub/orca-deadlines.json")"
run --role build --deadline x -- --spec s >/dev/null 2>&1; [ $? = 2 ] && ok "--deadline 형식 오류 거부" || ko "--deadline 형식" "종료 코드"
out=$(run --dry-run --role build --difficulty easy -- --spec "a b" 2>/dev/null)
[[ "$out" == *"worker-start --spec "*"--model claude-haiku-5-5 --effort low"* ]] && ok "--dry-run 은 명령만 출력" || ko "dry-run" "$out"
for bad in "--role build -- --spec s --model x" "--role build -- --spec s --effort=low" "--difficulty easy -- --spec s" "--role build" "--role build --difficulty extreme -- --spec s" "--role nope -- --spec s" "--spec s"; do
  rm -f "$SB/args"; run $bad >/dev/null 2>&1; rc=$?
  [ "$rc" = 2 ] && [ ! -f "$SB/args" ] && ok "거부(종료 2, 기동 안 함): $bad" || ko "거부 $bad" "rc=$rc"
done
out=$(run --dry-run --role image -- --spec "그림" 2>/dev/null)
[[ "$out" == *"--agent codex --model gpt-6.2-sol --effort medium"* ]] && ok "image → 표의 에이전트·모델" || ko "image" "$out"
out=$(run --dry-run --role quick -- --spec "파일 위치 print 찾기" 2>/dev/null)
[[ "$out" == *"--agent copilot --model auto"* && "$out" != *"--effort"* ]] && ok "quick → copilot, effort 없음" || ko "quick" "$out"
for bad in "커밋해" "push 까지" "PR 열기" "gh pr view 뒤 병합"; do
  rm -f "$SB/args"; run --role quick -- --spec "$bad" >/dev/null 2>&1; rc=$?
  [ "$rc" = 2 ] && [ ! -f "$SB/args" ] && ok "quick 쓰기 지시 거부: $bad" || ko "quick $bad" "rc=$rc"
done
for bad in "--role quick -- --task t1" "--role quick -- --spec-file f" "--role image -- --spec s --agent claude"; do
  run $bad >/dev/null 2>&1; [ $? = 2 ] && ok "거부: $bad" || ko "거부 $bad" ""
done
bash "$WS" --help | grep -q -- '--difficulty' && ok "--help" || ko "--help" ""
echo "통과 $PASS · 실패 $FAIL"
[ "$FAIL" = 0 ]
