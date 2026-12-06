#!/usr/bin/env bash
# colima accel VM 을 로그인 때·주기 점검 때 켜는 사용자 LaunchAgent 설치·제거·점검. 관리자 권한 불필요, 반복 실행 안전
set -euo pipefail

LABEL=ai.lrm.accel
# 설치된 사본 옆에는 launchd 폴더가 없음: check 에서 실패하지 않게 render 때만 찾음
SRC=$(dirname "$0")/../launchd/$LABEL.plist
DST=${ACCEL_AGENT_DIR:-$HOME/Library/LaunchAgents}/$LABEL.plist
DOMAIN="gui/$(id -u)"
# launchd 가 부를 사본 위치: 워크트리는 지워질 수 있어 저장소 경로를 plist 에 넣지 않음
BIN=${ACCEL_BIN:-$HOME/Library/Application Support/$LABEL/accel_autostart.sh}
PORT=${ACCEL_PORT:-10080}
PROFILE=${ACCEL_PROFILE:-accel}
LOCK=${ACCEL_LOCK:-$HOME/Library/Caches/$LABEL.lock}

usage() {
  cat <<'H'
사용: accel_autostart.sh <install|uninstall|status|check> [--dry-run]
  install    스크립트 사본과 plist 를 쓰고 launchctl bootstrap(이미 있으면 교체)
  check      127.0.0.1:10080 무응답이고 VM 이 Stopped 일 때만 colima start accel(launchd 가 300초마다 부름)
  uninstall  launchctl bootout 후 plist 삭제(없으면 아무것도 안 함)
  status     설치·등록 여부 출력
  --dry-run  쓸 plist 만 출력하고 바꾸지 않음
환경: COLIMA=<colima 절대 경로>(기본 PATH 에서 찾음), ACCEL_AGENT_DIR·ACCEL_BIN·ACCEL_LOCK(시험용 경로), ACCEL_PORT, ACCEL_PROFILE
예: accel_autostart.sh install && launchctl print gui/$(id -u)/ai.lrm.accel
H
}

die() { printf '오류: %s\n' "$*" >&2; exit 1; }
loaded() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

render() {
  local colima=${COLIMA:-$(command -v colima || true)}
  [ -n "$colima" ] || die "colima 를 PATH 에서 못 찾음. brew install colima 또는 COLIMA=<절대 경로> 로 지정"
  case "$colima" in /*) ;; *) die "colima 경로가 절대 경로가 아님: $colima" ;; esac
  [ -x "$colima" ] || die "colima 실행 불가: $colima"
  local path; path="$(dirname "$colima"):/usr/bin:/bin:/usr/sbin:/sbin"
  sed -e "s|__COLIMA__|$colima|g" -e "s|__PATH__|$path|g" -e "s|__HOME__|$HOME|g" -e "s|__BIN__|$BIN|g" "$SRC"
}

log() { printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*"; }

# 주기 점검. 꺼진 VM 만 켜고, 켜져 있는데 포트만 죽은 경우는 기록만(컨테이너 문제를 VM 재시작으로 덮지 않음)
check() {
  nc -z -G 2 127.0.0.1 "$PORT" >/dev/null 2>&1 && return 0
  local colima=${COLIMA:-$(command -v colima || true)}
  [ -n "$colima" ] || { log "colima 없음: PATH=$PATH"; return 1; }
  # 다른 점검·수동 start 와 겹치지 않게. 30분 넘은 잠금은 죽은 실행의 잔재로 보고 치움
  if ! mkdir "$LOCK" 2>/dev/null; then
    if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then
      rmdir "$LOCK" 2>/dev/null || true
      mkdir "$LOCK" 2>/dev/null || { log "잠금 획득 실패: $LOCK"; return 0; }
    else
      log "건너뜀: 다른 시작 진행 중($LOCK)"; return 0
    fi
  fi
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
  local st
  st=$("$colima" list --json 2>/dev/null | sed -n "s/.*\"name\":\"$PROFILE\",\"status\":\"\([A-Za-z]*\)\".*/\1/p")
  if [ "$st" != "Stopped" ]; then
    log "건너뜀: $PORT 무응답, VM 상태=${st:-알 수 없음}(Stopped 일 때만 켬)"; return 0
  fi
  log "$PORT 무응답·VM Stopped → colima start $PROFILE"
  if "$colima" start "$PROFILE"; then log "시작 완료"; else log "시작 실패(종료 코드 $?). colima start $PROFILE 를 직접 실행해 원인 확인"; return 1; fi
}

cmd=${1:-}; dry=0
[ "${2:-}" = "--dry-run" ] && dry=1
case "$cmd" in
  -h|--help|help|"") usage; [ -n "$cmd" ] || exit 2; exit 0 ;;
  install)
    out=$(render)
    if [ "$dry" = 1 ]; then printf '%s\n' "$out"; exit 0; fi
    mkdir -p "$(dirname "$DST")" "$HOME/Library/Logs" "$(dirname "$BIN")"
    [ "$(cd "$(dirname "$0")" && pwd -P)/$(basename "$0")" = "$BIN" ] || install -m 755 "$0" "$BIN"
    tmp=$(mktemp "${DST}.XXXXXX"); printf '%s\n' "$out" > "$tmp"
    plutil -lint "$tmp" >/dev/null || { rm -f "$tmp"; die "plist 형식 오류: $SRC 확인"; }
    mv "$tmp" "$DST"
    # 교체 설치: 이미 등록돼 있으면 내렸다 다시 올림(RunAtLoad 로 점검 1회, 켜져 있으면 무해)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true; fi
    launchctl bootstrap "$DOMAIN" "$DST" || die "launchctl bootstrap 실패: $DST. launchctl print $DOMAIN/$LABEL 로 확인"
    echo "설치됨: $DST ($DOMAIN/$LABEL)" ;;
  uninstall)
    [ "$dry" = 1 ] && { echo "제거 대상: $DST"; exit 0; }
    if loaded; then launchctl bootout "$DOMAIN/$LABEL" || die "launchctl bootout 실패: $DOMAIN/$LABEL"; fi
    rm -f "$DST" "$BIN"
    echo "제거됨: $LABEL (VM 은 끄지 않음)" ;;
  status)
    [ -f "$DST" ] && echo "plist: $DST" || echo "plist: 없음"
    loaded && echo "launchd: 등록됨" || echo "launchd: 미등록" ;;
  check) check ;;
  *) usage >&2; exit 2 ;;
esac
