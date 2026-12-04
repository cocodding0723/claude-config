# Sentry 자동 수정 런북

> 쉬운 말 요약: Sentry 에 새 오류가 생기면 5분 안에 GitHub 이슈와 Discord 알림 스레드가 생기고, 수정 코디네이터가 자동으로 열려 진행·결과를 같은 스레드에 남긴다. push·PR·병합은 사람이 승인해야만 한다. 켜는 순서는 off → dry → on 이고, Sentry 는 로그인된 sentry CLI 로 읽으므로 토큰 파일을 만들 필요가 없다. 작성일 2026-12-02.

## 0. 알아야 할 것

흐름(5분마다 1회, `--once`):

1. `sentry_poll.py` 가 sentry CLI(`sentry api`)로 Sentry 조직 이슈 API 의 미해결 이슈를 읽는다(처음 본 순, 쓰기 호출 없음).
2. 처음 본 이슈만 GitHub 이슈로 발급한다(label `bug`·`sentry`, 본문 끝에 `sentry-issue:<Sentry 이슈 ID>` 표식).
3. Discord 보고 자리에 알림 글을 쓰고 이슈 링크를 단다. 보고 자리가 채널이면 오류마다 스레드를 열어 그 안에 링크를 달고, 스레드(Discord 채널 종류 11·12)면 그 스레드 안에 오류별 메시지를 쓰고 링크를 그 메시지의 답글로 단다. 큐 줄의 `reply` 에 그 메시지 ID 가 남는다.
4. Sentry 전용 수정 큐(`~/.config/lrm-hubs/sentry/qa/fix-queue.jsonl`)에 한 줄 넣고 `qa_fix.py` 를 전용 폴더·정책 표·QA 봇 설정(`LRM_QA_CONF`)으로 한 번 돌린다. `qa_fix.py` 는 수정 담당 배정·실패를 같은 스레드에 알린다.
5. `qa_fix.py` 가 기능 코디네이터(`feature_open.sh`)를 게임 저장소에 연다. 코디네이터는 정책 표 `goal_tpl` 대로 원인을 고치고 `qa_thread_post.py <스레드> "<본문>"` 로 같은 스레드에 결과를 남긴다.

| 개념 | 뜻 |
|---|---|
| 기준점 | 첫 실행 때 이미 있는 이슈를 "처리한 것"으로만 기록하는 것. 그 뒤로도 기준점 시각 전에 처음 생긴 이슈는 기록만 한다 |
| 중복 차단 | Sentry 이슈 ID 별 진행 단계를 상태 파일에 남긴다. 같은 오류가 다시 나도 발급·알림·큐는 0건이다. 상태 파일이 없어져도 발급 전에 GitHub 본문 표식을 검색해 같은 이슈를 다시 만들지 않는다 |
| 부분 실패 | 발급 뒤 Discord 가 실패하면 그 단계에서 멈추고, 다음 실행이 남은 단계(글 → 스레드 → 링크 → 큐)만 잇는다 |
| 상한 | 하루 3건·동시 수정 허브 2건(정책 표 `daily_max`·`hubs_open_max`). QA 봇 몫과 따로 센다 |
| 슬롯 반납 | 회차마다 수정을 시작(`started`)했는데 반납(`closed`)되지 않은 Sentry 티켓의 GitHub 이슈 상태를 읽는다. 닫혔으면 `qa_fix.py --close <키>` 를 같은 환경(`LRM_HUB_DIR`·`LRM_QA_FIX_POLICY`)으로 실행해 동시 허브 슬롯을 돌려받고 `released` 를 남긴다. 실패는 `failed`, `stage: reap` 으로 남고 다음 회차가 다시 본다 |
| 두 스위치 | 실행기 모드는 정책 표 `mode`, 수정 시작 모드는 `~/.config/lrm-hubs/sentry/qa-fix.mode`. 둘 다 off·dry·on 이고 기본은 off |

실행 조건(이 브랜치만으로는 수정 시작이 동작하지 않는다):

