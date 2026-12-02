# 커밋·PR·CI

상태: 초안 — 사용자 검토 필요 (2026-12-01, LRM 메모리·스킬에서 추림). 원본 메모리는 `generated/memory-LoveRevolutionMaker.md` 색인에서 찾는다.

- 기능 단위 커밋, 한 커밋 = 한 개념. 작업 PR 은 draft, 큰 기능은 일찍 연다.
- CI 는 최소로: 로컬 시험을 다 통과한 뒤 묶어서 push.
- SSH 에이전트가 안 보이는 워커 셸은 gh 자격 증명 헬퍼로 HTTPS fetch·push.
- LRM 커밋·PR 본문에 AI 흔적 금지(CI `aiTrace`).
