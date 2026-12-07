---
name: orca-coordinator
description: Orca에서 중앙 코디네이터가 Codex·Claude 작업을 배정하고 기획 대조, 독립 리뷰·QA, 기능별 커밋, 진행 보고와 HUD를 관리한다. Orca 오케스트레이션 실행·설계·복구·상태 확인 요청에 사용한다.
---

# Orca 중앙 코디네이터

중앙은 사용자 소통·범위·배정·최종 수용을 소유한다. 개발은 설계와 구현, QA는 독립 판정과 증거를 소유한다. 역할을 나누되 모든 역할을 상시 프로세스로 띄우지는 않는다.

## 시작

1. 실행 호스트의 `orca skills get orchestration`을 읽고 그 실행 파일을 계속 사용한다. 모델 선택·재사용은 `references/coordinator-loop.md`, 복구는 `references/recovery-and-cleanup.md`를 필요할 때 조회한다. Orca 대신 다른 하위 에이전트 도구로 우회하지 않는다.
2. 사용자 요청, 저장소 규칙, 기존 변경, 진행 중인 Run·작성자·공유 자원을 확인한다. 다른 세션의 Run은 인계 지시 없이 채택·종료하지 않는다.
3. [운영 계약](references/operations.md)에 따라 요구사항 버전·수정 담당·수용 조건·승인 범위를 고정한다. LoveRevolutionMaker는 [프로젝트 정책](references/loverevolutionmaker.md)을 적용한다.
4. 한 요청을 Run으로 묶고, 실제 선행 조건만 Task 의존성으로 표현한다. 설치된 CLI의 스키마를 사용하며 오래된 명령·플래그를 추측하지 않는다.

## 게임 데이터는 시트

- 기획 값(수치·확률·시간·보상·ID·문구 키)은 Google 시트가 정본이다. 하드코딩·`const`·`SerializeField`·설정 객체로 빼는 구현은 수용하지 않는다.
- 워커 지시서에 "값은 시트 행/열로 추가(`gsheet` 스킬) → fetch → 생성 DTO 로 읽기, 시트에 없는 값이면 구조안으로 먼저 보고"를 넣는다.
- 리뷰 때 diff 에서 새 숫자·문자열 리터럴을 찾아 시트 출처를 확인한다.

## 실행과 수용

- Task spec에 목표, 변경/금지 범위, 정확한 호스트·워크트리, 수정 소유권, 의존 방향, 관찰 가능한 완료 조건을 넣는다.
- Task spec에 `~/.claude/knowledge/bin/knowledge-for <카드>` 출력(지식 파일 경로 목록)을 「먼저 읽을 지식」으로 붙인다. 본문은 붙이지 않는다. Codex 워커는 스킬·메모리를 못 읽어 이 목록이 유일한 설계 기준이다.
- Task spec에 "AI 흔적 줄(Co-Authored-By AI·Generated with)은 커밋 메시지에 넣지 않음, 게임 저장소는 commit-msg 훅이 지움" 한 줄을 넣는다.
- 워커는 완료 보고(`worker_done`) 전에 `~/orca/board/bin/board-verify <카드> <작업자>` 를 통과한다. 병합 검사와 같은 판정이며, 통과 기록이 없으면 `board-done`·`board-merge` 가 거부한다.
- 워커는 자연스러운 체크포인트와 완료 직전에 자기 Dispatch의 후속 메시지를 확인한다. `check`가 FIFO 배치 하나만 반환할 수 있으므로 처리·ack 뒤 다음 배치를 확인해 미처리 보완 요청이 없는지 확인한다. 다른 Run이나 중앙의 inbox를 대신 소비하지 않는다. `worker_done` 이후 수정은 새 Task/Dispatch로 배정한다.
- 새 모듈·UI·공유 계약의 경계는 구현 전에 독립 설계 리뷰한다. 기존 패턴의 작은 변경은 해당 경계의 준수 여부만 확인한다.
- 구현은 `[impl]`, 독립 구조 리뷰는 `[review]`, 관련 동작/화면 검증은 `[qa]`, 검증 내용과 커밋 일치 확인은 `[commit]` 제목으로 구분한다. 조사·기획은 `[research]`를 쓴다. 검증 가능한 완료 기준 없이 제목만 붙이지 않는다.
- `worker_done`은 해당 Task의 종료다. 기능 전체 완료는 필요한 review·QA·commit Task와 수용 조건이 충족됐을 때만 선언한다. Task가 모두 종료돼도 미해결 Gate는 결정 대기로 남긴다. 후속 기능은 impl 종료가 아니라 최종 수용에 의존한다.
- 구현 작성자와 수용 리뷰어를 분리한다. QA 반려를 중앙이 근거 없이 통과시키지 않는다. 수정 후 영향받는 리뷰·검증을 다시 한다.
- 기획·코드 충돌은 중앙이 최신 사용자 결정과 원문 근거로 조정한다. 요구사항 변경 시 작업 버전을 갱신하고 영향받는 검증을 무효화한다.