- `feature_open.sh` 가 GitHub 티켓(`#번호`)을 받아야 한다(main 커밋 1338994). 이 브랜치의 `hubs/scripts/feature_open.sh` 는 정책 표 `project` `-`·`ticket_tpl` `#{num}` 조합을 `티켓 형식 오류` 로 거부한다.
- QA 봇 브랜치(`feat/qa-bot-generic`)와 main 은 `hubs/scripts/feature_open.sh` 가 충돌한다(`git merge-tree main feat/qa-bot-generic`, 2026-12-02 확인). 충돌은 1338994 의 `#번호` 티켓 수용을 남기는 쪽으로 푼다(QA 봇 담당과 합의). 정책 표 `project` `-`·`ticket_tpl` `#{num}`·`repo` 는 그대로 둔다.
- `qa_relay.py`(`qa_fix.py` 가 import)·`qa_thread_post.py`(코디네이터가 스레드에 결과를 남김)는 QA 봇 브랜치가 설치한다. 이 브랜치에서는 링크하지 않는다.

범위 밖: push·PR·병합 자동 실행, Sentry 자체 AI 수정·Sentry 내장 Discord 알림, Sentry 스레드에 사람이 쓴 답글을 코디네이터로 전달하기(QA 스레드만 전달됨).

## 1. 설정 값과 위치

값은 저장소에 쓰지 않는다.

| 값 | 위치 | 비고 |
|---|---|---|
| Sentry 읽기 방식 | 정책 표 `sentry_transport` | `cli`(기본): sentry CLI 자체 로그인을 쓴다. 실행기는 토큰 파일을 열지 않는다. `token`: `~/.config/lrm-hubs/sentry-auth.env` 의 `SENTRY_AUTH_TOKEN` 을 쓴다. 이때 토큰은 `event:read` 권한의 사용자 토큰(`sntryu_`)이어야 한다. 조직 토큰(`sntrys_`)은 CI 권한뿐이라 읽기가 403 이다(2026-12-02 실측) |
| sentry CLI 경로 | 정책 표 `sentry_cli`(기본 `~/.local/bin/sentry`) | launchd 는 PATH 가 짧아 절대 경로로 둔다 |
| Discord 봇 토큰 | `~/.config/lrm-hubs/discord-bot.env` 의 `DISCORD_BOT_TOKEN` | QA 봇과 같은 봇·같은 파일. 새 봇을 만들지 않는다. 수정 알림기는 작업 폴더의 같은 이름 파일을 읽으므로 `sentry/` 에 링크한다(2절 4번) |
| 수정 알림 설정 | 정책 표 `qa_conf`(기본 `~/.config/lrm-hubs/qa-bot.alladrift.json`). 환경 `LRM_QA_CONF` 가 있으면 그쪽이 우선(plist 가 넣음) | `qa_fix.py` 의 알림기가 읽는 QA 봇 설정(`chat` discord·GitHub 트래커). 없으면 알림 없이 수정만 시작하고 회차 기록 `fix` 의 `notify` 에 사유가 남는다 |
| 제목 길이 | 정책 표 `title_max` | GitHub 이슈 제목과 Discord 글의 Sentry 제목·환경·버전 글자 상한 |
| 알림 채널 | 정책 표 `channel`, 없으면 같은 파일의 `QA_CHANNEL` | Sentry 전용 채널을 만들면 정책 표 칸만 바꾼다. 채널이면 오류마다 스레드, 스레드면 그 안에 오류별 메시지 |
| 정책 표 | `~/.config/lrm-hubs/sentry/sentry-autofix.tsv` | 예시 `hubs/sentry-autofix.example.tsv`. 다른 위치면 `LRM_SENTRY_POLICY` |
| 실행기 모드 | 정책 표 `mode` | off·dry·on. 값이 이상하면 off |
| 수정 시작 모드 | `~/.config/lrm-hubs/sentry/qa-fix.mode` | `qa_fix.py` 의 모드 파일. 없으면 off |
| 수정할 게임 저장소 | 정책 표 `project`(`-`)·`repo`(`~/project/AllAdrift`) | `qa_fix.py` 가 `repo` 를 `feature_open.sh` 의 `REPO` 로 넘긴다. QA 봇 AllAdrift 정책과 같은 방식 |
| 상태·기록 | `~/.config/lrm-hubs/sentry/poll/state.json`, `poll/log.jsonl` | 상태 파일은 손으로 고치지 않는다 |
| 수정 큐·기록 | `~/.config/lrm-hubs/sentry/qa/fix-queue.jsonl`, `qa/fix-log.jsonl` | QA 봇 큐(`~/.config/lrm-hubs/qa/`)와 다른 파일 |
| 실행 로그 | `~/.config/lrm-hubs/sentry-poll.log` | 회차마다 JSON 한 줄. 토큰은 남지 않는다 |
| GitHub 저장소·label | 정책 표 `github_repo`·`github_label` | label 이 저장소에 없으면 발급이 실패한다 |

