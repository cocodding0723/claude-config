#!/usr/bin/env bash
# install_sync.sh: 설치본 체크아웃 갱신(autostash·다른 저장소 무시·브랜치 아님·뒤처짐 경고)과 merge-cleanup 연결
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; S="$ROOT/claude/hooks/lib/install_sync.sh"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pass=0; fail=0
ok() { pass=$((pass + 1)); echo "PASS  $1"; }
ko() { fail=$((fail + 1)); echo "FAIL  $1 — ${2:-}"; }
g() { git -c user.name=t -c user.email=t@t -c init.defaultBranch=main "$@"; }
g init -q --bare "$T/origin.git"
g clone -q "$T/origin.git" "$T/up" 2>/dev/null; echo a > "$T/up/f"; g -C "$T/up" add f; g -C "$T/up" commit -qm a; g -C "$T/up" push -q origin main
g clone -q "$T/origin.git" "$T/co"; g -C "$T/co" remote set-url origin "$T/Org/claude-config"; mkdir -p "$T/Org"; ln -s "$T/origin.git" "$T/Org/claude-config"
echo b >> "$T/up/f"; g -C "$T/up" commit -qam b; g -C "$T/up" push -q origin main
echo local > "$T/co/g"; g -C "$T/co" add g; echo dirty >> "$T/co/f.local"; echo x > "$T/co/g"
run() { CLAUDE_CONFIG_CHECKOUT="$T/co" CLAUDE_HOOKS_STATE="$T/state" bash "$S" "$@"; }

run pull --repo Other/repo; [ "$(g -C "$T/co" rev-list --count HEAD..origin/main 2>/dev/null)" = "$(g -C "$T/co" rev-list --count HEAD..origin/main)" ] && [ ! -s "$T/state/logs/install-sync.log" ] && ok "다른 저장소 병합은 무시" || ko "다른 저장소" "$(cat "$T/state/logs/install-sync.log")"

g -C "$T/co" fetch -q origin
out=$(run check); case "$out" in *"1커밋 뒤"*) ok "check: 뒤처짐 한 줄 경고";; *) ko "check 경고" "$out";; esac
for _ in $(seq 1 30); do grep -q "갱신" "$T/state/logs/install-sync.log" 2>/dev/null && break; sleep 0.2; done
: > "$T/state/logs/install-sync.log"; g -C "$T/co" reset -q --hard HEAD~0
echo c >> "$T/up/f"; g -C "$T/up" commit -qam c; g -C "$T/up" push -q origin main
echo y > "$T/co/g"
run pull --repo org/CLAUDE-CONFIG
[ "$(g -C "$T/co" rev-parse HEAD)" = "$(g -C "$T/up" rev-parse HEAD)" ] && ok "pull: 대소문자 무관 저장소 일치 → ff" || ko "pull ff" "$(cat "$T/state/logs/install-sync.log")"
[ "$(cat "$T/co/g")" = y ] && ok "pull: 로컬 수정은 autostash 로 유지" || ko "autostash" "$(cat "$T/co/g")"
grep -q "^.*	갱신 " "$T/state/logs/install-sync.log" && ok "pull: 결과 한 줄 기록" || ko "기록" "$(cat "$T/state/logs/install-sync.log")"

: > "$T/state/logs/install-sync.log"; g -C "$T/co" switch -qc feat
run pull; grep -q "갱신 안 함: 체크아웃 브랜치 feat" "$T/state/logs/install-sync.log" && ok "main 아니면 원인·조치 한 줄" || ko "브랜치" "$(cat "$T/state/logs/install-sync.log")"
out=$(run check); [ -z "$out" ] && ok "main 아니면 check 침묵" || ko "check 침묵" "$out"
g -C "$T/co" switch -q main

: > "$T/state/logs/install-sync.log"; echo z > "$T/co/h"; g -C "$T/co" add h; g -C "$T/co" commit -qm diverge
echo d >> "$T/up/f"; g -C "$T/up" commit -qam d; g -C "$T/up" push -q origin main
run pull; grep -q "갱신 실패: .* — .*git pull --ff-only" "$T/state/logs/install-sync.log" && ok "ff 불가면 실패 원인 한 줄" || ko "실패 기록" "$(cat "$T/state/logs/install-sync.log")"

# 재적용 충돌·동시 실행
g clone -q "$T/origin.git" "$T/c2"; g -C "$T/c2" remote set-url origin "$T/Org/claude-config"
echo d >> "$T/up/f"; g -C "$T/up" commit -qam d; g -C "$T/up" push -q origin main
echo mine >> "$T/c2/f"
run2() { CLAUDE_CONFIG_CHECKOUT="$T/c2" CLAUDE_HOOKS_STATE="$T/s2" bash "$S" "$@"; }
mkdir -p "$T/s2"; mkdir "$T/s2/install-sync.lock"; run2 pull
grep -q "갱신 건너뜀: 다른 갱신" "$T/s2/logs/install-sync.log" && ok "잠금 중이면 건너뜀" || ko "잠금" "$(cat "$T/s2/logs/install-sync.log")"
rmdir "$T/s2/install-sync.lock"; : > "$T/s2/logs/install-sync.log"; run2 pull
grep -q "갱신 건너뜀: 로컬 수정과 겹치는 파일 f" "$T/s2/logs/install-sync.log" && [ "$(tail -1 "$T/c2/f")" = mine ] && ! grep -q '<<<<<<<' "$T/c2/f" && ok "들어올 변경과 겹치는 로컬 수정이면 pull 안 함(충돌 표식 없음)" || ko "충돌 기록" "$(cat "$T/s2/logs/install-sync.log")"
[ ! -d "$T/s2/install-sync.lock" ] && ok "끝나면 잠금 해제" || ko "잠금 해제" ""
mkdir "$T/s2/install-sync.lock"; touch -t 202001010000 "$T/s2/install-sync.lock"; : > "$T/s2/logs/install-sync.log"; run2 pull
! grep -q "다른 갱신이 실행 중" "$T/s2/logs/install-sync.log" && [ ! -d "$T/s2/install-sync.lock" ] && ok "10분 넘은 잠금은 치우고 진행" || ko "낡은 잠금" "$(cat "$T/s2/logs/install-sync.log")"

# merge-cleanup 이 병합 뒤 install_sync 를 저장소와 함께 부름
mkdir -p "$T/bin"; printf '#!/bin/sh\necho MERGED\n' > "$T/bin/gh"; printf '#!/bin/sh\necho "SYNC $*" >> "%s/calls"\n' "$T" > "$T/sync"; chmod +x "$T/bin/gh" "$T/sync"
printf '%s' '{"tool_input":{"command":"gh pr merge 9 --merge -R O/claude-config"},"cwd":"/tmp"}' | PATH="$T/bin:$PATH" STATE_DIR="$T/state" LRM_PR_CLEANUP=/nonexistent LRM_INSTALL_SYNC="$T/sync" bash "$ROOT/claude/hooks/merge-cleanup.sh"
for _ in $(seq 1 20); do [ -s "$T/calls" ] && break; sleep 0.2; done
[ "$(cat "$T/calls" 2>/dev/null)" = "SYNC pull --repo O/claude-config" ] && ok "merge-cleanup → install_sync pull --repo" || ko "merge-cleanup 연결" "$(cat "$T/calls" 2>/dev/null)"
echo "통과 $pass · 실패 $fail"; [ "$fail" = 0 ]
