# Unity Accelerator 로컬 캐시

새 작업 공간의 첫 임포트를 줄이려고 이 Mac 에 Unity Accelerator 를 띄운다. 2026-12-06 실측에서 첫 임포트가 158초에서 103초로 줄었다(에셋 11198개 중 약 6990개를 캐시에서 받음).

## 구성

- 실행: colima 프로필 `accel`(CPU 2·메모리 4GB·Rosetta) 안의 Unity 공식 이미지 `unitytechnologies/accelerator:v1.0.946-g7cc8240`, 컨테이너 이름 `unity-accelerator`, 메모리 상한 3GB.
- 포트: 10080(캐시), 8090(대시보드). 저장: `~/UnityAccelerator/storage`, 상한 60GB(넘으면 55GB 까지 비움).
- 켜기: `colima start accel && docker start unity-accelerator`. 확인: `nc -z 127.0.0.1 10080`.

## 로그인 때 자동 켜기

`hubs/scripts/accel_autostart.sh install` 이 스크립트 사본을 `~/Library/Application Support/ai.lrm.accel/` 에 두고 사용자 LaunchAgent `ai.lrm.accel` 을 `~/Library/LaunchAgents` 에 설치한다. 로그인 때 한 번, 그 뒤 300초마다 `accel_autostart.sh check` 를 실행한다. check 는 127.0.0.1:10080 이 응답하면 바로 끝나고, 무응답이면서 `colima list` 의 accel 상태가 Stopped 일 때만 `colima start accel` 을 실행한다. VM 이 켜져 있는데 포트만 죽은 경우는 로그만 남긴다(컨테이너 문제를 VM 재시작으로 덮지 않기 위해). 동시 실행은 `~/Library/Caches/ai.lrm.accel.lock` 잠금으로 막고, 30분 넘은 잠금은 치운다. KeepAlive 대신 주기 점검을 쓰는 이유는 `colima start` 가 바로 끝나는 명령이라 KeepAlive 가 계속 다시 실행하기 때문이다. 컨테이너는 재시작 정책(unless-stopped)으로 VM 과 함께 뜬다. colima 경로는 설치 때 PATH 에서 찾아 넣는다. 로그는 `~/Library/Logs/ai.lrm.accel.log`, 확인은 `launchctl print gui/$(id -u)/ai.lrm.accel`, 제거는 `accel_autostart.sh uninstall`(VM 은 끄지 않음)이다. `install.sh` 는 이 plist 를 설치하지 않는다.

주기 점검을 넣은 계기: 2026-12-06 19:49:47 accel VM 이 꺼졌다. 게스트 기록은 `Power key pressed short` → 정상 poweroff 로, 호스트의 limactl hostagent 가 종료 요청을 보낸 경우다. 같은 시각 colima·limactl 명령 실행 기록은 없고, 저장소·훅·LaunchAgent 에 accel 을 끄는 스크립트도 없다. VM 을 Orca 에이전트 세션 안에서 켜면 hostagent 가 그 세션 환경을 물려받으므로, 세션 정리 때 신호를 받아 꺼졌을 가능성이 가장 높다(확정 못 함).

## 배치 실행(자동)

`hubs/scripts/unity-run` 이 `-batchmode` Unity 실행에 캐시 인자를 붙인다. 조건과 동작은 아래와 같다.

- 10080 이 응답할 때만 붙인다. 응답이 없으면 인자 없이 기존대로 실행한다.
- `-projectPath` 에 `Library` 가 없으면(첫 임포트) `-cacheServerWaitForUploadCompletion` 을 더한다. 이것이 없으면 배치가 업로드 전에 끝나 캐시가 차지 않는다.
- 명령에 `-cacheServerEndpoint`·`-EnableCacheServer` 가 이미 있으면 건드리지 않는다.
- 끄기: `LRM_ACCEL=0`. 주소·접두사: `LRM_ACCEL_ENDPOINT`(기본 127.0.0.1:10080), `LRM_ACCEL_PREFIX`(기본 default). 개인 설정이 켜져 있으면 `LRM_ACCEL=0` 이어도 Unity 는 캐시를 쓴다.

`feature_open.sh`·`create_worker_ws.sh` 는 끝에 10080 응답을 확인해, 꺼져 있으면 켜는 명령을 경고로 보여 준다. 실패로 치지 않는다.

## 에디터 개인 설정(unity-run 을 거치지 않는 실행)

GUI 에디터, 게임 저장소 스크립트(`Tools/verify/verify.sh`, `Tools/cd/dev-distribute.sh` 등), `unity-run -- bash <스크립트>` 에는 캐시 인자가 붙지 않는다. 이 실행들은 에디터 개인 설정으로 캐시를 쓴다. 2026-12-07 에 인자 없는 배치 실행에서 `connected - 127.0.0.1:10080`, 1회차 업로드 20개·2회차 내려받기 20개를 확인했다.

| 키(`com.unity3d.UnityEditor5.x`) | 값 | 뜻 |
| --- | --- | --- |
| `CacheServer2Mode` | 정수 0 | 켬(1 은 끔) |
| `CacheServer2IPAddress` | `127.0.0.1:10080` | 주소 |

- 켜기: `defaults write com.unity3d.UnityEditor5.x CacheServer2Mode -int 0 && defaults write com.unity3d.UnityEditor5.x CacheServer2IPAddress -string 127.0.0.1:10080`. 에디터의 `Unity > Settings > Asset Pipeline` 에서 `Default Mode` 와 `Default IP address` 를 바꿔도 같다.
- 쓸 때 떠 있던 Unity 는 종료하면서 설정 전체를 자기 값으로 다시 써서 새 값을 지운다. `defaults` 로 쓸 때는 Unity 가 모두 꺼진 상태에서 한다. 지워진 경우 다음 `unity-run` 이 다시 채운다.
- 접두사·내려받기·올리기는 개인 설정에 없고 프로젝트 설정 값이다(게임 저장소는 접두사 `default`, 둘 다 켬). 그래서 `unity-run` 의 접두사도 `default` 다. 로그의 `Using cacheserver namespaces` 줄로 확인한다.
- 프로젝트의 `Project Settings > Editor > Unity Accelerator` 가 `Use global settings` 이어야 개인 설정이 쓰인다(기본값). 프로젝트 파일은 바꾸지 않는다.
- `-cacheServerWaitForUploadCompletion` 이 없어, 첫 임포트 직후 끝나는 배치는 일부를 올리지 못할 수 있다.

## 직접 실행 검사

`claude/hooks/unity-guard.sh`(PreToolUse)는 Claude 가 Unity 실행 파일을 `unity-run` 없이 배치로 부르면 거부하고, `verify.sh` 를 감싸지 않고 부르면 경고한다. 자리 규칙 때문에 필요한 직접 실행은 명령 앞에 `LRM_UNITY_DIRECT=1` 을 붙인다. 스크립트 파일 안의 Unity 호출은 보지 못한다.

## 주의

- 캐시는 Unity 버전·빌드 대상마다 따로 쌓인다.
- 대기 비용은 VM CPU 약 1%, VM 메모리 0.7~3.6GB 다.