## 2. 켜는 순서

처음 한 번만 하는 준비:

1. **sentry CLI 인증 확인.** `~/.local/bin/sentry auth status`. 만료됐으면 `~/.local/bin/sentry auth refresh`, 그래도 안 되면 `~/.local/bin/sentry auth login`.
2. **label.** `gh label create sentry -R vittgenorg/alladrift --description "Sentry 자동 발급"`. `bug` 는 기본 label 이 있으면 그대로 쓴다.
3. **파일 연결.** 저장소 루트에서 `./install.sh`. `sentry_poll.py`·`sentry_api.py`·정책 예시·이 런북이 `~/.config/lrm-hubs` 에 링크되고 plist 가 `~/.config/lrm-hubs/ai.lrm.sentrypoll.plist` 로 복사된다(`LaunchAgents` 밖이라 자동으로 켜지지 않음). 라이브 파일이 저장소와 다르면 `./install.sh --dry-run --allow-live-diff` 로 먼저 목록을 본다.
4. **정책 표·알림 설정.** `mkdir -p ~/.config/lrm-hubs/sentry && cp ~/.config/lrm-hubs/sentry-autofix.example.tsv ~/.config/lrm-hubs/sentry/sentry-autofix.tsv`. 환경을 거르려면 `environments` 줄의 `#` 을 지우고 값을 맞춘다. 수정 알림기가 Discord 토큰을 찾도록 `ln -s ../discord-bot.env ~/.config/lrm-hubs/sentry/discord-bot.env`(토큰 파일은 하나로 둔다). 이미 쓰던 정책 표는 예시와 비교해 새 키(`title_max`·`qa_conf`)를 넣는다.

**off → dry:**

5. 정책 표 `mode` 를 `dry` 로 바꾸고 손으로 한 번 돌린다.
   ```
   ~/.config/lrm-hubs/venv/bin/python3 -I -u ~/.config/lrm-hubs/sentry_poll.py --once
   ```
   첫 출력은 `{"event": "baseline", "count": <지금 미해결 이슈 수>}` 다. 한 번 더 돌리면 `items` 가 비어 있다.
6. **시험 오류 보내기.** 정해진 지문(fingerprint)으로 보내 같은 Sentry 이슈로 묶이게 한다. `--no-environ` 은 내 환경 변수가 이벤트에 실리지 않게 한다.
   ```
   ~/.local/bin/sentry event send vittgen/alladrift -m "sentry-autofix 시험 오류" -l error -f sentry-autofix-test --no-environ
   ```
   `environments` 를 켰으면 `-E <환경>` 을 붙인다. 1~2분 뒤 5번 명령을 다시 돌리면 `would_send` 1건이 나온다. GitHub·Discord 에는 아무것도 생기지 않는다.
7. **상시 실행 등록(사용자 승인 뒤).** `launchctl bootstrap gui/$(id -u) ~/.config/lrm-hubs/ai.lrm.sentrypoll.plist`. 5분마다 `sentry-poll.log` 에 한 줄씩 쌓인다. 주기는 plist `StartInterval` 과 정책 표 `poll_sec` 을 같이 바꾼다.

**dry → on:**

8. `echo dry > ~/.config/lrm-hubs/sentry/qa-fix.mode` 로 수정 시작은 아직 dry 로 두고, 정책 표 `mode` 를 `on` 으로 바꾼다. 시험 오류를 지문만 바꿔 한 건 더 보낸다(`-f sentry-autofix-test-2`). 다음 회차에 GitHub 이슈·Discord 글·스레드가 생기고 `sentry/qa/fix-log.jsonl` 에 `would_send` 가 남는다.
9. 같은 시험 오류(`-f sentry-autofix-test-2`)를 한 번 더 보낸다. 다음 회차 로그에 `issued` 가 없고 GitHub·Discord 에 새 항목이 없어야 한다.
10. `echo on > ~/.config/lrm-hubs/sentry/qa-fix.mode`. 다음 회차에 큐의 시험 이슈로 수정 코디네이터가 열리고 결과가 스레드에 남는다. 시험 오류라 "고칠 코드 없음, 이슈 닫음" 이 정상 결과다.
11. 확인이 끝난 시험 이슈는 Sentry 에서 Resolve 하고 GitHub 이슈가 닫혔는지 본다.

