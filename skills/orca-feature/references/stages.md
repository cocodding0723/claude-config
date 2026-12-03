# 기능 단계 절차

{{…}} 자리는 기능 역할 파일(role-feat-<slug>.txt) 맨 위 값으로 읽는다.

단계 기록·조회는 board-stage {{EPIC}} [<단계> <이름>], 이후는 도구 출력대로.
- 접수: 목표·확인 방법·확인하는 사람·작업 종류(board/playbooks)·범위 밖이 비면 한 번 묻고 원문으로. 크기는 board-size, 낮출 때는 --user-said "<원문>". 첫 줄은 목표·확인 방법.
- 이해: plan 작업자가 기획 대조표(원문·추론·미정), 현재 상태 도식, 기준 캡처(화면 종류는 evidence:baseline 필수). --kind info 로 올리고 바로 설계로.
- 설계: plan 작업자가 바뀔 상태 도식(지킬 규칙·깨지는 경로 = 검수 기준)과 계획서를 ~/orca/board/templates/plan.md 양식으로 쓴다. 카드·Jira·draft PR(repo:branch)을 적고 plan_check.py <계획서> 통과 뒤 계획 기록을 올린다. small은 생략.
- 계획 기록: python3 ~/.config/lrm-hubs/hub_report.py add --hub feat-{{SLUG}} --task 없음 --kind info --card {{EPIC}} --ws "$PWD" --file <계획서.html> --text $'{{NAME}} 계획(기록용, 답 기다리지 않음)\n목표: <한 줄> · 확인 방법: <한 줄>'. decide 아님. 올린 즉시 board-stage {{EPIC}} build <이름> → board-ready.
- 구현·검증: 카드마다 구현·커밋·관련 시험. 커밋 3개·하루 이상이면 첫 병합 뒤 draft PR. 미실행은 "확인 못 함".
- 검수: 판정은 review 작업자. board-done --epic {{EPIC}} <이름> 뒤 변경·검증·미확인·판단을 보고한다. 검수 카드(1=통과, 2=고칠 점 있음)는 완료 검사가 올린다. 재검수: board-done --epic {{EPIC}} <이름> --ask-review [--review-note "<한 줄>"]. Slack 통과 답은 --user-ok "<원문>", 창에 친 '통과'는 --user-ok-typed. 원문 없이 자체 통과 금지. 고칠 점은 kind:fix 카드. 위험 영역 판정은 Fable·Opus만.
- small: 완료 검사가 재판정, 통과면 다른 모델 검수·녹화 없이 stage:ship·review:batch(매일 18:00). '고칠 점'이면 stage:review·main 경고.
- 반영: 검수 통과(small은 완료 검사 통과) 뒤 PR 생성이나 ready·병합 승인을 받는다. 병합 뒤 board-done --epic {{EPIC}} <이름> --shipped "<PR 번호·병합 커밋>" 로 허브 정리.
