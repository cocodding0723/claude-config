# 디스크·윈도우 PC 점검 (host_watch.py)

**쉬운 말 3줄 요약**
- 무엇: 이 맥 디스크 여유가 10GB 아래로 내려가거나 윈도우 PC 에 ssh 로 접속이 안 되면 이 맥 Orca 작업판에 알림 카드를 한 번 남긴다. 복구되면 복구 알림도 한 번 남긴다.
- 왜: 배포·실기 QA 가 윈도우 PC 한 대에 묶여 있어서 PC 가 꺼지면 작업이 소리 없이 멈춘다. 디스크가 차면 빌드·워크스페이스 생성이 실패한다.
- 할 일: 디스크 점검은 패널 수집기(90초 주기)에 붙어 있어 따로 할 일이 없다. PC 점검은 아래 순서로 직접 설치한다.

## 동작

| 점검 | 문제 기준 | 알림 |
|---|---|---|
| `disk` | 홈 볼륨 여유 < `LRM_DISK_ALERT_GB`(기본 10) | 첫 회차 |
| `pc` | `ssh -o BatchMode=yes -o ConnectTimeout=15 home exit` 실패 | 2회 연속 실패 뒤 |

- 알림은 `board_notify.py post --kind host-disk|host-pc` 로 작업판 모음 카드 `📥 자동 알림` 에 쌓인다(`main-route` 가 board 일 때).
- 상태는 `~/.config/lrm-hubs/host-watch.json`. 같은 장애는 복구 전까지 한 번만 알린다.
- 종료 코드: 0 정상, 3 문제 있음, 2 인자 오류.

## 수동 확인

```sh
~/.config/lrm-hubs/host_watch.py pc --dry-run    # 알림 없이 접속 결과만
~/.config/lrm-hubs/host_watch.py disk --dry-run
```

## PC 점검 설치 (5분 간격, 직접 실행)

PC 가 켜진 뒤 `ssh home exit` 가 비밀번호 없이 통과하는지 먼저 확인한다. 그다음 아래 plist 를 `~/Library/LaunchAgents/ai.lrm.hostpc.plist` 로 저장하고 적재한다.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ai.lrm.hostpc</string>
  <key>ProgramArguments</key><array>
    <string>/opt/homebrew/bin/python3</string>
    <string>/Users/gangchanhyeong/.config/lrm-hubs/host_watch.py</string>
    <string>pc</string>
  </array>
  <key>StartInterval</key><integer>300</integer>
  <key>StandardErrorPath</key><string>/Users/gangchanhyeong/.config/lrm-hubs/host-watch.log</string>
</dict></plist>
```

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.lrm.hostpc.plist
launchctl list | grep hostpc          # 두 번째 칸이 0 이면 정상, 3 이면 PC 접속 실패
# 끄기
launchctl bootout gui/$(id -u)/ai.lrm.hostpc
```

## 윈도우 쪽 함께 할 일

- 전원 옵션: 절전·최대 절전 끄기, 자동 업데이트 재부팅 시간 지정.
- Tailscale 서비스 시작 유형 자동, OpenSSH 서버 서비스 자동.
