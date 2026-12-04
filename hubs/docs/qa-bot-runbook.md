# QA봇 런북

> 쉬운 말 요약: `/qa` 로 제보 창을 열어 트래커 이슈까지 잇는 봇이다. 채팅은 Slack·Discord, 트래커는 Jira·GitHub 중 설정(`qa-bot.json` 의 `chat`·`tracker`)으로 고른다. 아래 본문은 Slack + Jira 기준이고, Discord + GitHub 는 맨 아래 「Discord + GitHub 로 쓰기」를 본다. 강비서와 분리된 별도 Slack 앱 `강QA` 와 별도 수신기(`qa_socket.py`)로 돈다. 켜려면 앱을 새로 만들고 토큰 두 개와 QA 채널 ID 를 환경 파일에 넣은 뒤 수신기를 켜면 된다. 작성일 2026-11-30.

## 흐름

1. 연키팀 구성원이 QA 채널에서 `/qa` 를 입력한다. 채널이나 그룹이 다르면 본인에게만 보이는 안내가 나온다.
2. 제보 창을 제출하면 QA 채널에 `QA #N 검수 대기`가 올라오고, 그 글의 스레드에 검수자를 멘션한 검수 카드가 달린다.
3. 검수자(환경 파일의 `SLACK_USER_ID`)만 버튼을 누른다. 발급은 Jira 버그와 첨부를 만들고 스레드에 링크를 단다. 보완 요청은 사유를 받고 제보자에게 `다시 작성` 버튼을 준다. 반려는 사유를 남기고 닫는다.

## 설정 값과 위치

값은 저장소에 쓰지 않는다. 아래 위치에만 둔다.

| 값 | 위치 | 비고 |
|---|---|---|
| 강QA 봇 토큰 | 환경 파일의 `QA_BOT_TOKEN`(`xoxb-`) | 강QA 앱의 Bot User OAuth Token. 첨부 내려받기에도 쓴다 |
| 강QA 앱 토큰 | 환경 파일의 `QA_APP_TOKEN`(`xapp-`) | Socket Mode 용. `connections:write` 권한으로 발급 |
| QA 채널 ID | 봇 환경 파일(`~/.config/lrm-hubs/slack-bot.env`)의 `QA_CHANNEL` | 저장소에는 두지 않는다. 비어 있으면 봇이 꺼진다(로그: `QA 봇 꺼짐`) |
| Jira 접속 | 같은 환경 파일의 `JIRA_EMAIL`, `JIRA_TOKEN` | 없으면 발급이 동작하지 않는다 |
| 담당자 | 환경 파일의 `JIRA_ASSIGNEE`(계정 ID) 또는 `qa-bot.json` 의 `jira.assignee` | 비우면 담당자 없이 발급된다 |
| 상위 이슈 | `qa-bot.json` 의 `jira.parent`(이슈 키) | 비우면 상위 없이 발급된다 |
| 빌드 버전 | `qa-bot.json` 의 `version_cmd`(첫 줄을 버전으로 씀, 5초 제한) | 비우면 직전 제출 버전을 채운다 |
| 인게임 화면 목록 | `qa-bot.json` 의 `screens`(항목마다 `id`·`label`) | 제보 창의 선택 사항 드롭다운. 화면을 늘리거나 이름을 바꾸려면 이 목록을 고치고 수신기를 재시작한다. `id` 는 저장된 제보가 참조하므로 바꾸지 않는다. 키를 지우거나 비우면 드롭다운이 사라진다. 옵션은 100개까지다. 현재 목록은 비어 있어 드롭다운이 숨겨진다. 실제 화면 이름이 정해지면 채운다 |
| 팀 그룹 | `qa-bot.json` 의 `team_handle`(현재 `연키팀`) | Slack 사용자 그룹 이름 |

## 켜는 순서

강QA 는 강비서와 다른 앱이다. 강비서 앱·토큰·수신기는 건드리지 않는다.

