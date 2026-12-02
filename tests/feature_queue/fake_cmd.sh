#!/usr/bin/env bash
# 가짜 feature_open(fake_open.sh)·slack_notify(fake_notify.sh) 공용: 인자를 FAKE_DIR/<이름>.log 에 한 줄로 기록. FAKE_DIR/<이름>_rc 가 있으면 그 종료 코드
# FAKE_DIR/<이름>_kill 이 있으면 부른 프로세스(feature_queue.py)를 SIGKILL: 도중 중단 재현
d="${FAKE_DIR:?}" n="${1:?}"; shift
{ printf "%s" "$*" | tr "\n" " "; echo; } >> "$d/$n.log"  # 알림 본문 줄바꿈은 공백으로: 한 호출 = 한 줄
[ -f "$d/${n}_kill" ] && kill -9 "$PPID"
exit "$(cat "$d/${n}_rc" 2>/dev/null || echo 0)"