## 3. 확인 절차

| 단계 | 하는 일 | 기대 결과 |
|---|---|---|
| 1 | 첫 dry 실행 | `baseline` 한 줄, GitHub·Discord 변화 없음 |
| 2 | 시험 오류 뒤 dry 실행 | `would_send` 1건, `poll/log.jsonl` 에 같은 줄 |
| 3 | on + 시험 오류 | 이슈(label `bug`·`sentry`, 본문에 `sentry-issue:<ID>`) · 채널 글 · 스레드 · 스레드에 이슈 링크 · 큐 한 줄 |
| 4 | 같은 오류 다시 | 발급·알림·큐 0건 |
| 5 | 수정 시작 on | 코디네이터가 열리고 스레드에 진행·결과 글. push·PR 은 승인 요청으로만 나옴 |

## 4. 끄기

- **즉시 멈춤:** 정책 표 `mode` 를 `off`. 다음 회차부터 Sentry 도 읽지 않는다.
- **수정 시작만 멈춤:** `echo off > ~/.config/lrm-hubs/sentry/qa-fix.mode`. 발급·알림은 계속된다.
- **상시 실행 내리기:** `launchctl bootout gui/$(id -u)/ai.lrm.sentrypoll`.
- **열린 수정 허브 슬롯 돌려받기:** 이슈를 닫으면 다음 회차가 자동으로 돌려받는다. 이슈를 열어 둔 채 허브만 끝냈다면 손으로 실행한다: `LRM_HUB_DIR=~/.config/lrm-hubs/sentry LRM_QA_FIX_POLICY=~/.config/lrm-hubs/sentry/sentry-autofix.tsv ~/.config/lrm-hubs/venv/bin/python3 -I ~/.config/lrm-hubs/qa_fix.py --close AA-<번호>`.

## 5. 문제가 날 때

로그 한 줄의 `items` 와 `stopped` 를 먼저 본다. 실패 사유는 종류·HTTP 코드·CLI 종료 코드만 남는다.

