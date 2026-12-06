#!/usr/bin/env bash
# 로그인 때 colima accel VM 을 켜는 사용자 LaunchAgent 설치·제거. 관리자 권한 불필요, 반복 실행 안전
set -euo pipefail

LABEL=ai.lrm.accel
SRC=$(cd "$(dirname "$0")/../launchd" && pwd -P)/$LABEL.plist
DST=${ACCEL_AGENT_DIR:-$HOME/Library/LaunchAgents}/$LABEL.plist
DOMAIN="gui/$(id -u)"

usage() {
  cat <<'H'
사용: accel_autostart.sh <install|uninstall|status> [--dry-run]
  install    plist 를 ~/Library/LaunchAgents 에 쓰고 launchctl bootstrap(이미 있으면 교체)
  uninstall  launchctl bootout 후 plist 삭제(없으면 아무것도 안 함)
  status     설치·등록 여부 출력
  --dry-run  쓸 plist 만 출력하고 바꾸지 않음
환경: COLIMA=<colima 절대 경로>(기본 PATH 에서 찾음), ACCEL_AGENT_DIR(시험용 설치 폴더)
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
  sed -e "s|__COLIMA__|$colima|g" -e "s|__PATH__|$path|g" -e "s|__HOME__|$HOME|g" "$SRC"
}

cmd=${1:-}; dry=0
[ "${2:-}" = "--dry-run" ] && dry=1
case "$cmd" in
  -h|--help|help|"") usage; [ -n "$cmd" ] || exit 2; exit 0 ;;
  install)
    out=$(render)
    if [ "$dry" = 1 ]; then printf '%s\n' "$out"; exit 0; fi
    mkdir -p "$(dirname "$DST")" "$HOME/Library/Logs"
    tmp=$(mktemp "${DST}.XXXXXX"); printf '%s\n' "$out" > "$tmp"
    plutil -lint "$tmp" >/dev/null || { rm -f "$tmp"; die "plist 형식 오류: $SRC 확인"; }
    mv "$tmp" "$DST"
    # 교체 설치: 이미 등록돼 있으면 내렸다 다시 올림(RunAtLoad 로 colima start 재실행, 켜져 있으면 무해)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true; fi
    launchctl bootstrap "$DOMAIN" "$DST" || die "launchctl bootstrap 실패: $DST. launchctl print $DOMAIN/$LABEL 로 확인"
    echo "설치됨: $DST ($DOMAIN/$LABEL)" ;;
  uninstall)
    [ "$dry" = 1 ] && { echo "제거 대상: $DST"; exit 0; }
    if loaded; then launchctl bootout "$DOMAIN/$LABEL" || die "launchctl bootout 실패: $DOMAIN/$LABEL"; fi
    rm -f "$DST"
    echo "제거됨: $LABEL (VM 은 끄지 않음)" ;;
  status)
    [ -f "$DST" ] && echo "plist: $DST" || echo "plist: 없음"
    loaded && echo "launchd: 등록됨" || echo "launchd: 미등록" ;;
  *) usage >&2; exit 2 ;;
esac