1. **앱 생성.** Slack API 에서 Create New App → From an app manifest 로 `hubs/qa-bot-manifest.yml` 을 붙여 넣는다. 앱 이름은 `강QA`, 명령은 `/qa` 다.
2. **설치와 토큰.** 워크스페이스에 설치해 Bot User OAuth Token 을 얻고, Basic Information 에서 `connections:write` 앱 토큰을 발급한다.
3. **값 입력.** 환경 파일에 `QA_BOT_TOKEN`, `QA_APP_TOKEN`, `QA_CHANNEL` 을 넣는다(권한 600). `SLACK_USER_ID`(검수자)는 기존 값을 쓴다. 강QA 를 QA 채널에 초대한다.
4. **강비서 앱 갱신.** 강비서 앱 매니페스트를 `hubs/slack-bot-manifest.yml` 로 갱신해 `/qa` 와 `files:read`, `usergroups:read` 를 뺀다. 재설치를 요구하면 새 봇 토큰을 환경 파일의 `SLACK_BOT_TOKEN` 에 갱신한다.
5. **파일 연결.** 저장소 루트에서 `./install.sh` 를 돌려 `qa_socket.py` 와 `ai.lrm.qasocket.plist` 를 `~/.config/lrm-hubs` 에 둔다. 라이브 파일이 저장소와 다르면 `./install.sh --dry-run --allow-live-diff` 로 먼저 목록을 본다.
6. **수신기 켜기.** 처음에는 `launchctl bootstrap gui/$(id -u) ~/.config/lrm-hubs/ai.lrm.qasocket.plist`(또는 plist 를 `~/Library/LaunchAgents` 에 두고 load), 이후 재시작은 `launchctl kickstart -k gui/$(id -u)/ai.lrm.qasocket`.
7. **강비서 수신기 재시작.** QA 처리를 뺀 새 코드를 쓰도록 `launchctl kickstart -k gui/$(id -u)/ai.lrm.slacksocket`. 이 순서로 하면 `/qa` 가 두 앱에 중복 응답하는 구간이 없다.

수신기 로그는 `~/.config/lrm-hubs/qa-socket.log` 다. 토큰이 없으면 종료 코드 2 로 끝나고 한 줄만 남긴다.

## 확인 절차

| 단계 | 하는 일 | 기대 결과 |
|---|---|---|
| 1 | 연키팀이 아닌 계정이나 다른 채널에서 `/qa` | 본인에게만 거부 안내 |
| 2 | 연키팀 계정이 QA 채널에서 `/qa`, 모든 칸 입력 후 제출 | QA 채널에 `QA #N 검수 대기`, 그 글 스레드에 검수자 멘션이 든 카드 |
| 3 | 검수자가 `보완 요청` 후 제보자가 `다시 작성` | 창이 이전 내용으로 열리고 재제출 가능 |
| 4 | 검수자가 `발급` | LRM 버그 티켓과 첨부가 생기고 스레드에 링크가 달림 |
| 5 | 제보자나 다른 팀원이 카드 버튼 누르기 | 아무 일도 일어나지 않음(검수자만 가능) |

## 수정 자동 시작과 완료 알림

발급이 끝난 제보는 수정 큐(`qa/fix-queue.jsonl`)에 쌓이고, 수정 실행기(`qa_fix.py`)가 티켓마다 기능 코디네이터(`feature_open.sh`)를 연다. 모드는 작업 폴더의 `qa-fix.mode`(`off`·`dry`·`on`, 기본 `off`)로 정하고, 상한·문구는 `qa-fix-policy.tsv` 한 곳에서 바꾼다. 처음에는 `dry` 로 `qa/fix-log.jsonl` 의 `would_send` 를 확인한 뒤 `on` 으로 바꾼다.

수정 허브의 코디네이터는 draft PR 이 열리면 아래 명령을 한 번 부른다.

```
python3 ~/.config/lrm-hubs/qa_notify.py --ticket LRM-123 \
  --summary "무엇을 왜 고쳤나 한두 문장" --pr https://github.com/<조직>/<저장소>/pull/<번호> \
  [--image <전 화면 경로> --image <후 화면 경로>]
```

- 동작: 큐에서 티켓 키로 QA 글을 찾아 그 스레드에 제보자 멘션·요약·PR 링크를 올리고 Jira 에 같은 요지의 댓글을 남긴다. 같은 티켓의 수정 허브는 `closed` 로 기록되어 동시 허브 상한(`hubs_open_max`)에서 빠진다.
- 요약: 무엇을 왜 고쳤는지만 쓴다. 제보 본문은 인용하지 않는다. 멘션·링크 문법은 무력화되고 길이는 `summary_max` 로 잘린다.
- PR: `https://` 주소만 받는다. 아니면 거부한다(종료 코드 2).
- 이미지: `--image` 로 준 경로 중 실제 파일인 것만, `images_max` 개까지 같은 스레드에 올린다. 파일이 없거나 경로를 안 주면 스레드에 `이미지 없음` 한 줄이 나온다. 이미지를 올리려면 강QA 앱에 `files:write` 권한이 있어야 한다(매니페스트에 반영됨, 권한 추가 뒤 재설치).
- 같은 티켓·같은 PR 로 다시 부르면 무시한다. 큐에 없는 티켓은 거부한다(종료 코드 2). 토큰·설정을 못 읽으면 종료 코드 1 이고 알림은 가지 않는다(고친 뒤 다시 부르면 된다).
- 토큰은 명령이 환경 파일에서 직접 읽는다. 출력과 로그에는 값이 나오지 않는다.

실행기는 `on` 모드에서 같은 환경 파일로 시작 알림("수정 담당이 배정됨")을 보낸다. 환경을 못 읽으면 알림 없이 허브만 열고 stderr 에 사유 종류를 남긴다.

## 문제가 날 때

