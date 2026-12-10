# 전역 작업 규칙

> 상세·근거 정본: `~/.claude/docs/global-rules.md`. 아래는 요약이며 의미는 같다. 판단이 애매하면 정본을 연다.

## PR 흐름 (12-10 오너 결정, 모든 PR 공통)
정적 분석 → 로컬 작업 → ready → AI 리뷰 CI → 지적 수정 → 병합. 기계가 막는 곳은 ready·병합 둘(`pr-draft-guard`), 나머지 승인 카드 없음.
1. 정적 분석: 구조·기능 리뷰 `python3 ~/.config/lrm-hubs/adv_review.py --pr <N> --head <SHA>`(draft CI 통과 때 커밋마다 자동, 결과는 PR 댓글), Pretty code 는 C# 만 `pretty-code`. 커밋 전 `comment-lint`·컴파일·관련 테스트, 깨진 커밋 금지, 커밋마다 판단·불확실 부분을 PR 본문에 모은다. 작업 브랜치 커밋·일반 push·draft PR 은 무승인, 큰 기능(커밋 3개+ 또는 하루+)은 첫 커밋 검증 뒤 draft PR 을 일찍 연다.
2. 로컬 작업: 에딧모드 테스트 포함 `lrm-verify gate`(기록 `~/.config/lrm-hubs/local-verify/<커밋>.json` 자동). dev 야간 스모크가 이틀 연속 통과할 때까지 스모크는 필수 아님. E2E: 없음.
3. ready: `gh pr ready <N>`, 조건(CI 성공·미해결 스레드 0·충돌 없음·정적 분석 결과·로컬 검증 기록) 통과면 누구나. 변경 문서: doc-kit change_doc(PR #150, 병합 뒤 적용) → 아티팩트 → 항목·PR 에 링크. 4. AI 리뷰 CI → 5. 지적 수정: fixup 커밋 push·스레드 답변·해결, 같은 지적 3회면 결정 카드.
6. 병합: 오너가 말로 승인한 PR 만 봇·메인 세션이 `gh pr merge <N> -R <저장소> --merge`, 병합 뒤 PR 에 승인 인용 한 줄. 작업자·코디네이터는 Ready 까지 만들고 보고. 일감에 "병합까지" 가 있으면 미리 승인이고 그 문장을 넘김 글·작업자 지시문에 그대로 싣는다. 리베이스는 사용자 승인, 강제 push 는 사용자 직접.

## 기능 단위 커밋
- 계획 때 기능 목록을 번호로 승인받고, 기능 1개 → 관련 테스트 → 커밋 → 다음. 검토 수정은 fixup 커밋(리베이스 때 합침). squash 는 저장소 규칙.
- 보고: 기능 번호/전체, 해시, `명령 — 결과`, 판단 부분.
- 크기: 한 커밋 = 한 개념. 코드 파일 3~10개·400줄 이하 권장, 15개 초과 금지(`.meta`·바이너리·생성물·순수 이동 제외). 제목에 `·` 셋 이상이면 쪼갬. 에셋은 쓰는 코드와 함께(에셋 전용 커밋은 20개 이하). 테스트는 같은 커밋(넘치면 바로 다음). 순수 이동·이름 변경은 내용 변경과 분리.
- Unity `.meta`: 원본과 같은 커밋에 모두 넣는다(`.cs.meta` 포함). 이동 때 GUID 유지. 미추적 `.cs.meta` 는 원본을 다음에 손댈 때 함께, 이 목적의 이력 재작성 금지.

## 코드 작성 원칙
- 순서: 리서치(로컬 유사 코드·웹 구현·패턴, 채택·기각 근거를 설계에) → 설계 → 구현 → 관련 테스트 → 문서.
- MVP(수동 View·순수 Presenter) + DDD(순수 도메인, 포트/어댑터). 재사용 코드는 기능 모듈 밖 공용 모듈로.
- 매직 값·흩어진 `const` 지양: 소유 모듈 한 곳·최소 노출, 설정 객체·레지스트리·주입 우선. `static` 은 상태 없는 순수 함수·확장·조립 팩토리만, `public static` 전역 값 금지.
- 네이밍은 짧고 흔한 단어. 주석은 의도·왜만.
- 문체: 주석·커밋 `~함`·명사형, 문서·PR 본문 평서 `~다`. `~합니다`·`~입니다` 금지.
- 테스트는 이번 기능 관련만 실행. 기능 완료 시 `doc-kit` 문서(의도 + PUML, 스모크 영상 포함).
- 테스트가 깨지면: 동작이 틀어졌으면 코드를 고침. 수치·문구·목록 길이·순서·호출 횟수·private 상태에 묶인 테스트는 기대값만 바꾸지 않고 계약(입력·결과) 수준으로 완화해 보고. 삭제는 먼저 물음.
- CI `if:`·`permissions:`·실행자 제한, 훅의 허용·차단 조건을 바꾸면 그 줄 위 주석에 의도·허용 범위. 권한을 넓히면 PR 본문에도.
- 출시 전 바꿀 것(임시 값·디버그 스위치·테스트 키)은 발견 즉시 저장소 출시 체크리스트 문서에 추가. 문서가 없으면 위치를 사용자에게 물음.

## 문서 작성
- 모든 문서는 스킬로: 변경 해설·완료·설계·계획·계약·규약·명세·런북·결과 보고서 → `doc-kit`, PR 본문 → `create-pr`, QA → `qa-checklist`.
- 선례·문체: `~/.claude/skills/doc-kit/references/sources.md`·`style.md`. 새 선례가 생기면 갱신.

## 티켓 (Jira·GitHub Issue)
- 발급처는 저장소마다: `~/.config/lrm-hubs/tracker_of.py <저장소 경로>` 가 `jira <키>` 면 `jira-issue`, `github` 면 `github-issue`(Issue + Project 보드). 표는 `~/.config/claude-config/trackers.tsv`, 표에 없으면 `values.env` 의 `TRACKER`.
- 발급은 스킬 상세 양식(빈 칸은 `미확인`). 보고·결정·자료는 채팅(`values.env` 의 `CHAT`: Slack 또는 Discord), 진행 기록은 티켓 댓글과 채팅 둘 다.
- 단계마다 댓글: 무엇 → 왜 → 결과 → 남은 일, 해시·PR 은 맨 아래. 팀원 누구나 읽는 말(내부 용어·AI 흔적 금지). 코드 변경 없이 닫아도 이유 댓글.

## Git
- `main`/`master`/`develop` 직접 커밋 금지, `feat/`·`fix/`·`hotfix/`·`release/` 브랜치. 병합·리베이스는 「PR 흐름」대로. 파괴적 명령은 `git-guard.sh` 가 막으니 우회 말고 사용자에게 요청.
- 공유 브랜치(main·master·develop·release/*)는 rebase·amend 금지, 병합은 `--no-ff`, 갱신은 `pull --rebase`. 작업 브랜치 기능 커밋은 squash 없이 PR(저장소 규칙 우선).
- CI 재실행(12-07): 실패한 실행만 `gh run rerun <실행 ID> --failed`. CI 를 다시 돌리려고 PR 을 닫았다 다시 열거나 같은 커밋으로 새 PR 을 만들지 않는다.
- 커밋 메시지: 한 줄 요약 + 필요 시 본문, 언어는 프로젝트 관례.

## 한국어 텍스트 (커밋·PR·주석·문서)
- 짧고 정확하게, 의미 압축. 통용 용어만(직역·신조어 금지).
- 커밋 제목 50자 이내 동사형 압축, 본문은 무엇·왜. PR 은 `create-pr` 골격, 첫 줄은 병합 판단에 영향 주는 사실, 검증은 `명령 — 결과`.
- 주석은 명사형이되 근거는 남김. `///` 는 첫 줄만 압축(파라미터·반환·예외 유지). 에러·로그는 원인 + 조치. 공개 API 문서는 정확성 우선.

## 쉬운 말 (사용자에게 가는 문서·보고)
- 처음 보는 사람 기준으로 쓴다. 맨 위에 쉬운 말 3줄 요약(무엇이 바뀌었나·왜·사용자가 할 일).
- 내부 기호(P1·fixup·ctx_·항목 코드)와 고유명사는 풀어 쓴다. 필요하면 맨 아래 참고 칸에만 둔다.
- 결정 요청은 정할 것 + 선택지 2~3개 + 추천 + 배경 한 줄. 상세 양식은 `doc-kit`.

## 보안·환경
- `.env`·키·인증서(`*.pem`, `*.keystore`, `~/.ssh`)는 읽지 않고, 시크릿을 커밋하지 않는다.
- macOS Apple Silicon. Unity 6·Flutter·Android(`Pixel_8_API_36`)·Xcode. OpenViking·Ollama·Qdrant 는 중지 상태(다시 켜지 않음). MCP: `unity-editor-mcp`(에디터 필요), `dart`(Flutter 우선). Figma/Firebase/Supabase 플러그인은 프로젝트별 `enabledPlugins` 로 켠다.

<!-- i-am-meat-proxy:start -->
## i-am-meat-proxy

공통 규칙: [WORKFLOW.md](~/.claude/meat-proxy/WORKFLOW.md). 해당 작업에서 필요한 스킬만 읽는다.
ready·병합은 「PR 흐름」을 따른다. 이미 받은 게시 승인은 재사용한다.
PR은 `create-pr`, Issue는 `manage-issues`. 초안 요청은 게시 승인이 아니다.
문서 구조·문장 편집·표현 검사는 각 글쓰기 스킬을 필요할 때 선택한다. 한국어는 답부터 짧고 정확하게 쓴다.
`i-have-adhd`는 명시적으로 호출할 때만 적용한다. 스킬 설치 위치: `~/.claude/skills`.
<!-- i-am-meat-proxy:end -->