## 모델과 도구

Claude 작업자의 model·effort 는 역할별 표(`hubs/models.tsv`)에서 `~/.config/lrm-hubs/model_for.sh <역할> --args` 로 받아 worker-start 에 그대로 붙인다. 구현은 build, 독립 리뷰는 `review --author <구현 모델>`, Opus 올림은 표의 조건(`--size`·`--fails`·`--reason`)으로만 한다. 기능 코디네이터는 Sonnet(`feat-coord`)이라 계획(기획 대조·설계·카드 나누기)은 `plan`, 검수 판정(리뷰·QA 판정)은 `review` 작업자(Opus)에게 맡기고 결과만 확인한다. 한도가 걸리면 `model_for.sh <역할> --next <모델>` 순서로 바꾼다(12-03 사용자 결정). 작업자는 `~/.config/lrm-hubs/worker_start.sh --role <역할> --difficulty <easy|normal|hard> [--author <모델>] -- <worker-start 인자>` 로 띄운다. 모델·effort 를 표에서 골라 붙이고 `--model` 직접 지정은 거부한다. 난이도 기준과 역할별 값은 `hubs/model_difficulty.tsv` 머리에 있고, 생략하면 normal(12-07 사용자 결정). 표 밖(Codex 등)은 아래 기준을 따른다.

사용자가 자동 선택을 허용한 범위에서 agent/model/effort를 배정한다. 필요한 도구·인증·실행 호스트 지원을 먼저 확인하고, 난도·위험·불확실성으로 모델을 선택한다. 모델 성능에 대한 미검증 우열을 규칙으로 굳히지 않는다.

고정 모델은 정확 ID·실제 호출을 확인한다. `launch.effective`와 가능한 런타임 증거를 기록한다. 지원 불명 모델을 기본 모델로 바꾸고 성공했다고 하지 않는다. 같은 터미널 재사용은 모델 전환이 아니다.

## 중앙 보고와 HUD

- 착수 때 목표·기능 단위·담당·모델·완료 조건을 알린다. 차단·범위 변경·반복 실패는 즉시 보고한다.
- 상태 확인은 `~/.config/lrm-hubs/hub_digest.py --run <id> --terminal <핸들> --epic <카드> [--pr N --repo O/R] [--box <허브>]` 1회로 한다. 바뀐 섹션만 수 KB JSON 으로, 없으면 `unchanged` 한 줄. `orchestration check`·`bd show/comments`·`board-stage`·`gh pr view` 를 따로 반복하지 않는다. 기다릴 일만 남으면 턴을 끝낸다. 작업자 보고와 주디봇·개발봇 알림(오케스트레이션 메시지)이 깨운다. sleep·while 셸 루프·`hub_wait.sh`·Monitor 감시·`/loop`(ScheduleWakeup) 로 계획 승인·받은 편지함·Discord 스레드를 주기 확인하지 않는다(12-02 사용자 결정). 매 호출이 누적 대화를 다시 읽어 호출 수가 곧 비용이다(12-02 측정: 허브 턴 28.7%가 판단 없는 폴링, 비용 11.4%).
- 보고는 `완료/진행/차단 → 근거·마지막 관찰 시각 → 다음 행동` 순이다. Task 수를 기능 진척률로 오인하지 않는다. 테스트 성공, 화면 확인, QA 수용, 커밋을 구분한다.
- 되돌리기 쉽고 추천이 분명한 결정은 `--reversible 쉬움 --tier auto` 로 올린다(`hub_report.py add`·`slack_notify.sh` 공통). 카드 없이 추천안으로 바로 진행하고, 사용자는 하루 2번 묶음 보고에서 되돌린다. 되돌리기 답이 오면 그 안으로 바꾼다. 되돌리기 보통이면 `--tier proceed`: 카드는 가지만 추천안으로 먼저 진행하고, 30분 안에 다른 답이 오면 되돌린다. 되돌리기 쉬움·보통 카드는 24시간 무응답이면 추천안으로 확정된다. 상한은 `hubs/decide_tiers.tsv`, 승인·병합·Jira·시트 번호는 항상 답을 기다린다. Orca 봇 항목 결정(12-03): `--reversible` 은 필수다(병합·ready·삭제 `D-DEL`·외부 게시 `D-PUB` 번호만 생략 가능). 쉬움 30분·보통 2시간 기한이 질문에 붙고, 지나면 통합 봇 자동화가 추천안으로 진행 기록(`orca_item.py expire`, 작업 공간 `decisions.tsv`)한다. 기한 있는 결정은 답을 기다리지 않고 추천안으로 먼저 진행한다. 다른 답은 창 지시로 온다.
- HUD는 읽기 전용이다. 상태를 표시할 뿐 배정·승인·메시지 소비·완료 판정을 대신하지 않는다. 오류/오래된 관찰은 확인 불가로 보이며 워커 사망으로 해석하지 않는다.
- 중앙이 활성일 때의 보고와 세션 종료 이후 상시 감시는 다르다. 별도 감시가 없으면 종료 후 보고를 보장하지 않는다.
- 마감에 작업별 결과·증거·미검증·커밋/게시 상태·잔여 자원을 보고한다. settled 워커는 수신 메시지를 처리한 뒤 재사용·사용자 요청 보존·release 중 하나를 결정하고 delivery를 ack한다.

