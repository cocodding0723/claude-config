# 묶음 D: 보고 작업 4개를 Orca 자동화로

## 쉬운 말 3줄 요약

- 무엇: 남은 작업 리마인드·밤사이 확인 요청·훅 거부 주간 집계·모아 받기 검수를 맥 예약 작업(launchd)에서 Orca 통합 봇 자동화로 옮긴다.
- 왜: Slack 발송을 없애고 보고·결정을 Orca 봇 채팅과 항목에서 받기 위해서다(12-02 사용자 결정).
- 할 일: 없음. 결과는 통합 봇 채팅, 밤사이 확인 요청은 답을 기다리는 봇 항목으로 온다.

## 옮긴 것

| 작업 | 예전(launchd) | 지금(통합 봇 자동화) | 모델 | 결과 |
|---|---|---|---|---|
| 남은 작업 리마인드 | `ai.lrm.workremind` 30분, Slack DM | 「운영 남은 작업 리마인드」 `*/30 * * * *` | ops | 봇 채팅 |
| 밤사이 확인 요청 | `ai.lrm.nightinbox` 07:10, hub_report | 「운영 밤사이 확인 요청」 매일 07:10 | ops | 봇 항목(답 기다림) |
| 훅 거부 주간 집계 | `ai.lrm.hookstats` 월 09:30, hub_report | 「운영 훅 거부 주간 집계」 월 09:30 | ops | 봇 채팅 |
| 모아 받기 검수 | `ai.lrm.reviewbatch` 18:00, 경고 hub_report | 「운영 모아 받기 검수」 매일 18:00 | ops | 봇 채팅 |

정의는 `hubs/bot_automations.d/d-reports.tsv` 한 곳이다. 모델은 5칸 단계(`ops`)를 `model_for.sh` 로 풀어 넣는다. Orca 는 채팅 이어 실행에 모델 지정을 받지 않아, 모델이 있는 행은 새 실행(`--runs-in new`)으로 돌고 결과만 봇 채팅에 남는다.

## 설계

- 리마인드·확인 요청은 사전 검사(precheck)가 스크립트를 `--out <파일>` 로 돌려 `~/.config/lrm-hubs/orca-out/` 에 글을 쓰고, 보낼 것이 없으면 실행을 건너뛴다. 30분 주기라도 보낼 것이 있을 때만 에이전트가 돈다.
- 리마인드의 보낼 조건(내 차례가 있으면 매번, 없으면 내용이 바뀔 때만)은 그대로다. Slack 앞 글 줄이기는 없어졌다.
- 모아 받기 검수의 경고는 표준 출력 `경고:` 줄로 바뀌었다. 예전처럼 outbox 로 보내려면 `LRM_REVIEW_WARN=hub_report`.
- 훅 집계는 스크립트를 바꾸지 않았다(`--report` 없이 돌림).
- `bot_automations.sh` 는 선택 5칸(단계 → `--model`)·6칸(precheck, 제한 600초)을 읽는다. 4칸 표는 그대로 동작한다.

## 되돌리기

1. 자동화 끄기: `orca automations list` 로 id 확인 뒤 `orca automations edit --id <id> --disabled`(또는 delete).
2. launchd 되살리기: `mv ~/Library/LaunchAgents/disabled-20261202/ai.lrm.{workremind,nightinbox,hookstats,reviewbatch}.plist ~/Library/LaunchAgents/` 뒤 각각 `launchctl bootstrap gui/$(id -u) <plist>`.
3. Slack 발송은 묶음 0 스위치(`slack-on`)를 켜야 다시 간다.
