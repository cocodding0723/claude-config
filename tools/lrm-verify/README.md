# lrm-verify — 연애혁명 키우기 로컬 검증

쉬운 말 3줄 요약
- 무엇: push 전에 "바뀐 줄 정적 분석 → Unity 없이 도는 순수 C# 시험 → 경계값 표 점검 → 영향 범위 표"를 차례로 돌린다.
- 왜: 컴파일만 통과하고 경계값·구독 해제·프리팹 참조에서 깨지는 일을 Unity 를 켜기 전에 잡는다. 클래스 이동·이름 변경에도 도구와 시험이 같이 깨지지 않게 한다.
- 할 일: 작업자는 기능마다 경계값 표와 순수 시험을 먼저 쓰고, `lrm-verify gate` 를 통과시킨다. push 때는 훅이 자동으로 돌린다.

## 명령

| 명령 | 하는 일 |
|---|---|
| `lrm-verify gate [--base origin/dev] [--report r.json]` | static → pure → edges → impact 를 차례로. 종료 0 통과 · 1 실패 · 2 환경 |
| `lrm-verify static` | 바뀐 줄만: Roslyn + Microsoft.Unity.Analyzers 경고, `rules.tsv` 텍스트 규칙(async void·동기 대기·전역 탐색·주석 내레이션·중괄호 없는 if 등), 이벤트 `+=` 해제 누락 |
| `lrm-verify pure [--all]` | 순수 코드 자동 추리기 → 모든 로컬 시험 컴파일 → 바뀐 코드와 관련된 시험만 실행 |
| `lrm-verify edges` | `Tests.Local/<기능>/edges.md` 의 줄마다 시험이 있는지, 필수 종류가 빠졌는지 |
| `lrm-verify impact` | 호출처·이벤트 구독·직렬화 필드·프리팹/씬 GUID·Addressables 주소·시트·번역 키 표(PR 본문용) + asmdef 역의존으로 돌릴 Unity 시험 어셈블리 |
| `lrm-verify observe` | 바뀐 화면만 녹화할 대상 안내(디버그 진입·가짜 상태 프리셋, `verify.sh --editor --record`, 영상은 비공개 Artifact 링크) |
| `lrm-verify suite pull\|save\|path` | 로컬 전용 브랜치 `test/local-suite` 의 `Tests.Local/` 를 `.lrm-local/suite/` 로 꺼내기·체크아웃 없이 커밋 |

규칙 예외는 그 줄 끝에 `// lrm-verify: allow <규칙 id> <이유>`.

## 설계 요약 (채택·기각)

| 결정 | 채택 | 기각한 대안과 이유 |
|---|---|---|
| 순수 코드 찾기 | asmdef `noEngineReferences` 어셈블리 + 게임 폴더에서 Unity using 없는 파일을 후보로, .NET 참조만으로 컴파일해 오류 난 파일을 빼기를 반복(현재 dev 1,992 후보 → 622 파일, 4초, 내용 해시로 캐시) | 폴더·파일 목록 하드코딩: 이동·분리 때마다 깨짐. `noEngineReferences` 만: 현재 dev 에 그런 asmdef 가 하나도 없어 대상 0 |
| 정적 분석 컴파일 | 참조 작업 공간의 `Library/Bee/*.rsp`(local-gate 의 compile-check 와 같은 출처) + 현재 트리 소스 + Unity 분석기. 바뀐 줄 위반만 차단, 같은 파일 나머지 줄과 warn 등급 규칙(null 무시·지연 매직 값)은 경고(12-07 결정) | 저장소 전체 경고 실패: 기존 빚으로 모든 push 가 막힘. 별도 csproj: Unity 참조·define 재현 비용 큼 |
| 컴파일 오류 | 여기서 판정하지 않음(local-gate 의 compile-check 가 맡음) | 중복 판정은 원인 줄이 두 번 나와 혼란 |
| 시험 위치 | 로컬 전용 브랜치 `test/local-suite` 의 `Tests.Local/`, 실행 때 `.lrm-local/`(.git/info/exclude) 로 꺼냄. 저장은 임시 색인 + commit-tree 로 체크아웃 없이 | 게임 기능 브랜치에 커밋: 팀 규칙 위반. `git worktree`: 같은 브랜치를 여러 작업 공간이 동시에 못 씀 |
| 시험 실행 | 모든 시험을 컴파일하고 관련 시험만 실행 | 관련 시험만 컴파일: 이름 바뀐 타입을 쓰는 시험이 조용히 빠짐(시험으로 확인) |
| 유연성 | `Build.Port<포트>()`(구현 하나를 찾아 생성)·`Build.Make<T>()` 한 곳에서 생성, 비공개 접근(리플렉션·InternalsVisibleTo) 시험은 실패, 컴파일 실패 때 없는 이름의 새 위치·이번 변경에서 새로 생긴 이름을 후보로 안내 | 시험마다 `new` 직접: 생성자 변경 때 시험 전부 수정 |
| NUnit | 4.x(FsCheck.NUnit 3 이 요구) | 3.14: FsCheck 와 다운그레이드 충돌(NU1605) |
| push 연결 | pre-push 의 local-gate 통과 뒤 같은 기준(`$remote/<브랜치>` 또는 origin/dev)으로 `gate`. 검사 실패만 막고 환경 오류는 경고 | 환경 오류도 차단: Unity 로 한 번도 안 연 Mac 에서 모든 push 가 막힘 |
| 시험 브랜치 유출 | pre-push `local_suite_guard.sh`: 그 브랜치 push · 그 커밋을 품은 커밋 · `Tests.Local/` 가 든 트리를 거부. git-guard 는 실행 전 안내 | 문서 규칙만: 실수 한 번이면 팀 저장소에 들어감 |

## 끄기·설정

- `git config hooks.lrmVerify off`: push 때 이 단계를 건너뜀(경고 출력).
- 참조 작업 공간: `LRM_REF_WORKSPACE=<Unity 로 연 작업 공간>`. 없으면 git worktree 중 Bee 가 가장 최신인 곳.
- 캐시: `~/.cache/lrm-verify`(순수 집합). NuGet 은 첫 실행만 네트워크.
