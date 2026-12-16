# launchd → Orca 이전 목록표

자체 Slack 봇과 launchd 예약 작업 17개를 Orca 봇·자동화로 옮기기 위한 목록과 묶음 제안이다. 작성일 2026-12-02.

## 쉬운 말 3줄 요약

- 무엇: 맥의 예약 작업 17개를 하나씩 Orca 자동화로 옮기거나 폐기한다. Slack 으로 보내는 기능은 전부 끈다.
- 왜: 보고·알림·결정을 Orca 봇 항목과 채팅 한 곳에서 받기 위해서다(12-02 사용자 결정).
- 할 일: 아래 묶음마다 작업자를 따로 연다. 공통 기반(묶음 0)은 이 브랜치에서 끝냈다.

## 1. 공통 기반 (묶음 0, 이 PR)

| 무엇 | 파일 | 상태 |
|---|---|---|
| 단계별 모델 표 + 한도 대체 순서 | `hubs/models.tsv`, `hubs/scripts/model_for.sh` | 완료 |
| 박힌 모델 값 → 표 | `feature_open.sh`, `restart_hub.sh`, `roles/role-{automa,prfix,datasrc,config}.txt` | 완료 |
| Slack 발송 차단 스위치(기본 꺼짐, `LRM_SLACK=on` 또는 `slack-on` 파일로 다시 켬) | `scripts/lib/slack_off.sh`, `slack_notify.sh`, `slack_pending.sh`, `progress_digest.py`, `slack_list_create.py` | 완료 |
| Orca 항목 보고 헬퍼(hub_report → orca bot item) | `orca_item.py`(add·comment·needs-you·pending·drain). 항목은 봇 채팅 실행 안에서만 써지므로 hub_report 는 outbox 기록만, 통합 봇 자동화 「허브 보고 옮기기」(2분, precheck, haiku)가 옮김. 표 `bot_automations-0b.tsv` | 완료 |

Slack API 를 직접 부르는 파일은 위 5개(+수신 `slack_poll.sh`)뿐이라 스위치 하나로 모든 발송이 멈춘다. `hub_report.py` 는 outbox 에 쌓기만 하고, 전송기 `report_sender.py` 는 `slack_poll.sh` 안에서만 돌므로 slackpoll 을 내리면 전송도 멈춘다.

모델 표 판단: 기능 코디네이터(`coord`)는 11-24 승인대로 Sonnet 을 유지했다. 사용자 표의 "계획·검수 = Opus" 로 바꿀지는 남은 판단이다.

## 2. 작업 목록

Orca 자동화 실행 방식은 두 가지다.

- 셸 사전 검사(precheck): 스크립트를 precheck 로 돌리고 끝에 `exit 1` 로 에이전트 실행을 건너뛴다. 에이전트 비용이 없다. 시간 제한 600초, 1분 단위 cron.
- 에이전트 실행: haiku(ops) 가 스크립트를 돌리고 결과를 봇 채팅 최종 메시지로 남긴다. 보고가 필요한 작업에 쓴다.

