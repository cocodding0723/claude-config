#!/usr/bin/env bash
# merge-cleanup 훅: gh pr merge 뒤 MERGED 인 PR 만 정리 스크립트를 부르는지(가짜 gh·정리 스크립트)
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; HOOK="$ROOT/claude/hooks/merge-cleanup.sh"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; mkdir -p "$T/bin" "$T/state/logs"
printf '#!/bin/sh\necho "${GH_STATE:-MERGED}"\n' > "$T/bin/gh"
printf '#!/bin/sh\necho "CALL $*" >> "%s/calls"\n' "$T" > "$T/cleanup"; chmod +x "$T/bin/gh" "$T/cleanup"
pass=0; fail=0
run() { printf '%s' "$1" | PATH="$T/bin:$PATH" STATE_DIR="$T/state" LRM_PR_CLEANUP="$T/cleanup" GH_STATE="${2:-MERGED}" bash "$HOOK"; }
expect() { # 이름 기대줄(없으면 호출 없음)
  for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/calls" ] && break; sleep 0.3; done
  got=$(cat "$T/calls" 2>/dev/null); : > "$T/calls"
  if [ "$got" = "$2" ]; then pass=$((pass + 1)); echo "PASS  $1"; else fail=$((fail + 1)); echo "FAIL  $1 — 기대 '$2', 실제 '$got'"; fi
}
run '{"tool_input":{"command":"gh pr merge 45 --merge -R Org/Repo"},"cwd":"/tmp"}'; expect "-R 저장소·번호" "CALL Org/Repo#45 --apply --quiet"
run '{"tool_input":{"command":"gh pr ready 46 && gh pr merge https://github.com/A/B/pull/46 --merge"},"cwd":"/tmp"}'; expect "URL 병합" "CALL A/B#46 --apply --quiet"
run '{"tool_input":{"command":"gh pr view 47"},"cwd":"/tmp"}'; sleep 1; expect "병합 아님은 무시" ""
run '{"tool_input":{"command":"gh pr merge 49 --auto -R Org/Repo"},"cwd":"/tmp"}' OPEN; sleep 1; expect "아직 OPEN(자동 병합 예약)은 건너뜀" ""
echo "통과 $pass · 실패 $fail"; [ "$fail" = 0 ]
