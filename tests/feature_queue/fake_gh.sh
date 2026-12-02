#!/usr/bin/env bash
# 가짜 gh: pr list → FAKE_DIR/merged.json, pr view N → FAKE_DIR/view-N.json. FAKE_DIR/gh_fail 이 있으면 실패. 호출은 gh.log
# pr list 에 --state merged·--base dev 가 없으면 종료 2: 병합·기준 브랜치 거름을 스크립트가 빠뜨리면 시험이 잡음
d="${FAKE_DIR:?}"
echo "$*" >> "$d/gh.log"
[ -f "$d/gh_fail" ] && { echo "auth required" >&2; exit 4; }
case "$1 $2" in
  "pr list")
    case " $* " in *" --state merged "*) ;; *) echo "--state merged 없음" >&2; exit 2 ;; esac
    case " $* " in *" --base dev "*) ;; *) echo "--base dev 없음" >&2; exit 2 ;; esac
    cat "$d/merged.json" ;;
  "pr view") f="$d/view-$3.json"; [ -f "$f" ] && cat "$f" || { echo "not found" >&2; exit 1; } ;;
  *) echo "미지원: $*" >&2; exit 2 ;;
esac