| # | 작업 | 하는 일 | 주기 | 옮길 곳 / 폐기 | 의존 | 위험 | 상태 |
|---|---|---|---|---|---|---|---|
| 1 | slacksocket | Slack 소켓 수신 → slack_poll 실행 | 상시 | 폐기(Slack 대화는 Orca 통합 봇이 받음) | cinotify 의 bot_alive 가 이 로그를 봄 | 내리면 bot_alive 가 끊김 경고 → cinotify 에서 bot_alive 제거 필요 | 완료(묶음 A) |
| 2 | slackpoll | Slack 응답 수집 + report_sender 전송 | 2분 | 폐기 | report_sender·main_inbox | Slack 결정 답 수집이 멈춤(의도) | 완료(묶음 A) |
| 3 | cinotify | PR CI 결론 Slack DM + AI 리뷰 지적 전달 | 5분 | 이벤트: PR 봇 `github.ci_finished`/`ci_failed` | Orca GitHub 앱 연결(12-03 대기) | 연결 전엔 이벤트가 안 옴 → 확인 전 유지 | 남음 |
| 4 | ghwatch | GitHub PR·CI 폴링 상주 | 상시(적응 주기) | 이벤트 자동화로 대체, 남는 요약 파일은 precheck `gh_watch.py once` 2분 | panel·doc_browser 가 요약 파일을 읽음 | 요약 파일 소비자 확인 필요 | 남음 |
| 5 | featurequeue | 선행 PR 병합 시 다음 기능 열기 | 10분 | 이벤트: 통합 봇 `github.pr_merged` | feature_open.sh(묶음 0 수정) | GitHub 앱 연결 전 유지 | 남음 |
| 6 | docbrowser | 로컬 문서 서버 127.0.0.1 | 상시 | 유지(launchd KeepAlive 가 맞음, 자동화로 못 옮김) | — | — | 유지 |
| 7 | panelcollect | 옆 패널 칸 수집 | 60초 | precheck 1분 cron | ghwatch 요약 | 1분 주기 실행 기록이 많이 쌓임 | 남음 |
| 8 | reportderived | 보고 첨부 PDF·미리보기 Slack 업로드 | 30초 | 폐기(Slack 업로드 전용) | report_sender | — | 완료(묶음 A) |
| 9 | boardsweep | 작업판 주기 정리 | 30분 | precheck `*/30` | 작업판 bd | 낮음 | 남음 |
| 10 | boardgc | 작업판 DB gc(백업 뒤) | 매일 04:30 | precheck(백그라운드 실행, 600초 제한) | 작업판 bd 잠금 | 길게 돌면 제한 초과 → nohup | 남음 |
| 11 | sessiongc | 끝난 워커 창 정리 | 30분 | precheck `*/30` | Orca orchestration | 낮음 | 남음 |
| 12 | wsgc | 끝난 워크스페이스 정리 | 30분 | precheck `*/30` + 통합 봇 pr_merged 행(이미 있음) | 통합 봇 「PR 봇 병합 정리」 | 낮음 | 남음 |
| 13 | workremind | 남은 작업 Slack 리마인드 | 30분 | 에이전트 실행(haiku) 평일 2회로 줄여 봇 채팅 보고 | 작업판 | 주기 축소 판단 | 묶음 D — [orca-migration-d.md](orca-migration-d.md) |
| 14 | nightinbox | 밤사이 확인 요청 묶어 보고 | 매일 07:10 | 에이전트 실행(haiku) → 봇 항목 needs-you | 묶음 0b 헬퍼 | 낮음 | 묶음 D — [orca-migration-d.md](orca-migration-d.md) |
| 15 | hookstats | 훅 거부 주간 집계 | 월 09:30 | 에이전트 실행(haiku) 주간 | — | 낮음 | 묶음 D — [orca-migration-d.md](orca-migration-d.md) |
| 16 | reviewbatch | 모아 받기 검수 18:00 | 매일 18:00 | 에이전트 실행(haiku) | 작업판 board-done, hub_report | 낮음 | 묶음 D — [orca-migration-d.md](orca-migration-d.md) |
| 17 | scrum | 평일 10:00 회의록 본인 칸 초안·컨플 기록 | 평일 10:00 | 에이전트 실행(scrum_run.sh, 초안 모델 = doc 단계) | scrum_post.py 날짜 잠금 | 10시 실행 끊김 금지 → Orca·launchd 같이 돌린 뒤(날짜 잠금이 중복 막음) 12-03 10시 확인 후 내림 | 남음 |

## 3. 묶음 제안 (묶음끼리 파일 겹침 없음)

| 묶음 | 항목 | 건드리는 파일 |
|---|---|---|
| 0 공통 기반 | 모델 표·Slack 차단 | 1절 파일(완료) |
| 0b 항목 보고 헬퍼 | hub_report → orca bot item | `hub_report.py`, 새 `orca_item.py` |
| A Slack 수신 폐기 | 1·2·8 + cinotify 의 bot_alive 제거 | `launchd/ai.lrm.{slacksocket,slackpoll,reportderived,cinotify}.plist`, `bot_alive.py` |
| B GitHub 이벤트화 | 3·4·5 | `bot_automations.d/b-github.tsv`, 7절(준비만, GitHub 연결 대기) |
| C 정리 작업 precheck | 7·9·10·11·12 | `board_sweep.sh`, `board_gc.sh`, `session_gc.py`, `ws_gc.sh`, `panel_collect.sh` 와 각 plist |
| D 보고 작업 에이전트화 | 13·14·15·16 | `work_remind.sh`, `night_inbox_report.py`, `hook_stats.py`, `review_batch_run.sh` |
| E 스크럼 (마지막) | 17 | `scrum_run.sh`, `scrum_post.py`(Slack DM 제거, 모델 = `model_for.sh doc --all`) |

`bot_automations.tsv` 는 B·C·D·E 가 함께 쓰므로 각 묶음이 자기 행만 추가하고, 병합 충돌은 행 단위라 쉽게 푼다. 또는 묶음별 표 파일로 나눈다.

## 4. 역할별 봇 제안

