# 크래시 자동 티켓 야간봇 운영 요약

2026-12-02 재가동. 봇 본체는 저장소 밖 `~/.orca-triage/LoveRevolutionMaker/`에 있다. 이 문서는 재가동에 바뀐 점과 운영 방법만 적는다.

## 결론

- Crashlytics 의 live·dev 두 앱을 매 회차 조회하고, 게이트 5개를 모두 채운 확정 버그만 LRM Jira 티켓으로 자동 발급한다.
- 스모크 사본·기기 크롤은 범위 밖이다. 없으면 해당 단계를 건너뛰는 Crashlytics 전용 모드로 돈다.

## 구성

| 항목 | 값 |
|---|---|
| 봇 작업 공간 | `~/orca/workspaces/LoveRevolutionMaker/lrm-nightbot` (브랜치 `lrm-nightbot`, origin/dev 기준) |
| Firebase MCP | 이 공간의 `.mcp.json`(git 무시 파일)이 `npx firebase-tools@latest mcp --only core,crashlytics` 를 띄운다. `settings.local.json` 의 `enabledMcpjsonServers` 로 승인하고, 쓰기 도구(노트·이슈 수정·배포·생성)는 deny |
| live 앱 | 프로젝트 `loverevolutionmaker`, `1:277298871158:android:27d8c09c1adb78e833d857` |
| dev 앱 | 프로젝트 `loverevolutionmaker-dev`, `1:1328008623:android:06f2495d5ecbe1b6e7335a` |
| 자동 작업 | `LRM 스모크 트리아지` 매시 05분, `LRM Jira 담당 수정` 매시 35분 (Asia/Seoul) |
| 실행 창 | `precheck.sh` 판정. 평일 01:00~07:00, 금 19:00~월 01:00. 창 밖은 `skipped_precheck` |
| 지문 | live `cl-<id 앞 8자리>`, dev `cl-dev-<id 앞 8자리>` |

## 운영

- 멈춤: `touch ~/.orca-triage/LoveRevolutionMaker/.pause`. 재개는 파일 삭제.
- 끄기: `orca automations edit <id> --disabled`. id 는 `orca automations list --json`.
- 즉시 1회: `orca automations run <id>` (창 밖이면 precheck 가 막는다).
- 등록·갱신: `register-automations.sh [--disabled]`. 같은 이름이 있으면 프롬프트만 갱신한다.
- 산출: `ledger.jsonl`(앱 구분 `app: live|dev`), `findings/`, `jira-drafts/`, `reports/`.

## 첫 회차 결과 (2026-12-03)

| 회차 | 결과 | 원인 |
|---|---|---|
| 01:05 | 실패 | 플러그인 방식 Firebase MCP 가 자동 세션에 안 뜸(회차 중 설치돼 파일 없음) |
| 01:12 | 실패 | 기본 Firebase MCP 에는 Crashlytics 도구가 없다. `--only core,crashlytics` 필요 |
| 01:14 | 성공 | live·dev 조회 기록(`evidence/20261203-01c/crashlytics.json`: live 2, dev 1). 티켓 LRM-1056 발급, probe 2건 |

## 알려진 한계

- 플러그인(`firebase@claude-plugins-official`)으로는 Crashlytics 도구가 노출되지 않는다. `.mcp.json` 방식을 유지한다.
- Firebase 로그인이 만료되면 두 앱 조회가 모두 실패한다. 조치: `firebase login --reauth`.
- 게이트 2(실기기 사용자 2명 이상)는 dev 앱에도 그대로 적용된다. dev 는 사용자가 적어 이 기준으로는 확정이 어렵다. 첫 회차 뒤 재논의한다.
- 봇 작업 공간의 git 쓰기는 `settings.local.json` 의 deny 로 막혀 있다. 수정 워크트리가 `git commit` 을 필요로 하면 이 규칙을 조정해야 한다.
- 자동 작업의 `runContext.path` 는 메인 체크아웃으로 찍히지만 실제 실행은 `lrm-nightbot` 이다(01:14 회차에서 이 공간의 `.mcp.json` 을 읽어 조회에 성공).