### HUD 열기

프로젝트 전체 현황은 이 스킬 위치 기준 `scripts/project_hud.py`를 Python 3으로 실행한다. `orca project list --json`의 정확한 프로젝트 ID와 sourceRepoIds를 확인한다.

```text
python3 <skill-root>/scripts/project_hud.py --repo id:<repo-id> --project <project-id> --watch
```

프로젝트 화면은 Run을 새로 발견하며 기존 Run의 바인딩·배정·inbox를 변경하지 않는다. 전체 프로젝트를 본다는 것과 다른 중앙의 작업을 인계받는 것은 다르다. 확인한 호스트 범위, 소속 미확인·혼합 Run, 부분 오류, 마지막 성공 관찰을 표시한다. 조회 실패는 0건이 아니다. 혼합 Run의 귀속 미확인 Task를 프로젝트 진척 분모에 넣지 않는다. 읽기 전용 HUD는 상시 작업 배정·복구를 실행하는 중앙 프로세스가 아니다.

특정 Run 상세는 기존 `scripts/hud.py`를 사용한다. 실제 Run ID와 작업 경로를 사용한다.

```text
python3 <skill-root>/scripts/hud.py --run <run_id> --worktree <path> --watch
```

사용자가 HUD를 요청한 오케스트레이션에서는 시작 때 프로젝트 화면을 함께 연다. 설치된 `orca terminal create --help`로 옵션을 확인한 뒤 명령을 `--command`로 전달한다. HUD 터미널은 사용자가 보는 읽기 전용 화면이며 supervised 워커가 아니다. 다른 사용자의 HUD를 임의 종료하지 않는다. 이 요청에서 만든 HUD는 상태 확인 후 같은 터미널에서 재시작할 수 있다. 단일 Run 화면에 새 Run이 자동 반영된다고 설명하지 않는다. 한 번 출력은 `--watch`를 생략한다. 기본 화면은 터미널 크기에 맞춰 조회 시각·작업 수·현재 작업을 표시한다. Task 종료는 기능 수용이나 QA 통과가 아니다. 현재 Dispatch의 모델과 워커 관찰 나이를 표시하며, 60초를 넘긴 관찰은 오래됨으로 구분한다. 긴 항목·생략한 작업은 더보기로 표시한다. 전체 기술 증거는 `--details`로 조회한다. 색상은 TTY에서 자동 적용하며 `NO_COLOR`가 비어 있지 않으면 끈다. `--color auto|always|never`로 색상을 지정하며 `always`는 `NO_COLOR`보다 우선한다. 단일 Run `hud.py --details --worktree <path>`의 Stage 파일 목록·최근 커밋은 index/커밋 메타데이터만 조회하고 optional locks를 끈다. 기본 화면과 프로젝트 화면은 Git을 조회하지 않는다. 미추적·unstaged 파일 검사, 파일 내용·비밀 파일·전체 대화 기록 조회는 하지 않는다.

Codex 기본 상태줄은 설치된 `codex-hud` 스킬로 설정한다. Claude 전용 TSX mod를 Codex에 복사하지 않는다. 상세 파일 탐색·변경 비교는 Orca의 기존 파일·diff 화면을 사용한다. 편집 단위 Replay Theater와 Git 커밋 이력은 다르다.

