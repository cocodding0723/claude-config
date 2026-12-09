# orca-main 새 맥 설치 안내

다른 맥에 메인 코디네이터(orca-main)와 허브 스크립트·옆 패널을 한 번에 까는 순서다. 기준은 이 저장소의 `install.sh` 하나이며, 시크릿(봇 토큰)은 저장소에 없고 설치 뒤 직접 입력한다. 작성일은 2026-11-10 이다.

## 쉬운 말 3줄 요약

- 무엇이 바뀌었나: 저장소를 받아 `./install.sh` 를 한 번 돌리면 메인 스킬·허브 스크립트·옆 패널이 모두 제자리에 깔린다.
- 왜: 예전 압축본에는 허브 스크립트 일부·연결 스킬·Slack 수신 서비스·옆 패널이 빠져 새 맥에서 메인이 돌지 않았다.
- 사용자가 할 일: 값 파일 하나를 만들고, 설치 뒤 Slack 토큰 파일을 직접 채우고, 패널 수집기를 켜는 명령 한 줄을 실행한다.

## 0. 알아야 할 것

| 용어 | 뜻 |
|---|---|
| 값 파일 | `~/.config/claude-config/values.env`. 실명·DM 채널 ID 처럼 계정에 묶인 값. 저장소에는 양식(`values.env.example`)만 있다 |
| 시크릿 파일 | `~/.config/lrm-hubs/slack-bot.env`. Slack 봇 토큰. 설치기는 이 파일을 만들거나 읽지 않는다 |
| 메인 설정 | `~/.config/lrm-hubs/main.env`. 허브 폴더·스크립트 위치·메인 터미널 핸들. 양식은 `skills/orca-main/references/main.env.example` |
| 옆 패널 | Claude Code mod `lrm-board`. `panel-auto.json` 을 5초마다 읽어 작업판(`bd`)의 결정·승인·할 일·진행과 허브 상태를 보여 준다 |
| 패널 수집기 | launchd 서비스 `ai.lrm.panelcollect`. 90초마다 허브 상태·결정 대기·최근 기록·쉬는 자원·PR 수를 `panel-auto.json` 에 쓰고, 옆 패널이 `panel.json` 과 함께 읽어 그린다. 자세한 것은 `hubs/docs/panel.md` |

설치기가 까는 것(전부 `links.tsv` 에 있다):

| 항목 | 저장소 위치 | 설치 위치 | 방식 |
|---|---|---|---|
| orca-main 스킬 | `skills/orca-main` | `~/.claude/skills/orca-main` | 링크 |
| 연결 스킬(orca-hub-create·orca-coordinator·doc-kit·pretty-code 등) | `skills/*` | `~/.claude/skills/*` | 링크(일부 render) |
| 허브 스크립트(restart_hub·resume_all·unity_slot 등) | `hubs/scripts` | `~/.config/lrm-hubs` | 링크 |
| pick_host.sh | `skills/orca-hub-create/scripts` | `~/.claude/skills/orca-hub-create/scripts` | 링크 |
| 옆 패널 mod | `hubs/mods/lrm-board` | `~/.claude/dev-mods/<mod id>/lrm-board` (Orca 세션이 읽는 위치, 11-11 실측) | 복사(`__HOME__` 치환) |
| 패널 수집기·plist | `hubs/scripts/panel_collect.{sh,py}`, `hubs/launchd/ai.lrm.panelcollect.plist` | `~/.config/lrm-hubs`, `~/Library/LaunchAgents` | 링크, plist 는 복사(`__HOME__` 치환) |

## 1. 설치 순서

1. **받기.** 압축본이면 원하는 곳(권장 `~/orca/claude-config`)에 풀고, git 으로 받으면 `git clone <저장소 주소> ~/orca/claude-config` 한다. 링크가 이 폴더를 가리키므로 설치 뒤 옮기지 않는다.
2. **값 파일 만들기.**
   ```sh
   mkdir -p ~/.config/claude-config
   cp values.env.example ~/.config/claude-config/values.env
   chmod 600 ~/.config/claude-config/values.env
   ```
   편집기로 열어 `KEY=값` 을 따옴표 없이 채운다. 빈 키가 있으면 설치기는 아무것도 바꾸지 않고 멈춘다.
3. **의존성 점검.** `./install.sh --doctor`. `MISS` 줄이 있으면 그 줄의 조치를 하고 다시 돌린다. `WARN` 은 선택 항목이라 설치를 막지 않는다. 아무것도 바꾸지 않는다.
4. **미리 보기.** `./install.sh --dry-run`. 만들 링크·복사본이 나온다. 이미 쓰던 맥에서는 라이브 파일이 저장소와 다르면(`LIVE-NEWER`·`LIVE-ONLY`) 목록 없이 멈춘다. 목록만 보려면 `./install.sh --dry-run --allow-live-diff`(아래 「5. 알려진 한계」).
5. **설치.** `./install.sh`. 덮어쓰는 파일은 `~/.claude-config-backup/<시각>/` 으로 옮긴 뒤 처리한다. 끝에 「설치 뒤 할 일」이 나온다.
6. **시크릿 입력.** 설치기가 `[필요]` 로 알린 파일을 직접 만든다. 값은 Slack 앱 설정 화면에서 복사해 넣는다.
   ```sh
   # ~/.config/lrm-hubs/slack-bot.env (편집기로 작성)
   SLACK_BOT_TOKEN=
   SLACK_USER_ID=
   ```
   ```sh
   chmod 600 ~/.config/lrm-hubs/slack-bot.env
   cp ~/.claude/skills/orca-main/references/main.env.example ~/.config/lrm-hubs/main.env
   chmod 600 ~/.config/lrm-hubs/main.env
   ```
   `main.env` 는 열어서 `HUB_ROOT` 같은 경로를 이 맥에 맞춘다. 토큰은 `main.env` 에 넣지 않는다.
