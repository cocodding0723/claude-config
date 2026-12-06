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
- 끄기: `LRM_ACCEL=0`. 주소·접두사: `LRM_ACCEL_ENDPOINT`(기본 127.0.0.1:10080), `LRM_ACCEL_PREFIX`(기본 lrm).

`feature_open.sh`·`create_worker_ws.sh` 는 끝에 10080 응답을 확인해, 꺼져 있으면 켜는 명령을 경고로 보여 준다. 실패로 치지 않는다.

## GUI 에디터(한 번 설정)

사용자 설정이라 저장소 커밋이 필요 없고, 이 Mac 의 모든 작업 공간에 적용된다.

1. 에디터에서 `Unity > Settings > Asset Pipeline` 을 연다.
2. `Unity Accelerator (Cache Server)` 의 `Default Mode` 를 `Enabled` 로 바꾼다.
3. `Default IP address` 에 `127.0.0.1:10080` 을 넣고 `Check Connection` 으로 확인한다.
4. Download·Upload 를 켠다. 배치와 같은 캐시를 쓰려면 `Namespace prefix` 를 `lrm` 으로 맞춘다.

프로젝트의 `Project Settings > Editor > Unity Accelerator` 가 `Use global settings` 이어야 위 설정이 쓰인다(기본값). 프로젝트 파일은 바꾸지 않는다.
설정 대신 Unity Hub 의 프로젝트별 명령줄 인자에 `-EnableCacheServer -cacheServerEndpoint 127.0.0.1:10080 -cacheServerNamespacePrefix lrm -cacheServerEnableDownload true -cacheServerEnableUpload true` 를 넣어도 된다.

## 주의

- 캐시는 Unity 버전·빌드 대상마다 따로 쌓인다.
- 대기 비용은 VM CPU 약 1%, VM 메모리 0.7~3.6GB 다.
