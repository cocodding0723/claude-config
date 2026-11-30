# QA봇 런북

> 쉬운 말 요약: `/qa` 로 제보 창을 열어 Jira 버그까지 잇는 봇이다. 코드는 설치돼 있고, 켜려면 Slack 앱 재설치와 값 두 개(QA 채널 ID, 필요하면 담당자 ID)가 필요하다. 작성일 2026-11-30, 기준 커밋 cd7a1ab.

## 흐름

1. 연키팀 구성원이 QA 채널에서 `/qa` 를 입력한다. 채널이나 그룹이 다르면 본인에게만 보이는 안내가 나온다.
2. 제보 창을 제출하면 QA 채널에 `QA #N 검수 대기`가, 검수 채널에 검수 카드가 올라온다.
3. 검수자(`SLACK_USER_ID`)만 버튼을 누른다. 발급은 Jira 버그와 첨부를 만들고 스레드에 링크를 단다. 보완 요청은 사유를 받고 제보자에게 `다시 작성` 버튼을 준다. 반려는 사유를 남기고 닫는다.

## 설정 값과 위치

값은 저장소에 쓰지 않는다. 아래 위치에만 둔다.

| 값 | 위치 | 비고 |
|---|---|---|
| QA 채널 ID | 봇 환경 파일(`~/.config/lrm-hubs/slack-bot.env`)의 `QA_CHANNEL`, 또는 `qa-bot.json` 의 `channel` | 비어 있으면 봇이 꺼진다(로그: `QA 봇 꺼짐`) |
| 검수 채널 ID | `qa-bot.json` 의 `review_channel` | 현재 값이 들어 있다 |
| Jira 접속 | 같은 환경 파일의 `JIRA_EMAIL`, `JIRA_TOKEN` | 없으면 발급이 동작하지 않는다 |
| 담당자 | 환경 파일의 `JIRA_ASSIGNEE`(계정 ID) 또는 `qa-bot.json` 의 `jira.assignee` | 비우면 담당자 없이 발급된다 |
| 상위 이슈 | `qa-bot.json` 의 `jira.parent`(이슈 키) | 비우면 상위 없이 발급된다 |
| 빌드 버전 | `qa-bot.json` 의 `version_cmd`(첫 줄을 버전으로 씀, 5초 제한) | 비우면 직전 제출 버전을 채운다 |
| 팀 그룹 | `qa-bot.json` 의 `team_handle`(현재 `연키팀`) | Slack 사용자 그룹 이름 |

## 켜는 순서

1. **앱 설정 갱신.** `hubs/slack-bot-manifest.yml` 을 Slack 앱의 App Manifest 에 붙여 넣는다. `/qa` 명령과 `files:read`, `usergroups:read` 권한이 추가돼 있다.
2. **앱 재설치.** 권한이 바뀌면 Slack 이 재설치를 요구한다. 설치를 마친 뒤 새 봇 토큰이 나오면 환경 파일에 갱신한다.
3. **값 입력.** 위 표의 `QA_CHANNEL` 을 환경 파일에 넣는다. 봇을 QA 채널에 초대한다.
4. **파일 연결.** 저장소 루트에서 `./install.sh` 를 돌려 `links.tsv` 의 `qa_*.py`, `qa-bot.json` 을 `~/.config/lrm-hubs` 에 연결한다. 라이브 파일이 저장소와 다르면 `./install.sh --dry-run --allow-live-diff` 로 먼저 목록을 본다.
5. **수신기 재시작.** `launchctl kickstart -k gui/$(id -u)/ai.lrm.slacksocket`

## 확인 절차

| 단계 | 하는 일 | 기대 결과 |
|---|---|---|
| 1 | 연키팀이 아닌 계정이나 다른 채널에서 `/qa` | 본인에게만 거부 안내 |
| 2 | 연키팀 계정이 QA 채널에서 `/qa`, 모든 칸 입력 후 제출 | QA 채널에 `QA #N 검수 대기`, 검수 채널에 카드 |
| 3 | 검수자가 `보완 요청` 후 제보자가 `다시 작성` | 창이 이전 내용으로 열리고 재제출 가능 |
| 4 | 검수자가 `발급` | LRM 버그 티켓과 첨부가 생기고 스레드에 링크가 달림 |
| 5 | 제보자가 버튼 누르기 | 상태가 바뀌지 않음(검수자만 가능) |

## 문제가 날 때

- `/qa` 가 응답이 없다: 수신기 재시작 여부와 앱 재설치 여부를 본다. 매니페스트 갱신만으로는 명령이 생기지 않는다.
- `QA 봇 꺼짐` 로그: 채널 ID 가 비어 있다.
- 팀 확인이 항상 거부된다: `usergroups:read` 권한 재설치, `team_handle` 이름 일치를 본다.
- 발급 실패: Jira 접속 값과 `jira.project`, `jira.issue_type` 을 본다. 로그에는 오류 종류와 코드만 남는다.
- 상태 파일은 작업 폴더 `qa/state.json` 이다. 직접 고치지 않는다.

## 시험

`bash tests/qa_bot/run.sh` — 가짜 Slack·Jira 로 도는 단위 시험 10개. 실제 Slack·Jira 연동은 위 확인 절차로만 검증된다.