- `/qa` 가 응답이 없다: `ai.lrm.qasocket` 실행 여부와 `qa-socket.log` 의 `연결됨` 을 본다. 강QA 앱에 명령이 등록됐는지, 앱이 워크스페이스에 설치됐는지도 본다.
- `QA 봇 꺼짐` 로그: 로그에 적힌 이름(`QA_CHANNEL`)이 환경 파일에 비어 있다. 값은 로그에 남지 않는다.
- `QA_APP_TOKEN … 없음` 로그: 환경 파일의 토큰 두 개를 확인한다.
- 팀 확인이 항상 거부된다: 강QA 앱의 `usergroups:read` 권한 재설치, `team_handle` 이름 일치를 본다.
- 발급 실패: Jira 접속 값과 `jira.project`, `jira.issue_type` 을 본다. 로그에는 오류 종류와 코드만 남는다.
- 상태 파일은 작업 폴더 `qa/state.json` 이다. 직접 고치지 않는다.

## 시험

`bash tests/qa_bot/run.sh` — 가짜 Slack·Jira 로 도는 단위 시험(수신기 위임·ack 순서·예외 생존 포함). 실제 Slack·Jira 연동은 위 확인 절차로만 검증된다.

## Discord + GitHub 로 쓰기

구조: 흐름 핵심(`qa_core.py`: 상태·저장소·수정 큐·제외 판정)에 채팅 어댑터(`qa_bot.py` Slack, `qa_discord.py` Discord)와 트래커 어댑터(`qa_jira.py`, `qa_github.py`)를 끼운다. 설정 파일이 둘 중 무엇을 쓸지 정한다.

| 값 | 위치 | 비고 |
|---|---|---|
| 채팅·트래커 선택 | `qa-bot.json` 의 `chat`(`slack`·`discord`), `tracker`(`jira`·`github`) | 비우면 slack·jira |
| GitHub 저장소·보드 | `qa-bot.json` 의 `github.repo`·`owner`·`project`·`key_prefix`·`labels`·`priority_labels` | 키는 `<key_prefix>-<번호>`(예 AA-12). gh CLI 인증을 그대로 씀 |
| 심각도 → 우선순위 | `qa-bot.json` 의 `severities` | 양식 5번째 칸에 그 단어가 있으면 해당 우선순위, 없으면 Medium |
| 봇 토큰·검수자 | `~/.config/lrm-hubs/discord-bot.env` 의 `DISCORD_BOT_TOKEN`·`DISCORD_USER_ID` | 기존 알림 봇과 같은 파일 |
| QA 채널·서버·역할 | 같은 파일의 `QA_CHANNEL`·`DISCORD_GUILD_ID`·`QA_ROLE_ID` | 역할을 비우면 채널 안 누구나 `/qa` 가능. `QA_CHANNEL` 이 비면 봇이 꺼짐 |

AllAdrift 예시는 `hubs/qa-bot.alladrift.example.json` 이다.

흐름: QA 채널에서 `/qa` → 5칸 양식 창(제목·빌드 버전과 씬·재현 순서·기대 vs 실제·심각도와 기타) → 채널에 `QA #N` 글과 그 글의 스레드 → 스레드에 검수 카드(발급·보완 요청·반려 버튼, 검수자만). 스크린샷·영상은 스레드에 올리면 발급 때 모아 이슈 본문 「근거」에 메시지 링크로 남긴다(GitHub 는 파일 업로드를 지원하지 않음). 발급 뒤 수정 큐·`qa_fix`·`qa_notify` 는 Slack 과 같고, 알림은 같은 스레드로 간다.

켜는 순서:

1. **Discord 앱.** Developer Portal → Bot 에서 Message Content Intent 를 켠다. 봇에 QA 채널의 채널 보기·메시지 보내기·스레드 만들기·스레드에 보내기·파일 첨부·메시지 기록 보기 권한을 준다.
2. **python.** `python3 -m venv ~/.config/lrm-hubs/venv && ~/.config/lrm-hubs/venv/bin/pip install discord.py`.
3. **값 입력.** `discord-bot.env` 에 `QA_CHANNEL`·`DISCORD_GUILD_ID`(·`QA_ROLE_ID`)를 넣는다(권한 600). 설정 파일을 예시에서 만든다.
4. **파일 연결.** `./install.sh` 로 `qa_discord*.py`·`qa_github.py`·`qa_core.py`·`ai.lrm.qadiscord.plist` 를 둔다.
5. **수신기 켜기.** `launchctl bootstrap gui/$(id -u) ~/.config/lrm-hubs/ai.lrm.qadiscord.plist`. 연결되면 서버에 `/qa` 가 등록되고 로그(`qa-discord.log`)에 `연결됨` 이 남는다.

시험: `bash tests/qa_discord/run.sh`, `bash tests/qa_github/run.sh` — 가짜 Discord·gh 로 도는 단위 시험. 실제 연동은 위 「확인 절차」를 Discord 에서 같은 순서로 밟아 확인한다.
