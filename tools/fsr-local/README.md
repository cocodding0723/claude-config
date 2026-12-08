# fsr-local — 플레이 중 코드 반영(Fast Script Reload) 켜고 끄기

> **읽는 때**: 연출 값을 맞추면서 플레이를 끄지 않고 코드를 반영하고 싶을 때. 에디터 개발용이다.
> **범위**: 자기 컴퓨터의 작업 공간 하나. 게임 저장소에는 아무것도 커밋되지 않고 앱 빌드에도 들어가지 않는다. 작업자(에이전트) 기본 흐름에는 넣지 않는다.

## 쓰는 법

```sh
fsr-local on ~/orca/workspaces/LoveRevolutionMaker/<작업 공간>      # 에디터를 닫고 실행
fsr-local status ~/orca/workspaces/LoveRevolutionMaker/<작업 공간>
fsr-local off ~/orca/workspaces/LoveRevolutionMaker/<작업 공간>     # 에디터를 닫고 실행
```

1. `on` 한 뒤 에디터를 연다. 콘솔에 `[fsr-local] 켜짐` 이 찍힌다.
2. 플레이를 시작하고 `.cs` 파일을 저장한다. 1~몇 초 뒤 반영된다.
3. 끝나면 에디터를 닫고 `off` 한다.

`fsr-local` 이 PATH 에 없으면 claude-config 에서 `./install.sh` 를 돌리거나 `tools/fsr-local/fsr-local` 을 직접 부른다. 처음 한 번은 FSR 원본을 GitHub 에서 받는다. 옵션과 종료 코드는 `fsr-local <명령> --help`.

## 켠 동안 달라지는 것

| 항목 | 내용 |
|---|---|
| 자동 새로고침 | **꺼진다.** 플레이 밖에서 고친 코드는 `Cmd+R` 로 컴파일한다. |
| 코드 최적화 | Debug. Release 면 작은 함수의 변경이 조용히 빠진다. |
| 적용 범위 | 그 작업 공간을 연 에디터 실행만. 맥 전체 에디터 설정(EditorPrefs)과 프로젝트 설정은 바꾸지 않는다. |
| 배치 모드 | 위 두 설정을 적용하지 않는다. |

## 되는 파일과 안 되는 파일

시험한 게임 파일은 5개다. 3개는 됐고 2개는 실패했다.

| 파일 종류 | 결과 | 시험한 예 |
|---|---|---|
| 일반·private·static·async 함수, 람다 | ✅ 반영 | 동전 연출, 결산 창, 스퍼트 화면 계산 |
| `init`·`record` 를 선언한 파일 | 🔴 컴파일 오류, 반영 안 됨 | 결산 계산 |
| `internal` 멤버에 접근하는 파일 | 🔴 호출할 때마다 예외, **플레이를 끝낼 때까지 지속** | 페이지 넘김 연출 |

⚠️ 콘솔에 `Hot-reload completed` 가 찍혀도 실패했을 수 있다. 화면의 값으로 확인한다.

## 문제가 나면

1. 플레이를 끝낸다. 파일을 되돌려도 예외는 플레이가 끝나야 풀린다.
2. 에디터를 닫고 `fsr-local off <작업 공간>`.
3. 에디터를 다시 연다.

`off` 뒤에도 `git status` 에 남는 항목은 이 명령이 만든 것이 아니다. 에디터를 여는 것만으로도 몇몇 추적 파일(`ES3Defaults.asset`, 일부 `.meta`)이 바뀔 수 있다. 커밋 전에 확인한다.

## 확인한 것 (2026-12-08, Unity 6000.3.16f1)

| 확인 | 결과 |
|---|---|
| 뒤에 띄운 에디터를 Release 로 시작 | 플레이 전에 Debug 로 바뀜 |
| 플레이 중 동전 연출 파일 저장 3회 | 3회 반영, 4.09 / 0.73 / 1.03초 |
| 켠 상태의 게임 Android·iOS 플레이어 스크립트 컴파일 | FSR 어셈블리·참조 0 |
| 빈 프로젝트의 실제 iOS 빌드(FSR 의 빌드 포함 스위치까지 켬) | 게임 코드와 `UnityEngine.*` 뿐 |
| 같은 빌드를 손질 안 한 원본으로 | FSR·Harmony 등 4개가 들어가고 빌드 실패 |
| `off` 뒤 | `git status` 0개 |

켠 상태의 게임 전체 앱 빌드와, 에디터 창을 다시 앞으로 가져올 때 새로고침이 막히는지는 확인하지 않았다.

## 동작 방식

- **위치**: `Assets/_FsrLocal/`. `Packages/` 에 넣으면 추적 파일 `Packages/packages-lock.json` 이 바뀌므로 쓰지 않는다.
- **커밋 제외**: 저장소의 `.git/info/exclude` 에 두 줄을 넣는다. 이 파일은 모든 작업 트리가 함께 쓰므로, 마지막으로 켠 곳을 끌 때 지운다.
- **사본**: `~/.local/share/lrm-fsr/51140b7/`. 원본 커밋 `51140b7` 에서 업데이트 확인 요청과 설정 변경 창 두 줄을 빼고, 어셈블리는 에디터 전용으로, DLL 에는 `UNITY_EDITOR` 제약을 건다. `on` 과 `status` 가 내용을 검사한다. 어긋나면 `fsr-local prepare --force`.
- **빌드 제외**: 원본 그대로면 `System.Runtime.CompilerServices.Unsafe.dll` 이 플레이어에 들어간다. 위 제약으로 막는다.
- **Easy Save 3**: 에디터 전용이 아닌 어셈블리는 추적 파일 `ES3Defaults.asset` 에 이름이 적힌다. FSR 어셈블리를 전부 에디터 전용으로 둔 이유다.
- **Hot Reload(SingularityGroup)**: 저장소에 있는 별도 도구다. 둘을 동시에 켜지 않는다(함께 켠 시험은 하지 않았다).
