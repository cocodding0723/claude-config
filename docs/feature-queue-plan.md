# 계획서: 기능 코디네이터 자동 착수 대기열

## 목표·범위

- **목표**: 선행 PR 이 dev 에 병합되면 대기 중인 기능 코디네이터를 `feature_open.sh` 로 자동으로 연다. 첫 등록은 LRM-1042·1043·1044·1045 네 건.
- **범위 밖**: 게임 저장소 코드 수정, 야간 디스패처(`night_dispatch.py`) 변경.

## 공통 결정 (모든 카드가 따름)

- **이름**: 대기표 `hubs/feature_queue.tsv`, 스크립트 `hubs/scripts/feature_queue.py`, launchd `hubs/launchd/ai.lrm.featurequeue.plist`(Label `ai.lrm.featurequeue`), 상태 `~/.config/lrm-hubs/feature-queue.state.json`, 로그 `feature-queue.log`, 시험 `tests/feature_queue/`. 줄 id 는 `iface-external`·`iface-module`·`event-dialog-split`·`static-state-di` (slug 와 같음).
- **재사용 부품**: `hubs/scripts/feature_open.sh`(실행 대상, 재실행 안전), `ledger_merged.py` 의 `gh_json`(LRM_GH 대역)·`ci_watch.py`·`ai.lrm.ghwatch.plist` 의 상태 파일·잠금·launchd 형식, `board_notify.py post` 또는 `hub_report.py`(Slack 알림), `hubs/feature_projects.tsv`(프로젝트 키).
- **색**: n/a: 화면 없음(CLI·launchd).
- **글꼴**: n/a: 화면 없음(CLI·launchd).
- **데이터 키**: 대기표 탭 구분 열 `id · after · open_args · note`. `after` 는 쉼표로 여러 조건: `ticket:LRM-1040`(제목·브랜치에 티켓이 있는 병합 PR), `pr:1291`(PR 번호), 둘 다 base 가 dev 인 병합만 인정. `open_args` 는 `feature_open.sh` 인자 그대로(`--ticket --name --slug --type --goal --verify --out`). 완료 표시는 상태 파일의 id 목록(추적 파일을 고치지 않음). 정책값(기준 브랜치 dev·간격 600초)은 파일 한 곳에 모음.

## 병렬 점검

- **먼저 막는 것**: 대기표 형식(열·조건 문법) 확정 → 판정 스크립트. 형식 카드가 먼저.
- **독립**: n/a: 세 카드가 `feature_queue` 형식·이름을 공유해 순차로 한 작업자가 이어 받음.
- **공유 상태**: `hubs/feature_queue.tsv` 열 정의, 상태 파일 스키마, 환경 변수 이름(`LRM_GH`·`LRM_FEATURE_OPEN`·`LRM_FEATURE_QUEUE_STATE`).
- **최소 분해**: 카드 1(대기표 형식·4건 등록) 하나로 파서가 읽을 입력이 확정된다.

## 카드

| 카드 | 고칠 파일(file:) | 순서 | 완료 기준 |
|---|---|---|---|
| 대기표 형식과 첫 4건 등록 | hubs/feature_queue.tsv | 독립 | 열 설명 주석 + 4줄. 목표·확인 방법은 Jira LRM-1042~1045 완료 기준 원문 옮김. 줄마다 `after` 조건 정확(1042·1043←1040 / 1044←1040+#1291 / 1045←1036) |
| 판정·실행·상태·알림 스크립트와 시험 | hubs/scripts/feature_queue.py, tests/feature_queue | 순차(대기표 형식과 첫 4건 등록) | `LRM_GH` 가짜 병합 상태 시험: 조건 미충족은 대기·feature_open 무호출, 충족 시 1회만 호출·Slack 알림 1회·완료 표시, 두 번째 회차 무호출, feature_open 실패 시 완료 표시 안 함·다음 회차 재시도, gh 실패는 건너뜀(0건으로 오인 안 함), 중복 실행 잠금 |
| launchd 등록 파일 | hubs/launchd/ai.lrm.featurequeue.plist | 순차(판정·실행·상태·알림 스크립트와 시험) | 600초 주기, 짧은 PATH 환경(`env -i`)에서 1회차 성공 확인(`--once`), 로그에 회차 기록. 실제 launchctl 등록은 사용자 직접 |

순차 카드는 앞 카드를 맡은 작업자가 이어 받는다.

## 검수·보고

- **검수자**: 기능 Fable(구현 모델과 다르게). 화면 변화 없어 비주얼 검수 n/a.
- **중간 보고**: 카드 완료마다 epic 코멘트, 첫 병합·시험 통과 뒤 draft PR, 단계마다 Slack.

## 승인 범위

- **티켓**: n/a: claude-config 는 Jira 를 쓰지 않음
- **PR**: claude-config:feat/feature-queue → main draft PR 1건(첫 병합·시험 통과 뒤)
- **Jira 상태 전환**: n/a: 티켓 없는 기능. 대기열이 여는 LRM-1042~1045 는 해당 기능 허브가 다룸
