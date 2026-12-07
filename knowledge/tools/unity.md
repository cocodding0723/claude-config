# Unity

상태: 초안 — 사용자 검토 필요 (2026-12-01, LRM 메모리·스킬에서 추림). 원본 메모리는 `generated/memory-LoveRevolutionMaker.md` 색인에서 찾는다.

- 컴파일만 확인: Roslyn 직접 호출(Bee rsp 재사용, 약 8초). 메모리 `roslyn-fast-compile`.
- EditMode: 에디터 브릿지 대신 배치모드(`-batchmode -runTests`). 실행은 `~/.config/lrm-hubs/unity-run --name <허브:작업> -- <명령>` 으로만(스크립트도 감쌈).
- 이 Mac 은 배치모드만, GUI 포커스 금지. 동시 개수는 남은 메모리·부하·최근 스왑으로 1~4 동적(`unity-run` → `unity_slot.sh`, 고정은 `LRM_UNITY_SLOTS`).
- 스모크는 런타임 부트 경로를 건드릴 때만, 항상 녹화(`verify.sh --editor --record`).
- 워크트리 Library 는 메인 Library 에서 APFS 클론(`~/orca/scripts/open-unity.sh`). 메인 Library 를 지우지 않는다.

## 흔한 실수

- 워크트리 서브모듈이 비어 `INeedDI`·`DialogBase` 미해결 → `git submodule update --init --recursive`.
- sparse 허브에서 local-gate 실행 → 전체 체크아웃 작업 공간에서 돌린다.
- 2줄짜리 `.cs.meta` 를 고침 → 정상 형식이라 그대로 둔다.
