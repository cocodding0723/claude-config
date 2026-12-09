# 실기기 테스트 (device_test.py)

작업자·코디네이터가 Unity 에디터 대신 안드로이드 실기기에서 기능을 확인·녹화할 때 쓰는 명령이다. 한 기기는 한 번에 한 작업만 쓴다.

- 무엇: `hubs/scripts/device_test.py`(설치본 `~/.config/lrm-hubs/device_test.py`). 기기 잠금·설치·실행·녹화·로그·스크린샷, 출력은 JSON 한 줄.
- 왜: 같은 폰을 QA 크롤·작업자·코디네이터가 함께 쓰면 녹화와 입력이 섞인다. 무선 디버깅 기기는 연결이 자주 끊긴다.
- 할 일: 실기기 확인은 이 명령으로 기기를 잡고 시작한다. 로그인은 익명으로만 한다(실계정 금지).

## 기본 흐름

```sh
T=~/.config/lrm-hubs/device_test.py
$T devices                                              # 시리얼별 목록·잠금·허용 여부
$T lock acquire --serial any --owner lrm:LRM-1 --wait 600
$T install --serial R5CR30EPYZF --owner lrm:LRM-1 --apk app.apk
$T record start --serial R5CR30EPYZF --owner lrm:LRM-1 --seconds 180
$T launch --serial R5CR30EPYZF --owner lrm:LRM-1 --clear-log --restart
$T screenshot --serial R5CR30EPYZF --owner lrm:LRM-1 --out out/1.png
$T record stop --serial R5CR30EPYZF --owner lrm:LRM-1 --out out/run.mp4
$T logs --serial R5CR30EPYZF --owner lrm:LRM-1 --filter unity --out out/unity.log
$T lock release --serial R5CR30EPYZF --owner lrm:LRM-1
```

명령 하나를 감싸 돌리고 끝나면 반납하려면 `$T lock --serial any --owner crawl -- bash device-crawl.sh 60` 을 쓴다. 잡은 시리얼은 `LRM_DEVICE_SERIAL` 로 넘어간다.

종료 코드: 0 성공, 2 사용법, 3 빈 기기 없음·연결 끊김, 4 다른 작업이 잡은 기기, 5 adb 실패.

## 기기 묶기와 잠금

- 무선 디버깅 기기는 IP:포트와 mDNS 이름 두 줄로 잡힌다. 시리얼(`ro.serialno`, mDNS 이름 속 시리얼)로 묶어 한 대로 본다. 고르는 순서는 USB, mDNS, IP 다.
- 잠금은 `/tmp/lrm-device-locks/<시리얼>/` 폴더 하나다(`mkdir` 원자성, `unity_slot.sh` 와 같은 방식). 임대는 30분이고 명령마다 갱신한다. `lock -- 명령` 으로 잡은 잠금은 그 프로세스가 죽으면 풀린다.
- 잠금을 잡으면 화면 켜짐을 유지하고(`svc power stayon true`), 반납 때 이전 값으로 되돌린다.
- 기기 표 `~/.config/lrm-hubs/devices.tsv`(예시 `hubs/devices.example.tsv`)가 있으면 표에 있는 기기만 잡는다. 같은 망의 남의 폰을 건드리지 않기 위해서다.

## 끊김 대비

- adb 서버는 5038 을 쓴다(device-crawl.sh 와 같음). 기본 서버 5037 은 Unity 빌드 중 번들 adb 가 재시작해 무선 기기가 사라진다(12-09 실측).
- adb 가 `not found`·`daemon not running` 으로 실패하면 6초 간격으로 3번 다시 한다.
- 기기가 목록에서 빠지면 기기 표의 주소, 그다음 mDNS 로 마지막에 본 주소로 `adb connect` 한다. mDNS 광고가 안 나오는 기기가 있다(12-09 A42).
- 그래도 없으면 원인(무선 디버깅 꺼짐·Wi-Fi 절전 추정)과 조치(무선 디버깅 다시 켜기 또는 USB)를 담아 종료 3 으로 끝난다.

## 앱을 지우지 않는다

`install` 은 `adb install -r -t` 만 한다. 서명이 다르거나(`UPDATE_INCOMPATIBLE`) 설치된 버전 코드가 더 높으면(`VERSION_DOWNGRADE`) 원인과 조치를 담아 실패한다. 지우기(데이터 삭제)는 사람 승인 뒤 사람이 하거나 승인을 받은 작업만 한다.

로컬 빌드는 버전 코드가 1 이라 기기에 깔린 개발 앱(코드 1000)보다 낮다. `ANDROID_BUNDLE_CODE=2000` 처럼 높여 빌드한다.

## 로컬 빌드 APK 는 첫 화면까지 못 간다 (12-09 실측)

origin/dev 로컬 개발 APK 는 설치·실행은 되지만 로딩 10% 에서 "게임 데이터를 받지 못했어요" 로 멈춘다.

