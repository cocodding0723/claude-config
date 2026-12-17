# 현황 문서 흐름 그림

현황 문서(`item_progress.py status`)는 본문 전체를 매 회차 교체한다. 흐름 그림은 문서 안의 위젯 하나를 가리키는 embed 로만 넣어 교체해도 그림이 남는다(12-17 시험 문서로 확인: 전체 교체 뒤에도 같은 위젯이 다시 그려짐).

설정은 한 번만 한다.

1. 그림 원본은 `hubs/docs/status-flow.puml`.
2. `python3 ~/.claude/skills/doc-kit/scripts/puml_widget.py hubs/docs/status-flow.puml --title "일은 봇에서 PR 까지 흐르고 오너는 결정·병합에서만 멈춤" --caption "봇 → 코디네이터 → 작업자 → PR 흐름" --name status-flow --file-id <현황 문서 탭 파일 id> --body-id <본문 노드 id> --after <제목 블록 id>` 출력을 Claude Docs `batch` 로 넘긴다.
3. 결과의 위젯 id(`lids.w`)를 봇 환경 변수 `LRM_STATUS_DOC_DIAGRAM` 에 넣는다.

값이 없으면 그림 칸 없이 참고 칸에 `흐름 그림: 위젯 미설정` 한 줄이 나온다.
