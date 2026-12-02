# Slack 발송 차단 스위치. 기본 꺼짐(12-02 사용자 결정: 보고·알림·결정은 Orca 봇 항목·채팅으로만)
# 다시 켜기: LRM_SLACK=on 또는 <작업 폴더>/slack-on 파일. 끈 상태에서 발송 스크립트는 보내지 않고 성공(0)으로 끝남
lrm_slack_on() {  # 가짜 API(SLACK_API_BASE 가 로컬, 시험)는 실제 발송이 아니라 통과
  case "${SLACK_API_BASE:-}" in http://127.0.0.1*|http://localhost*) return 0 ;; esac
  [ "${LRM_SLACK:-}" = on ] || [ -f "${LRM_HUB_DIR:-$HOME/.config/lrm-hubs}/slack-on" ]
}