| 증상 | 원인 | 조치 |
|---|---|---|
| `Sentry 읽기 실패`, `sentry 종료 <코드>` | CLI 인증 만료·권한 없음·주소 오류 | `~/.local/bin/sentry auth status` → 만료면 `sentry auth refresh`(안 되면 `sentry auth login`). 같은 경로를 `sentry api 'organizations/vittgen/issues/?query=is:unresolved'` 로 직접 읽어 본다 |
| `Sentry 읽기 실패`, `FileNotFoundError` | `sentry_cli` 경로에 CLI 가 없음 | `which sentry` 로 찾은 절대 경로를 정책 표 `sentry_cli` 에 |
| `Sentry 읽기 실패`, `HTTPError 403` | token 방식인데 조직 토큰이거나 권한 부족 | `sentry_transport` 를 `cli` 로 돌리거나 `event:read` 사용자 토큰으로 바꾼다 |
| `Sentry 읽기 실패`, `HTTPError 401` | token 방식에서 토큰이 틀렸거나 지역 주소가 다름 | 토큰을 다시 넣는다. EU 조직이면 `sentry_api` 를 `https://de.sentry.io` 로 |
| `sentry_poll 실패: SENTRY_AUTH_TOKEN 없음` | token 방식인데 환경 파일에 키가 없음 | `sentry-auth.env` 에 키를 넣거나 `cli` 방식으로 |
| `sentry_poll 실패: 알림 채널 없음` | on 인데 채널 값이 없음 | 정책 표 `channel` 이나 `discord-bot.env` 의 `QA_CHANNEL` |
| `sentry_poll 실패: 정책 표에 없는 키` | 정책 표가 예시보다 오래됨 | 예시와 비교해 빠진 키를 넣는다 |
| `failed`, `stage: issued` | gh 인증·label 없음 | `gh auth status`, 2번 준비의 label. 다음 회차가 다시 발급을 시도한다 |
| `failed`, `stage: posted`·`threaded`·`linked` | Discord 권한(글·스레드 만들기) | 봇 권한을 고치면 다음 회차가 남은 단계만 잇는다. 이슈는 다시 만들지 않는다 |
| `stopped: 하루 상한 도달` | 오늘 3건을 발급함 | 내일 이어서 처리된다. 바꾸려면 `daily_max` |
| `fix` 의 `stopped: 동시 허브 상한 도달` | 수정 허브 2개가 열려 있음 | 끝난 허브의 GitHub 이슈를 닫으면 다음 회차가 돌려받는다. 이슈를 열어 둘 거면 4번 `--close` 를 손으로 실행 |
| 큐에는 있는데 코디네이터가 안 열림 | 수정 시작 모드 off·dry, 또는 `repo` 경로 오류 | `qa-fix.mode`, 정책 표 `repo`, `sentry/qa/fix-log.jsonl` 의 `failed` 사유 |
| `fix-log.jsonl` 의 `failed` 가 인자 오류 | `feature_open.sh` 가 `#번호` 티켓을 받지 못함 | 0절 실행 조건 첫째 줄(main 1338994 포함 여부) |
| `fix` 의 `reason: 종료 1` | `qa_fix.py` 가 import 하는 `qa_relay.py` 가 없음 | 0절 실행 조건 둘째 줄. QA 봇 브랜치를 설치한다 |
| `fix` 의 `notify: 알림 없이 진행 — 설정 읽기 실패 …` | `qa_conf`·`LRM_QA_CONF` 경로에 파일이 없거나 `sentry/discord-bot.env` 링크가 없음 | 경로를 맞추고 2절 4번 링크를 만든다. 수정 시작은 알림 없이 계속된다 |
| `fix` 의 `notify: 알림 없이 진행 — DISCORD_BOT_TOKEN 없음` | `sentry/discord-bot.env` 가 다른 파일을 가리킴 | 링크 대상이 `~/.config/lrm-hubs/discord-bot.env` 인지 본다 |
| 스레드 알림 앞에 `<@>` | 제보자 없는 큐 줄(Sentry)에 멘션 자리를 넣던 옛 `qa_notify.py` | QA 봇 브랜치 최신은 제보자가 비면 멘션을 뺀다(2026-12-02). 라이브 링크가 옛 판을 가리키는지 본다 |
| `상태 파일 해석 실패` | `poll/state.json` 손상 | 파일을 옆으로 옮기면 다음 실행이 기준점부터 다시 잡는다. 진행 중이던 이슈의 남은 단계는 사람이 마무리한다(이미 발급된 이슈는 표식 검색으로 다시 만들지 않음) |

## 6. 시험

`bash tests/sentry_poll/run.sh` — 가짜 Sentry(HTTP·CLI 실행 파일)·Discord·gh·`qa_fix.py` 로 도는 단위 시험(기준점·같은 이슈 0건·표식 검색·수준·환경 거름·하루 상한·부분 실패 재개·dry·토큰 비노출·push·PR 호출 없음·Discord 마크다운·URL 무력화·`title_max`·`LRM_QA_CONF` 전달과 알림 실패 사유 기록, 실제 `qa_fix.py` dry 회차 포함). 실제 연동은 위 2~3절 순서로 확인한다. 2026-12-02 실측: 예시 정책 표를 `mode=dry` 로 둔 cli 방식 첫 실행이 기준점 3건(시험 오류 ALLADRIFT-1~3)을 기록하고, 두 번째 실행은 0건이었다.

## 참고

- 이슈: vittgenorg/alladrift#188
- 계획서: `~/orca/workspaces/AllAdrift/coord-feat-sentry-autofix-hub/docs/out/2026-12-02-sentry-autofix-plan/sentry-autofix-plan.html`
- Sentry API: 조직 이슈 목록 https://docs.sentry.io/api/events/list-an-organizations-issues/ , 이슈 이벤트 https://docs.sentry.io/api/events/retrieve-an-issue-event/
- 관련 런북: `hubs/docs/qa-bot-runbook.md`(QA 봇·`qa_fix.py`·`qa_notify.py`)
