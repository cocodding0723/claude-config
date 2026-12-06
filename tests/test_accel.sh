#!/bin/bash
# accel_autostart.sh check: 가짜 colima 로 켤 때·건너뛸 때만 시험. 실제 VM·launchd 는 건드리지 않음
# shellcheck disable=SC2015  # ok 는 항상 0 이라 A && ok || ko 가 if 와 같음
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
S="$ROOT/hubs/scripts/accel_autostart.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
pass=0 fail=0
ok() { pass=$((pass+1)); echo "ok: $1"; }
ko() { fail=$((fail+1)); echo "실패: $1"; }

# 가짜 colima: list 는 $T/status 값을 내고, start 는 호출을 기록
cat > "$T/colima" <<EOF
#!/bin/bash
case "\$1" in
  list) printf '{"name":"default","status":"Running"}\n{"name":"accel","status":"%s","arch":"aarch64"}\n' "\$(cat "$T/status")" ;;
  start) echo "\$2" >> "$T/starts"; exit "\$(cat "$T/start_rc" 2>/dev/null || echo 0)" ;;
esac
EOF
chmod +x "$T/colima"
# 1번 포트는 항상 닫혀 있어 "무응답" 경로를 탐
run() { COLIMA="$T/colima" ACCEL_PORT=1 ACCEL_LOCK="$T/lock" bash "$S" check >"$T/out" 2>&1; }

echo Stopped > "$T/status"; rm -f "$T/starts"; run
[ "$(cat "$T/starts" 2>/dev/null)" = accel ] && [ ! -d "$T/lock" ] && ok "Stopped 면 colima start accel 후 잠금 해제" || ko "Stopped 시작 $(cat "$T/out")"

echo Running > "$T/status"; rm -f "$T/starts"; run
[ ! -f "$T/starts" ] && grep -q 'VM 상태=Running' "$T/out" && ok "Running 이면 건너뜀" || ko "Running 건너뜀 $(cat "$T/out")"

echo Stopped > "$T/status"; rm -f "$T/starts"; mkdir "$T/lock"; run
[ ! -f "$T/starts" ] && grep -q '진행 중' "$T/out" && ok "잠금 중이면 건너뜀" || ko "잠금 $(cat "$T/out")"
touch -t 202001010000 "$T/lock"; run
[ "$(cat "$T/starts" 2>/dev/null)" = accel ] && ok "30분 넘은 잠금은 치우고 시작" || ko "낡은 잠금 $(cat "$T/out")"

echo Stopped > "$T/status"; rm -f "$T/starts"; echo 3 > "$T/start_rc"; run; rc=$?
[ "$rc" != 0 ] && grep -q '시작 실패' "$T/out" && [ ! -d "$T/lock" ] && ok "start 실패는 기록·비정상 종료" || ko "실패 기록 rc=$rc $(cat "$T/out")"
rm -f "$T/start_rc"

out=$(COLIMA="$T/colima" ACCEL_BIN="$T/bin/a.sh" bash "$S" install --dry-run)
printf '%s' "$out" | plutil -lint - >/dev/null && printf '%s' "$out" | grep -q "$T/bin/a.sh" && printf '%s' "$out" | grep -q '<integer>300</integer>' \
  && ok "dry-run plist 유효·사본 경로·300초" || ko "dry-run plist"

mkdir -p "$T/copy"; cp "$S" "$T/copy/a.sh"; echo Running > "$T/status"
COLIMA="$T/colima" ACCEL_PORT=1 ACCEL_LOCK="$T/lock" bash "$T/copy/a.sh" check >"$T/out" 2>&1
grep -q 'VM 상태=Running' "$T/out" && ok "설치 사본(launchd 폴더 없음)에서도 check 동작" || ko "사본 check $(cat "$T/out")"

echo "accel: 통과 $pass, 실패 $fail"
[ "$fail" = 0 ]
