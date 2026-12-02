#!/usr/bin/env bash
export LRM_SLACK=on  # Slack 발송 차단 스위치(hubs/scripts/lib/slack_off.sh) 우회: 발송 경로 자체를 시험
# 대기 목록 판정 시험(표 형식). 파일·Slack 을 쓰지 않음. 종료 코드: 0 전부 통과, 1 실패
cd "$(dirname "$0")" && python3 -m unittest -q test_judge.py