- 앱은 개발 저장소 `versions/<앱 버전>/addressables/Android` 의 원격 카탈로그를 받아 쓴다.
- 그 카탈로그는 CI 가 만든 번들 이름을 가리키고, 로컬 빌드 APK 안의 번들은 이름이 달라 열리지 않는다.
- 그래서 실기기 확인에는 CI 가 만든 개발 APK(release-build 의 `android-dev-build-*` 산출물)를 쓴다. `install` 에 `--apk` 를 주지 않으면 가장 최신 CI 개발 APK 를 받아 설치한다(12-09 오너 결정, 야간 CI 빌드는 추가하지 않음). CI 개발 APK 는 CI 개발 키로 서명돼 이 맥 디버그 키로 서명된 앱 위에 덮어 깔리지 않는다. 승인받은 기기는 `--wipe` 로 개발 앱만 지우고 설치한다.

## 실측 (12-09, 이 Mac M5 Max)

| 단계 | 시간 | 비고 |
|---|---|---|
| 첫 빌드(새 작업 공간, Library 없음) | Unity 1770초 + 슬롯 대기 97초 | `unity-run --tier maint`, 최대 RSS 10.1GB |
| 두 번째 빌드(증분, 버전 코드만 바꿈) | Unity 258초 + 슬롯 대기 394초 | 최대 RSS 3.3GB |
| A42 설치(224MB, 무선) | 52.1초 | |
| A42 앱 시작(`am start -W`) | 1.4초 | |
| A42 첫 화면(로컬 빌드) | 도달 못 함 | 위 원격 카탈로그 불일치 |
| CI 개발 APK 받기(217MB) | 87.6초 | `fetch`, 한 번 받아 재사용 |
| CI APK 지우고 설치 | S24 81.5초 / A42 126.1초 | `install --wipe`, 1.0.4(366) |
| 앱 시작 | S24 0.4초 / A42 1.6초 | |
| 추가 리소스 94.3MB 받기 | S24 36초 / A42 46초 | 확인 창 `tap --x 0.72 --y 0.58` |
| 계정 질문 → 로그인 창 | 즉시 | 아니요 `tap --x 0.33 --y 0.58` |
| 익명 로그인 → 첫 화면 | 불가 | 로그인 창에 익명 버튼이 없음 |

## 익명 로그인이 앱에서 안 된다 (12-09)

로그인 창(`SignInDialog`)의 익명 버튼은 프리팹에서 꺼져 있다. 켜는 곳은 PlayMode 시험(`IngameFlowSmokeTest`)과 에디터 메뉴(`AutomaSpurtDebugMenu`)뿐이라, 실기기에서는 Google·Apple 로그인만 보인다. 실계정 없이 첫 화면까지 가려면 게임 저장소에서 개발 빌드(`DEVELOPMENT_BUILD` 또는 `LRM_CHEAT`)일 때 익명 버튼을 켜는 변경이 필요하다. 범위는 `SignInDialog` 초기화에서 버튼 활성 한 줄과 그 시험이다.

## 치트·디버그 메뉴

- 치트 묶음(`Assets/Game/Cheat`, 정의 `LRM_CHEAT`)은 개발 환경 앱 빌드와 안드로이드 라이브 QA 빌드에만 들어간다(`CheatBuildDefine.For`).
- 화면에 떠 있는 버튼을 누르면 시트가 열리고, 길게(0.8초) 누르면 오른쪽 가장자리 손잡이로 접힌다.
- 버튼은 로그인 뒤 서버 함수 `whoami` 가 이 uid 를 허용할 때만 보인다(`CheatAccess`). 익명 계정은 새 uid 라 허용 목록에 없으면 치트 버튼이 안 나온다. 익명 uid 를 개발 서버 허용 목록에 넣는 절차가 필요하다.
- 개발 빌드는 화면 아래에 Unity Development Console(빨간 오류 목록)이 뜬다.

에디터 전용이라 앱에서 안 되는 우회:

| 우회 | 위치 | 앱에서 |
|---|---|---|
| 이벤트 건너뛰기 미리보기(EventSkipPreview) | `Assets/Game/Cheat/EventSkip*.cs` `#if UNITY_EDITOR` | 없음 |
| 플레이 모드 종료 처리 | `TutorialController` | 해당 없음 |
| 익명 로그인 버튼 | `SignInDialog`(꺼짐), 켜는 곳은 `IngameFlowSmokeTest`·`AutomaSpurtDebugMenu` | 없음. Google·Apple 만 |
| 자동 로그인 | `EntryPointViewModel.DefaultSignIn` | 안드로이드는 Play 게임즈 자동 로그인을 먼저 시도한다. 12-09 두 기기 모두 실패해 로그인 창으로 갔다 |
| 스토리 테스터 확인 | `EntryInitializationManager_AuthenticatedLate` `STORY_TEST && !UNITY_EDITOR` | 스토리 테스트 빌드만 |

## 기존 도구와의 관계

- `~/.orca-triage/LoveRevolutionMaker/device-crawl.sh`: 설치된 빌드로 비전 크롤을 돌린다. 기기 잠금이 없어 `lock --serial any --owner crawl -- bash device-crawl.sh` 로 감싸면 같은 잠금을 쓴다. 녹화·결과 폴더 형식은 크롤러 쪽을 그대로 둔다.
- 설치 단계는 `install` 을 크롤 앞에 붙여 쓴다.