7. **패널 수집기 켜기.** 읽기·수집만 한다.
   ```sh
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.lrm.panelcollect.plist
   ```
   PR·CI 수를 보려면 `~/.config/lrm-hubs/panel.env.example` 을 `panel.env` 로 복사해 `PANEL_GH_REPOS=owner/repo` 를 채운다(비우면 gh 를 부르지 않는다).
8. **Orca·메인 시작.** Orca 앱을 열고(`orca open`, `orca status` 로 확인) 메인 체크아웃(기본 `~/orca/LoveRevolutionMaker`) 터미널에서 Claude Code 를 띄워 `/orca-main` 을 실행한다. 메인 터미널 핸들을 한 번 기록한다.
   ```sh
   ~/.config/lrm-hubs/set_main_terminal.sh <orca terminal list --json 의 메인 핸들>
   ```
9. **확인.**
   - `./install.sh --check` → `점검 통과: 문제 없음`
   - `./install.sh --doctor` → `요약: 필수 누락 0`
   - `tail -3 ~/.config/lrm-hubs/panel-collect.log` 에 `collect ok hubs=ok …` 가 쌓인다.
   - 새 Claude Code 세션에서 `/lrm-board` 로 옆 패널이 열리고 맨 위에 ⚠️ 가 없다.

## 2. 되돌리기

`./install.sh --restore ~/.claude-config-backup/<시각>`. 그 설치가 만든 링크·복사본을 지우고 백업한 원래 파일을 제자리로 돌린다. 두 번 돌려도 같은 결과다. 시크릿 파일과 직접 적재한 launchd 서비스는 설치기가 만든 것이 아니라 되돌리지 않는다. 폴러를 내리려면 `launchctl bootout gui/$(id -u)/ai.lrm.slackpoll`.

## 3. 배포용 압축본

`scripts/make_dist_zip.sh [ref]` 가 git 에 추적된 파일만 담은 zip 을 `~/Documents/90_정리기록/배포/orca-main-install-<YYYYMMDD>.zip` 로 만든다. 만들기 전에 토큰·이메일·사용자 홈 절대 경로·이 맥 사용자명·Slack ID 형태·금지 파일 이름(`.env`·`.env.*`·키·`.bak`·`__pycache__` 등)·허용 확장자 밖 바이너리를 검사해 하나라도 걸리면 zip 을 만들지 않는다. 바이너리도 토큰 형태는 검사한다. 걸린 위치는 파일:줄만 보여 주고 값은 출력하지 않는다. 실명 검사가 필요하면 `DIST_DENY_PATTERN=<정규식>` 을 붙인다. 내부 호스트(Tailscale 대역 IP)·회사 Jira 도메인·개인 `github.io` 주소는 시크릿이 아니라 경고로만 보고하고(종류·파일 수만, 값은 출력하지 않음) zip 은 만든다. `--strict-internal` 을 주면 경고도 중단한다. **zip 에 내부 호스트·회사 도메인 주소가 들어 있을 수 있으니 다른 사람과 공유하기 전에 확인한다.** ref 기본값은 `HEAD` 이며, 병합 뒤에는 `scripts/make_dist_zip.sh main` 으로 다시 만든다. 같은 날 같은 이름이 이미 있으면 덮어쓰지 않고 멈춘다.

받는 쪽은 압축을 풀고 「1. 설치 순서」 1번부터 따른다. zip 에는 git 기록이 없으므로 이후 갱신은 새 zip 을 받거나 git 으로 다시 받는다.

## 4. 알려진 한계

- 다른 맥 실설치는 아직 해 보지 않았다. 검증은 임시 HOME 샌드박스 시험(`tests/install/run.sh`)까지다.
- 옆 패널 mod 는 `~/.claude/skills/lrm-board` 에 깔린다. Claude Code 는 이 폴더의 플러그인을 모든 세션에 자동으로 읽는다(plugin-authoring 참고 문서 기준, 이 맥 실측은 아직). 새 세션에서 `/lrm-board` 가 없으면 `hubs/docs/panel.md` 의 「안 보일 때」를 따른다. 옛 위치 `~/.config/lrm-hubs/mods/lrm-board` 는 더 쓰지 않으며 설치기가 지우지도 않는다.
- 옆 패널은 `~/orca/LoveRevolutionMaker` 에서 띄운 세션에서만 자동으로 열린다. 메인 체크아웃이 다른 곳이면 `/lrm-board` 로 연다.
- 이미 쓰던 맥에서는 `--dry-run` 도 라이브 파일과 차이가 있으면(`LIVE-NEWER`·`LIVE-ONLY`) 설치 목록 없이 멈춘다. 미리 보려면 `./install.sh --dry-run --allow-live-diff`.
- 이미 쓰던 맥에서 다시 설치하면, 라이브 orca-main 폴더에 옛 양식 이름 `config.example.env` 가 남아 있어 `LIVE-ONLY` 로 한 번 멈춘다. 그 파일은 `main.env.example` 로 이름만 바뀐 것이라 `./install.sh --allow-live-diff` 로 진행하면 된다(원래 폴더는 백업된다).