- 통합 봇: 정리·보고 작업(C·D·E)
- PR 봇: GitHub 이벤트(B)
- 새 봇 후보 "운영 정리"(C 만 따로, haiku): 통합 봇 채팅에 1분 주기 실행 기록이 섞이는 걸 막는다. 사용자가 카드로 만들 때만.
- 개발봇: 기능 코디네이터(`feat-*` 허브) 보고·결정 항목(12-02 사용자 결정). 자동화 「기능 보고 옮기기」(2분, precheck, ops)가 `orca_item.py drain --stream feature` 로 옮긴다. 표 `bot_automations.d/f-devbot.tsv`, 켜기 values.env `FEATURE_BOT=개발봇`, 역할 `hubs/bots/dev/SOUL.md`. 값이 없으면 지금처럼 통합 봇이 모두 받는다. 통합 봇 흐름이 한 번도 돌지 않은 컴퓨터(옛 전송기로 보내던 곳)는 켜기 전에 기능 흐름 위치를 outbox 끝으로 맞춘다. 안 맞추면 outbox 의 옛 기능 보고를 처음부터 다시 옮긴다(12-02 개인 맥: 399건). `python3 -c 'import sys; sys.path.insert(0, "hubs/scripts"); import hub_report as h, orca_item as o; o._set_pos(len(h.read_outbox(h.outbox_path())), "feature")'`(저장소 폴더에서).

## 5. 되돌리기

- launchd: `~/Library/LaunchAgents/disabled-20261202/` 의 plist 를 원래 자리로 옮기고 `launchctl bootstrap gui/$(id -u) <plist>`.
- Slack 발송: `touch ~/.config/lrm-hubs/slack-on` 또는 `LRM_SLACK=on`.
- 모델: `hubs/models.tsv` 한 줄 수정.

## 6. 확인된 사실

- Orca precheck 는 실행된다(`skipped_precheck` 기록 확인). 시간 제한 최대 600초.
- precheck 는 사용자 계정·zsh·전체 PATH 로, 봇 폴더(`~/.orca/bots/<봇>`)에서 돈다. 뒤로 돌린 작업(`&`)은 precheck 가 끝난 뒤에도 살아남는다(시험 자동화로 확인 뒤 삭제). 600초를 넘는 작업은 `nohup … &` 로 돌린다.

## 7. 묶음 B 결과 (GitHub 이벤트화, 2026-12-08)

GitHub 앱 조직 승인(12-08) 뒤 launchd 3개(cinotify·ghwatch·featurequeue)가 하던 일을 이벤트 자동화로 옮겼다. 이미 같은 일을 하는 자동화는 새로 만들지 않았다.

| launchd | 하던 일 | 대신하는 Orca 자동화(봇 · 이벤트) |
|---|---|---|
| ai.lrm.cinotify | CI 실패를 담당 허브에 전달 | 기존 `CI 실패 즉시 처리`(PR리뷰짱짱짱 · `github.ci_failed`) |
| | AI 리뷰 지적을 담당 허브에 전달 | 기존 `CI 실패 즉시 처리` 프롬프트에 AI 리뷰 지적 전달을 더함(`github.ci_failed`, 체크 `AI Review Gate (3/3)` 실패 때). 통과한 PR 의 권장 개선은 못 받음(아래) |
| | 적대적 리뷰(adv_review.py) 시작, CI 통과·ready 알림 | 옮기지 않음(아래) |
| ai.lrm.ghwatch | 병합 때 작업 공간·카드 정리(`pr_merged_cleanup.sh`)와 작업판 카드 기록 | 새 `개발봇 병합 즉시 정리·카드 기록`(개발짱짱짱 · `github.pr_merged`) |
| | 병합 뒤 열린 PR 충돌·경고 점검 | 기존 `머지 뒤 열린 PR 충돌·경고 점검`(PR리뷰짱짱짱 · `github.pr_merged`) |
| | CI 실패·PR 열림 카드 기록, 데스크톱 알림, `gh-state.json` | 옮기지 않음(아래) |
| ai.lrm.featurequeue | 선행 PR 병합된 대기표 줄을 `feature_open.sh` 로 엶 | 새 `개발봇 병합 뒤 기능 대기열 열기`(개발짱짱짱 · `github.pr_merged`) |

정의: `hubs/bot_automations.d/b-github-dev.tsv`(개발봇, 등록은 머리말의 `bot_automations.sh --apply` 명령). `b-github.tsv` 는 옮길 행이 없어 사유만 둔다.

