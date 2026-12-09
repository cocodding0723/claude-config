# 헛도는 자동화 멈춤 가드 (auto_guard.py)

- 무엇: 예약 자동화가 같은 이유로 3회 연속 아무 일도 못 하면 precheck 에서 모델 세션 없이 건너뛰고 오너에게 한 번만 알린다. 고쳐지면 자동으로 다시 돈다.
- 왜: 스모크 트리아지가 12-06 09시~12-08 06시 매시 "아무것도 검사 못 함"만 보고했다(Firebase 로그인 만료·qa-smoke 사본 없음). 멈출 장치가 없었다.
- 할 일: 알림 항목(통합 봇, 작업 `G<자동화 id 앞 8자>`)이 오면 적힌 조치만 하면 된다.

## 동작

```plantuml
@startuml
start
:precheck: 기존 점검(창·부하);
if (기존 점검 통과?) then (아니오)
  stop
endif
:auto_guard gate: --check 이유=명령;
if (점검 실패?) then (예)
  :이유·횟수 기록, 3회째 알림 1회;
  :종료 1 (모델 없이 건너뜀);
  stop
endif
:기록 비움(알렸으면 재개 알림 1회);
:모델 실행;
:auto_guard report --worked | --noop --reason;
stop
@enduml
```

- 상태 파일: `~/.config/lrm-hubs/auto-guard/<자동화 id>.json`. `auto_guard.py status|reset --id <id>`.
- 알림 길: `hub_report.py` outbox → "허브 보고 옮기기" 자동화가 통합 봇 항목으로 옮긴다. 같은 자동화 알림은 한 항목 댓글로 쌓인다. Slack·봇 기억에는 쓰지 않는다.
- precheck 는 봇 채팅 밖에서 돌아 `orca bot item` 쓰기가 막힌다("Name the bot with --bot, or run this from the bot's chat"). 그래서 항목을 직접 만들지 않고 outbox 를 거친다.
- report 로 켠 건너뛰기: 이유 키가 gate 의 `--check` 이유와 같으면 그 점검으로 해소를 판단하고, 아니면 `--retry-hours`(기본 6)마다 한 번 실행을 열어 본다.

## 적용 (12-09)

| 자동화 | 바꾼 것 |
|---|---|
| LRM 스모크 트리아지 `68bf1b80` | precheck = 기존 `precheck.sh` 뒤 gate. 기능별 점검 `--soft firebase`·`--soft qa-smoke`: 한쪽만 죽으면 실행하며 죽은 쪽을 자기 키로 세어 3회째 알림, 둘 다 죽으면 `nothing-to-check` 로 건너뜀. report 허용 키 `--keys nothing-to-check,orca-not-ready,other`. 제한 60→90초. 프롬프트 끝에 6절(report 호출·허용 키·봇 기억 금지) |
| 허브 보고 옮기기 `09770d02` | 프롬프트에 봇 기억 금지 한 줄. precheck 는 그대로(위 제약으로 drain 을 precheck 로 옮길 수 없음) |

- gate 는 가드 파일이 라이브 경로(`~/orca/claude-config/hubs/scripts/auto_guard.py`)에 없으면 통과(`exit 0`)한다. 병합 전에는 기존 동작 그대로다.
- Firebase·사본 중 하나만 살아 있어도 "Crashlytics 전용 모드" 등으로 검사할 것이 있어 건너뛰지 않는다.

## 알림 경로가 막히면

- outbox 쓰기 실패(`hub_report.py` 종료 0 아님): 알린 것으로 치지 않아 다음 회차에 다시 쓴다.
- outbox 에는 썼는데 "허브 보고 옮기기"가 막힘: 줄은 outbox 에 남아 늦게 도착한다(12-0x 늦게 도착한 8건과 같은 모양). 가드는 이 지연을 감지하지 않는다.
- 옮기기가 같은 줄에서 2회 실패: `orca_item.py` 가 그 줄을 접고 `[확인] 보고 옮기기 2회 실패` 항목 1건을 만든다. 그 항목 생성마저 실패하면 알림은 사라진다.
- 기능별 재개 알림은 기록 실패 시 다시 보내지 않는다(다음 실패 3회째 알림은 정상).

## 시험

`bash tests/auto_guard/run.sh` — 같은 이유 3회 알림 1회, 4·5회째 알림 없음, 통과 시 초기화·재개 알림 1회, 이유가 바뀌면 다시 셈, report 경로, 점검 없는 이유의 재확인 간격, 기능별 반쪽 고장 알림·재개, 허용 목록 밖 키 거부(종료 3), outbox 기록 실패 뒤 재시도.