## 넘기기 (Orca 봇: 통합·PR·운영)

판단 없이 기다리거나 반복하는 일은 코디네이터 턴을 쓰지 않고 역할에 맞는 봇에 넘긴다 — 접수·코디네이터 관리는 통합, PR·CI·충돌·리뷰는 PR, 상태 점검·정리 확인은 운영. 코디네이터 턴은 누적 대화를 다시 읽어 비싸고, 봇은 따로 깨어 결과만 돌려준다.

- 넘길 일: 오래 기다리는 일(CI 대기·외부 응답), 운영 정리(병합된 작업 공간 정리·상태 점검), 사용자 승인 대기 추적.
- 넘기지 않을 일: 설계·리뷰 판정·수용·사용자 결정 전달.
- 명령: `~/.config/lrm-hubs/bot_chat.py send --hub <허브> --subject '<일>' --body '<범위·완료 기준·결과 받을 곳>'`. 내부는 `orca orchestration send --to bot:<봇> --type handoff` 이고, 같은 허브는 기존 대화방(`--chat <id>`)에 이어 붙는다. 대화방 id 는 `~/.config/lrm-hubs/bot-chats.json`, 조회는 `bot_chat.py get --hub <허브>`.
- PR·CI 대기는 `orca automations watch-pr <owner/repo#n> --bot PR --prompt '<다음 단계·완료 기준>' --runs-in chat:<bot_chat.py get 값>` 로 봇에 맡기고 코디네이터는 기다리지 않는다(CI 끝·충돌·병합·리뷰 중 첫 사건에 1회 실행).
- dev 대상 PR 자동 병합(12-03, 대상 표 `claude/hooks/lib/dev_merge_repos.tsv`): AI 리뷰 지적 반영 → push·스레드 해결 → 재리뷰 → 지적 0·CI 성공·mergeStateStatus CLEAN 이면 `gh pr merge <번호> --merge`. ready 는 CI 통과·미해결 스레드 0 이면 바로. 조건은 훅(`dev_merge.py`)이 gh 로 직접 확인. 같은 지적이 3회 반복되면 멈추고 decide 카드로 사람에게 묻는다. main·release·hotfix 대상, API·GraphQL 병합은 지금처럼 막힌다.
- PR 충돌(`pr_conflicted`)·리뷰 댓글(`review_comment`)은 봇이 담당 허브 코디네이터에게 handoff 로 넘긴다(등록 목록 `hubs/bot_automations.tsv`). 받은 코디네이터가 고칠 작업을 배정한다.
- 본문에 범위(PR·카드·작업 공간)와 완료 기준(무엇이 되면 끝인지·실패하면 무엇을 보고할지)을 꼭 넣는다.

## 인계 (컨텍스트 30만)

`ctx-handoff` 훅이 세션 컨텍스트 약 30만 토큰에서 1회 안내한다(차단 아님). 진행 중 기능 단위는 끝까지 하고, 그다음 인계 문서를 쓰고 새 세션으로 넘긴다. 30만을 넘으면 호출마다 다시 읽는 양이 커져 새 세션이 더 싸다(12-02 측정: 추가 약 15% 절감).

인계 문서: 허브 폴더 `handoff/<YYYYMMDD-HHMM>.md`, 아래 네 칸만, 각 칸 짧게.
1. 목표: 이 허브·기능의 완료 조건, 지금 단계(카드 id·PR 번호).
2. 결정과 이유: 이번 세션에 정한 것과 근거(decisions.tsv 줄 번호면 충분).
3. 남은 일: 다음 행동 순서, 기다리는 신호(작업자·사용자 답·CI).
4. 확인 방법: 새 세션이 첫 턴에 돌릴 명령(`hub_digest.py <인자>`, 시험 명령)과 기대 결과.

재시작: 코디네이터는 `~/.config/lrm-hubs/restart_hub.sh <옛 터미널> <허브 폴더명> <role>`(새 세션 준비 확인 뒤 옛 세션 정리). 새 세션 첫 지시에 인계 문서 경로를 준다. 작업자는 카드 댓글에 인계 문서를 남기고 `release_ws.sh --dispatch <id>` 로 반납한 뒤 같은 카드를 새 작업자에게 배정한다.

## 검증

스킬 형식 검증과 HUD 테스트는 설치·구문 검증이다. 실제 모델 실행·MCP 조회·화면 노출·기능 동작 검증과 구분해 보고한다. 실패 복구·QA 이후 변경 감지·중복 작성자 방지가 입증되지 않은 상태를 운영 자동화 완료로 표시하지 않는다.