실행 기록(실제 이벤트): `개발봇 병합 뒤 기능 대기열 열기`·`개발봇 병합 즉시 정리·카드 기록` 둘 다 PR #1670·#1672 병합 이벤트로 실행돼 completed. 정리 처리 기록(`pr_merged_cleanup.tsv`)에 #1672 가 올랐다.

내림: ai.lrm.ghwatch·ai.lrm.featurequeue 는 `launchctl bootout` 뒤 plist 이름을 `<이름>.plist.disabled-20261208` 로 바꿈(삭제 안 함). ai.lrm.cinotify 는 남김.

옮기지 않은 것과 이유:

- `github.ci_finished`·`ci_passed` 는 PR 하나(`subject=`)에만 걸려 저장소 전체 감시에 쓸 수 없다. 처음 준비한 `PR 봇 CI 결론 처리` 행은 등록할 수 없어 뺐다. CI 실패는 `ci_failed` 가 저장소 전체에 걸려 대신한다. 통과 알림은 Slack 수신 폐기로 받을 곳이 없다.
- AI 리뷰 지적 전달: github-actions 봇 코멘트는 `github.comment` 이벤트를 일으키지 않는다(19:33 AI 리뷰 코멘트 4건에 실행 0건, 기존 `PR 리뷰·댓글 전달 (github.comment)` 도 12-03 이후 0건). 대신 게이트(`AI Review Gate (3/3)`)가 FAIL·ERROR·한도 중단이면 실패로 끝나므로 `github.ci_failed` 로 깨어나 PR 의 `lrm-ai-review:<역할>` 코멘트를 gh 로 읽어 담당에게 넘긴다. 웹훅·워크플로 수정안(LoveRevolutionMaker#1673)은 오너 결정으로 닫았다.
  한계: 게이트가 통과하는 PR 의 권장 개선(위험도 63 미만)은 코멘트만 남고 실패 이벤트가 없다. `ci_passed`·`ci_finished` 는 PR 하나(`subject=`)에만 걸려 저장소 전체에 못 쓴다. draft PR 은 게이트가 설계상 실패하므로 건너뛴다.
- 적대적 리뷰(`ci_watch.py` 의 `start_adv`): 12-16 부터 Ready 직전 1회다(ready 관문 거부 글의 명령을 작업자가 실행, draft 커밋마다 돌리려면 `ADV_DRAFT=on`). 이전에는 draft PR 의 CI 첫 통과가 시작 조건이라 PR 단위 구독이 필요했다. 12-07 09:03 이후 시작 기록이 없는 상태였다. 필요하면 `adv_review.py --pr N --head <sha>` 를 직접 실행한다.
- 작업판 카드의 CI 실패·PR 열림 기록, 데스크톱 알림: 담당 코디네이터가 CI 실패 전달을 받으므로 뺐다. `pr_opened` 는 내가 연 PR 에 `from=me` 가 필요해 다른 설계가 필요하다.
- `gh-state.json`: `panel_collect.py` 가 있는지·시각만 읽고, 없으면 "기존 gh 원료 사용"으로 넘어간다.

한계: 병합 이벤트가 한 번 오는 순간에만 대기표를 확인한다. 병합 직후 `gh` 조회가 실패하면 다음 병합까지 기다리므로, 놓친 줄은 `feature_queue.py --once` 를 직접 실행해 연다.

되돌리기: `orca automations remove <id>` 뒤, `~/Library/LaunchAgents/<이름>.disabled-20261208` 을 원래 이름으로 되돌리고 `launchctl bootstrap gui/$(id -u) <plist>`.

## 8. 묶음 C 결과 (2026-12-02)

- 표: `hubs/bot_automations.d/c-cleanup.tsv`. 등록: `hubs/scripts/bot_automations.sh --apply --table hubs/bot_automations.d/c-cleanup.tsv`. 6칸 = precheck. 등록된 자동화의 제한 초는 패널 50·DB gc 30·나머지 300(표 재등록 시 600).
- 자동화(통합 봇, 실행 위치 = 봇 폴더): 정리 패널 수집(매분)·정리 작업판 정리·정리 워커 창·정리 작업 공간(`*/30`)·정리 작업판 DB gc(매일 04:30, nohup 백그라운드).
- 건너뛴 실행(`skipped_precheck`)은 실행 기록에만 남고 봇 채팅에는 안 쌓인다 → "운영 정리" 봇 불필요.
- panelcollect 의 WatchPaths(작업판 변경 즉시 수집)는 사라지고 1분 주기만 남는다.
- 되돌리기: `orca automations delete --id <id>` 뒤 5절 launchd 복원.
