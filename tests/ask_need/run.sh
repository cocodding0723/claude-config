#!/usr/bin/env bash
# ask_need 시험: 오너 결정 종류에 안 걸리는 질문만 경고.
set -uo pipefail
L="$(cd "$(dirname "$0")" && pwd -P)/../../claude/hooks/lib/ask_need.py"
PASS=0 FAIL=0
exp() { local out got; out=$(printf '%s' "$2" | python3 -I "$L"); got=pass; [ -n "$out" ] && got=warn; [ "$got" = "$3" ] && { PASS=$((PASS+1)); echo "PASS  $1"; } || { FAIL=$((FAIL+1)); echo "FAIL  $1 — 기대 $3, 실제 $got"; }; }
B='orca bot item set 12 --status needs-you'
exp "기술 선택 질문은 경고" "$B --ask '캐시 키를 A 방식으로 할까요?' --option 'A' --option 'B'" warn
exp "순서 질문은 경고" "$B --ask '어느 것부터 할까요?' --option '1번 먼저'" warn
exp "병합 질문은 통과" "$B --ask 'PR #12 병합할까요?' --option '병합'" pass
exp "외부 전달 질문은 통과" "$B --ask '신수진 님께 DM 보낼까요?'" pass
exp "비용 질문은 통과" "$B --ask '유료 요금제로 올릴까요?'" pass
exp "삭제 질문은 통과" "$B --ask '코디네이터 8개를 삭제할까요?'" pass
exp "취향 질문은 통과" "$B --ask '시안 A·B 중 어느 쪽?'" pass
exp "선택지의 말도 봄" "$B --ask '어떻게 할까요?' --option '지금 병합' --option '보류'" pass
exp "--ask 없는 명령은 통과" "$B --note x" pass
exp "다른 명령은 통과" "ls -la" pass
exp "따옴표 깨진 명령은 통과" "$B --ask 'abc" pass
exp "리베이스 질문은 통과" "$B --ask '작업 브랜치를 dev 위로 리베이스할까요?' --option 진행" pass
exp "admin 속 dm 은 외부 전달 아님" "$B --ask 'admin 캐시 키를 A 방식으로 할까요?'" warn
exp "검색 속 색은 취향 아님" "$B --ask '검색 인덱스를 A 방식으로 할까요?'" warn
exp "한 명령 여러 질문은 따로 판정" "orca bot item set 1 --ask '캐시 키를 A 방식으로?' && orca bot item set 2 --ask 'PR 병합할까요?'" warn
exp "줄 이음 명령도 판정" "$B --ask '캐시 키를 A 로 할까요?' \\
 --option A" warn
exp "질문 안 구분자·줄바꿈도 판정" "$B --ask '캐시 키 방식; A 로
할까요?'" warn
exp "변수 질문은 판정 안 함" "Q='PR 병합?'; $B --ask \"\$Q\"" pass
exp "줄바꿈으로 나눈 두 명령은 따로 판정" "orca bot item set 1 --ask '캐시 키를 A 방식으로?'
orca bot item set 2 --ask 'PR 병합할까요?'" warn
exp "단어 중간 #는 주석 아님" "$B --ask '어떻게 할까요?' --comment https://x/pull/1#c2 --option '지금 병합'" pass
exp "빈 인자는 구분자 아님" "$B --ask '어떻게 할까요?' --context '' --option '지금 병합'" pass
exp "지울까요는 통과" "$B --ask '옛 브랜치를 지울까요?'" pass
exp "지워도는 통과" "$B --ask '옛 브랜치를 지워도 될까요?'" pass
exp "보낼까요는 통과" "$B --ask '결과를 기획팀에 보낼까요?'" pass
exp "제거는 통과" "$B --ask '옛 테이블을 제거할까요?'" pass
exp "덮어쓰기는 통과" "$B --ask '설정을 덮어쓸까요?'" pass
exp "나머지는 병합 아님" "$B --ask '나머지는 A 방식으로 할까요?'" warn
exp "채널에 올리기는 통과" "$B --ask '채널에 결과를 올릴까요?'" pass
exp "심사 제출은 통과" "$B --ask '앱스토어에 심사 제출할까요?'" pass
exp "구독 해지는 통과" "$B --ask '구독을 해지할까요?'" pass
exp "--comment 맥락도 봄" "$B --comment 'PR #12 병합 전 확인' --ask '진행할까요?'" pass
exp "싱글톤은 취향 아님" "$B --ask '싱글톤을 A 방식으로 걷을까요?'" warn
exp "주소 속 낱말은 안 봄" "$B --comment 'https://x.slack.com/archives/C1' --ask '캐시 키를 A 방식으로?'" warn
exp "합칠까요는 통과" "$B --ask 'PR #12 를 dev 에 합칠까요?'" pass
exp "운영 반영은 통과" "$B --ask '운영 서버에 반영할까요?'" pass
exp "--title 맥락도 봄" "$B --title 'PR #12 병합' --ask '진행할까요?' --option '진행'" pass
exp "업로드는 통과" "$B --ask '빌드를 스토어에 업로드할까요?'" pass
exp "푸시는 통과" "$B --ask 'main 에 푸시할까요?'" pass
exp "합쳐도는 통과" "$B --ask 'PR #12 를 dev 에 합쳐도 될까요?'" pass
exp "전달은 통과" "$B --ask '이 결과를 기획팀에 전달할까요?'" pass
printf '\n결과: PASS %d, FAIL %d\n' "$PASS" "$FAIL"; [ "$FAIL" -eq 0 ]
