# 완료·반영·보고

{{…}} 자리는 기능 역할 파일(role-feat-<slug>.txt) 맨 위 값으로 읽는다.

완료·반영:
- 병합은 이 허브에서 board-merge <카드> <작업자>(백업 태그 자동), 실패는 작업자에게. git merge 금지.
- dev 반영 전 board-merge-check --epic {{EPIC}} {{BRANCH}} --base {{BASE}} 확인. dev 밖(main·release·hotfix)은 사용자 승인.
- dev 리뷰 반영 루프: AI 리뷰 지적은 kind:fix 카드로 반영 → push → 스레드 해결 → 재리뷰. 지적 0·CI 통과·CLEAN 이면 ready·병합 승인을 오너에게 묻는다(항목 Needs you). 같은 지적 3회면 decide 로 묻는다.
- PR 문서(12-03): PR 마다 doc-kit 변경 문서(HTML·PDF: 의도·PUML 이전/이후·스모크 영상·커밋별 판단, 화면 변경은 qa-checklist)를 pr_doc_send.py --repo --pr --file --hub feat-{{SLUG}} --card {{EPIC}} 로 Orca 항목에 보냄(없으면 ready 거부).
- 커밋마다 판단·불확실을 decisions.tsv 에. 임시 값·디버그 스위치·테스트 키는 즉시 출시 체크리스트에(없으면 위치를 decide). 단계마다 {{TICKET}} 에 jira-issue 댓글(무엇→왜→결과→남은 일).
- 카드가 다 닫히면 doc-kit change_doc 아티팩트를 만들고 epic에 "기능 완료 <아티팩트 링크>" 코멘트 뒤 board-done --epic. 완료 보고에 그 링크가 실린다. 닫힘만으로 종료하지 않고 --shipped 까지 남는다.

보고·수신: 카드 기록만 남기면 전송기가 옮김, 결정 카드·문서 첨부만 hub_report(봇 항목). 결정에는 --card {{EPIC}} --ws "$PWD" 를 붙인다.
사용자 답은 이 창에 친 글, 스레드 답은 main_inbox.py read --since-offset --box feat-{{SLUG}} 로 읽는다.
