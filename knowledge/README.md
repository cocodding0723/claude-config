# 지식 저장소

Claude·Codex 가 같이 읽는 작업 지식이다. 진입점(CLAUDE.md·AGENTS.md)에는 이 색인 경로만 두고, 본문은 필요한 주제 파일만 연다. Codex 는 AGENTS.md 합계 32KiB 상한(project_doc_max_bytes)이 있어 본문을 진입점에 붙이지 않는다.

설치 위치: `~/.claude/knowledge` (이 폴더 링크). Codex 도 같은 경로를 읽는다.

## 주제

| 주제 | 파일 | 언제 |
|---|---|---|
| MVP | `design-code/mvp.md` | View·Presenter·팝업 작업 |
| DDD | `design-code/ddd.md` | 도메인 규칙·포트·어댑터 |
| DI·비동기 | `design-code/di-async.md` | VContainer·R3·UniTask·ZLinq |
| 이름·값·주석 | `design-code/naming.md` | 모든 C# 커밋 전 |
| CI 원칙 검사 | `design-code/principle-guard.md` | Principle Guard 실패 대응 |
| Unity | `tools/unity.md` | 컴파일·EditMode·스모크 |
| 시트 | `tools/gsheet.md` | 게임 데이터·번역 시트 |
| 작업판 | `tools/bd.md` | 카드 생성·상태 |
| Orca | `tools/orca.md` | 허브·워커·작업 공간 |
| Jira | `tools/jira.md` | 티켓 발급·댓글 |
| git·PR | `tools/git-pr.md` | 커밋·PR·CI |
| 도메인 | `domain/README.md` | 게임 기획 용어·규칙 |
| 비주얼 | `visual-design/` | 레퍼런스·원칙·피드백 |
| 이력 | `history/README.md` | 사고·결정 기록 |

주제 표의 정본은 `topics.tsv` 다. 카드별 주제는 `knowledge-for <카드>`, 메모리 분류 색인은 `generated/memory-<저장소>.md`(생성물, 커밋 안 함).

## 명령

- `knowledge/bin/knowledge-for <카드>` — 카드 label(stage·size·file 경로 접두·project)을 `card-map.tsv` 로 주제에 잇고 파일 경로만 출력. `--labels`·`--json` 지원.
- `knowledge/bin/memory_index.py --repo ~/orca/LoveRevolutionMaker` — 메모리를 주제별로 분류한 색인 생성. 원본은 그대로 두고 경로·요약만 쓴다.

## 상태 표시

파일 머리의 `상태:` 줄을 따른다. `초안 — 사용자 검토 필요` 는 AI 가 실제 코드·메모리에서 추린 것이라 규칙으로 확정되기 전이다.
