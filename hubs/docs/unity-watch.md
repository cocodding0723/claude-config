# Unity 에디터 감시 (unity_watch.py)

**쉬운 말 3줄 요약**
- 무엇: 5분마다 떠 있는 Unity 에디터를 보고, 하나가 메모리 16GB 를 넘거나 10분 넘게 응답하지 않으면 이 맥 Orca 작업판에 알림 카드를 한 번 남긴다. 회복되면 회복 알림도 한 번 남긴다.
- 왜: 12-09 에 슬롯 밖 에디터 하나가 시험이 멈춘 채 42GB 까지 커지고 응답이 없었는데, 아무도 몰라 맥 메모리가 바닥나고 Unity 자리가 1개로 묶였다.
- 할 일: PR 병합 뒤 아래 설치 명령을 한 번 실행한다. 메모리·무응답 에디터는 자동으로 끄지 않는다(슬롯을 쥔 유휴 에디터만 끔). 알림을 보고 작업 주인을 확인한 뒤 `kill <pid>` 로 끈다.

## 동작

| 점검 | 기준 | 알림 종류 |
|---|---|---|
| 메모리 | 에디터 1개 RSS > 16GB (`LRM_UNITY_RSS_MAX_GB`) | `unity-rss` |
| 유휴 회수 | 슬롯을 쥔 에디터가 CPU 2% 미만 + `<프로젝트>/Logs/` 갱신 10분(`LRM_UNITY_IDLE_S`) 이상, 연속 두 회차. TERM, 30초 뒤 KILL. user 등급 제외. 에디터가 끝나면 unity-run 이 슬롯을 반납 | `unity-reclaim` |
| 무응답 | `unity command --project-path <프로젝트> editor status` 가 20초 안에 답하지 않은 상태가 10분(`LRM_UNITY_HANG_S`) 이상 | `unity-hang` |

- 에디터 = 실행 파일이 `Unity.app/Contents/MacOS/Unity` 인 프로세스. 임포트 작업자(`AssetImportWorker`)는 뺀다. 슬롯 안팎을 가리지 않는다.
- 응답 확인이 시간 초과가 아닌 이유로 실패하면(CLI 없음, 파이프라인 패키지 없음) 무응답으로 세지 않는다.
- 알림은 `board_notify.py post --kind unity-rss|unity-hang --source unity_watch` 로 작업판 모음 카드에 쌓인다. Slack 으로는 보내지 않는다.
- 상태는 `~/.config/lrm-hubs/unity-watch.json`. 같은 문제는 회복 전까지 한 번만 알린다. 끝난 pid 는 지운다.
- 기준값은 `unity_watch.py` 맨 위 한 곳에 있다. 종료 코드: 0 정상, 3 경고 상태 에디터 있음, 2 인자 오류.

## 수동 확인

```sh
python3 ~/.config/lrm-hubs/unity_watch.py --dry-run   # 알림 없이 에디터 목록·판정만
```

## 설치 (PR 병합 뒤, 오너 승인 후)

```sh
ln -sf ~/orca/claude-config/hubs/scripts/unity_watch.py ~/.config/lrm-hubs/unity_watch.py
sed "s#__HOME__#$HOME#g" ~/orca/claude-config/hubs/launchd/ai.lrm.unitywatch.plist > ~/Library/LaunchAgents/ai.lrm.unitywatch.plist
plutil -lint ~/Library/LaunchAgents/ai.lrm.unitywatch.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.lrm.unitywatch.plist
launchctl kickstart gui/$(id -u)/ai.lrm.unitywatch && sleep 30 && tail ~/.config/lrm-hubs/unity-watch.launchd.log
```

끄기: `launchctl bootout gui/$(id -u)/ai.lrm.unitywatch`.

## 남은 일: 에디터 녹화 시간 상한 (LRM 저장소 verify.sh)

12-09 사고의 직접 원인은 `verify.sh --editor --record` 의 시험 클라이언트만 죽고 에디터 안 시험과 Game View 녹화가 35분 넘게 이어진 것이다. verify.sh 쪽에 필요한 사양은 다음과 같다.

- 녹화 상한: `--timeout` 과 별개로 녹화 최대 길이(기본 15분, 환경 변수로 조정). 넘으면 녹화를 멈추고 시험을 중단 요청한다.
- 클라이언트 종료 처리: 브릿지 클라이언트가 끝나거나 죽으면(`trap EXIT`) 에디터에 녹화 중지·플레이모드 종료 요청을 보낸다.
- 결과: 상한으로 멈추면 종료 코드를 따로 두고 "녹화 상한 도달" 을 출력해 원인을 남긴다.
