# 완료·반영·보고

{{…}} 자리는 기능 역할 파일(role-feat-<slug>.txt) 맨 위 값으로 읽는다.

완료·반영:
- 병합은 이 허브에서 board-merge <카드> <작업자>(백업 태그 자동), 실패는 작업자에게. git merge 금지.
- dev 반영 전 board-merge-check --epic {{EPIC}} {{BRANCH}} --base {{BASE}} 확인. dev 밖(main·release·hotfix)은 사용자 승인.
- dev 자동 병합 루프(12-03): ① CI 통과·미해결 리뷰 스레드 0·PR 문서 전송(pr_doc_send.py) 이면 gh pr ready ② AI 리뷰(3개) 결과 확인 ③ 지적이 있으면 kind:fix 카드로 반영 → push → 스레드 해결 → 재리뷰 ④ 지적 0·CI 성공·CLEAN 이면 gh pr merge <번호> --merge. pr-draft-guard 거부는 그 사유만 고침. 같은 지적 3회면 decide 로 묻는다.
- PR 문서(12-03): PR 마다 doc-kit 변경 문서(HTML·PDF: 의도·PUML 이전/이후·스모크 영상·커밋별 판단, 화면 변경은 qa-checklist)를 pr_doc_send.py --repo --pr --file --hub feat-{{SLUG}} --card {{EPIC}} 로 Orca 항목에 보냄(없으면 ready 거부).
- 커밋마다 판단·불확실을 decisions.tsv 에. 임시 값·디버그 스위치·테스트 키는 즉시 출시 체크리스트에(없으면 위치를 decide). 단계마다 {{TICKET}} 에 jira-issue 댓글(무엇→왜→결과→남은 일).
- 카드가 다 닫히면 doc-kit 결과 보고서(HTML)를 쓰고 epic에 "기능 완료 <보고서 절대 경로>" 코멘트 뒤 board-done --epic. 검수 통과만으로 종료하지 않는다.

보고·수신: 카드 기록만 남기면 전송기가 옮김, 결정 카드·문서 첨부만 hub_report(봇 항목). 결정에는 --card {{EPIC}} --ws "$PWD" 를 붙인다.
사용자 답은 이 창에 친 글, 스레드 답은 main_inbox.py read --since-offset --box feat-{{SLUG}} 로 읽는다.
