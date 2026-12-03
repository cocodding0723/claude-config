# pstack 원칙 대비 작업 흐름 차이표와 개편안

작성일 2026-12-03. 종류: 설계 기록(구현 전, 사용자 승인 대기). 기준 커밋 a5cebbdb.

## 쉬운 말 3줄 요약

- 무엇: pstack(poteto) 9가지 원칙과 지금 기능 작업 흐름을 대조했고, 고칠 것 5개를 골랐다.
- 왜: 결정 대기로 밤새 멈추고, 녹화·부팅 실패 때 증거 없이 끝나는 일이 반복됐다. 규칙 문장은 많지만 검사로 막힌 것은 일부다.
- 할 일: 아래 우선순위 표에서 진행할 번호를 골라 승인한다. 구현은 승인 뒤 한다.

## 바뀐 전제 (12-02~03)

- Slack 메시지는 쓰지 않는다. 보고·결정은 Orca 봇 항목(`orca_item.py needs-you --ask --option`)으로 간다.
- 봇은 통합(운영)·PR 두 개다. 데이터·검사 봇은 제안 단계다.
- 단계별 모델은 `hubs/models.tsv` 한 곳에 있다(`feat-coord` Sonnet, `plan`·`review` Opus).

## 1. 차이표

판정: ✅ 지켜짐 · 🟡 부분 · ❌ 안 지켜짐.

| # | pstack 원칙 | 판정 | 지금 흐름 | 근거 |
|---|---|---|---|---|
| 1 | 목표 + 확인 방법만 준다 | 🟡 | 접수 칸이 있고 열 때 `--goal`·`--verify` 로 원문을 넘긴다. 하지만 확인 방법에 "누가·어디서 확인하나"가 없고, 비어도 다음 단계로 넘어간다 | `skills/orca-feature/SKILL.md:48,69`, `hubs/roles/role-feature.txt:7`, 시범 관찰 장치 후보 4·13 |
| 2 | 플레이북 라우팅 | ❌ | 단계 흐름이 하나(0~6)다. 버그·리팩터링·조사·화면 같음 확인이 같은 단계를 탄다. 크기(small/normal/large)만 갈린다 | `role-feature.txt:5,7,13` |
| 3 | 상태 도식 + INVARIANT | 🟡 | 이해·설계 단계에 "현재/바뀔 상태 도식"을 요구한다. 지켜야 할 규칙(INVARIANT)과 그 규칙을 깨는 경로 표시는 없고, 도식은 그림일 뿐 검사되지 않는다 | `role-feature.txt:8-9`, `skills/doc-kit/SKILL.md` «도식 3장»(개수만 셈) |
| 4 | 증거 = 실제 산출물 | 🟡 | "컴파일됨만으로 완료 주장 금지, 미실행은 확인 못 함" 규칙과 `board-done` 검사가 있다. 그러나 녹화가 막히거나 부팅 오류로 앱이 안 뜨면 `--no-capture "<이유>"` 로 통과할 수 있어, 증거 없이 끝난 사례가 생긴다 | `role-feature.txt:11,20`, 메모리 local-gate-and-local-qa(워커 "컴파일 오류 0" 오보), vfx-verify-motion-visibly, 코디네이터 사례: 녹화 막힘·부팅 오류로 증거 불가 |
| 5 | Visual parity baseline | 🟡 | 이해 단계에 "기준 캡처"가 있고 doc-kit 에 `image_diff.py` 가 있다. baseline 을 **바꾸기 전에** 찍었는지 검사하지 않고, 판정이 눈대중(전/후 나란히)이다. 녹화 자원(Unity 2슬롯·메모리 8GB 상한)이 병목 | `role-feature.txt:8`, doc-kit visual, 메모리 unity-record-memory-cap·parallel-then-integrate |
| 6 | 리드는 설계·검토, 구현 위임 / 같은 코드는 한 명 | ✅ | `plan`·`review` 를 Opus 작업자에게, 구현은 `build` 에게 맡긴다. 카드는 `file:` 라벨로 나눠 같은 파일 겹침을 막는다 | `role-feature.txt:4,24,27`, `hubs/models.tsv` |
| 7 | 사람을 막지 않는다 | 🟡 | 계획 승인 폐지(12-02), 되돌리기 쉬운 결정은 `--tier auto`. 하지만 봇 항목 답이 코디네이터로 **돌아오지 않아** 결정 카드를 올린 뒤 밤새 멈춘 사례가 있다 | `skills/orca-feature/SKILL.md:101-102`, `role-feature.txt:2,36`, `skills/orca-coordinator/SKILL.md:43`, 코디네이터 사례: 결정 카드 대기로 밤새 멈춤 |
| 8 | 결정 TSV | ✅ | `decision-log` 가 `decisions.tsv`(시각·무엇·왜·근거·결과·되돌리기)를 둔다. 결과 칸이 pstack 의 pixel-diff 0·INCONCLUSIVE 같은 판정 값으로 정해져 있지 않다 | `skills/decision-log/SKILL.md` |
| 9 | 반복 지시는 구조로 | 🟡 | `make-mistakes-impossible` 스킬이 있다. 역할 파일 한 줄이 300자를 넘고 날짜 붙은 예외가 쌓여(12-02·12-03) 규칙 문장이 계속 늘고 있다 | `skills/make-mistakes-impossible/SKILL.md`, `role-feature.txt:2,4,12`, `handoff.md` «Slack 봇 규칙 현황»(규칙 산재) |

### 이전 흐름 도식 (문제 위치 ⚠️)

```
0 접수 ──(확인 방법 비어도 통과 ⚠️1)──▶ 1 이해 ─▶ 2 설계 ─▶ 3 구현 ─▶ 4 검증
                                                                │
                              (녹화·부팅 실패 → --no-capture ⚠️4)│
                                                                ▼
6 반영 ◀── 사용자 병합 승인 ◀── 5 검수 ◀── 결정 카드(needs-you)
                                            │
                                (답이 코디네이터로 안 돌아옴 → 밤새 대기 ⚠️7)
```

## 2. 개편안 (우선순위 5개)

| 순위 | 무엇 | 왜 | 효과 | 바꿀 파일 | 위험 |
|---|---|---|---|---|---|
| 1 | **결정 대기 없애기**: 결정 카드에 기한·기본안 칸을 필수로 둔다. 기한이 지나면 기본안으로 진행하고 decisions.tsv 에 남긴다. 되돌릴 수 없는 것(병합·강제 push·배포·외부 게시)만 대기 | 원칙 7. 답이 안 돌아와 밤새 멈춤 | 시간: 대기 시간 0. 정확성: 진행 근거가 장부에 남음 | `orca_item.py`(needs-you `--default`·`--deadline`), `hub_report.py`, `role-feature.txt:2,35-36`, `skills/orca-coordinator` | 기본안이 틀리면 되돌리기 비용. 되돌릴 수 없는 항목 목록을 코드로 고정해 완화 |
| 2 | **증거 막힘 = 완료 아님**: `--no-capture` 를 "화면 변화 없음"에만 허용하고, 녹화·부팅 실패는 `INCONCLUSIVE` 로 기록해 검수 카드에 빨간 줄로 표시. 부팅 실패는 별도 fix 카드 자동 생성 | 원칙 4. 증거 없이 끝난 사례 | 정확성 큼. 토큰: 재작업 감소 | `board-done`(사유 종류 enum), `role-feature.txt:11,20`, `decision-log`(결과 값 목록) | 완료 처리 지연. 대신 실패 원인이 카드로 드러남 |
| 3 | **접수 양식 = 확인 방법 + 확인하는 사람 + 작업 종류(플레이북)**. 종류: 기능·버그(재현 먼저)·리팩터링(동작 같음)·화면 같음·조사. 종류별 단계 목록을 `board-stage` 가 카드에 복사 | 원칙 1·2. 한 흐름이 모든 일에 같은 단계를 요구(설정 저장소 카드가 Unity 증거를 요구받은 사례) | 정확성: 종류에 맞는 증거만. 토큰·시간: 불필요 단계 생략 | 새 `hubs/playbooks/*.md`(5개), `feature_open.sh`(`--kind`), `board-stage`, `role-feature.txt:5-9` | 플레이북 관리 비용. 5개로 시작 |
| 4 | **baseline 먼저 + 이미지 diff 판정**: 화면 종류 작업은 구현 카드 시작 전에 baseline 파일이 있어야 `board-ready` 가 배정. 판정은 `image_diff.py` 수치(바뀐 영역)로, 녹화는 기능 끝 통합 1회 유지 | 원칙 5. 눈대중 판정, baseline 누락 | 정확성. 녹화 횟수는 그대로(메모리 상한 지킴) | `board-ready`, doc-kit `image_diff.py` 출력 형식, `role-feature.txt:8,20` | 캡처 슬롯 대기. 캡처는 `qa` Sonnet low 로 싸게 |
| 5 | **상태 도식에 지킬 규칙 칸**: 설계 계획서 양식에 "지켜야 할 규칙(INVARIANT) 1~3줄 + 그것이 깨지는 경로"를 넣고 `plan_check.py` 가 빈 칸을 막는다. TLA+ 는 도입하지 않음(학습·실행 비용 대비 우리 화면 흐름 규모가 작음) | 원칙 3. 도식이 그림뿐 | 정확성: 버그 원인 설명·검수 기준이 계획서에 남음 | `~/orca/board/templates/plan.md`, `plan_check.py`, `role-feature.txt:9` | 계획 단계 몇 분 증가 |

원칙 6·8 은 지금 유지한다. 원칙 9 는 위 5개가 문장을 검사로 바꾸는 작업이므로 각 항목 구현 때 `role-feature.txt` 의 해당 문장을 "검사가 막는다" 한 줄로 줄인다.

### 변경 후 흐름 도식 (바뀐 곳 🔄)

```
0 접수[목표·확인 방법·확인자·종류 필수 🔄3] ─▶ 플레이북 단계 복사 🔄3
  ─▶ 1 이해[baseline 파일 필수(화면 종류) 🔄4] ─▶ 2 설계[INVARIANT 칸 🔄5]
  ─▶ 3 구현 ─▶ 4 검증[증거 or INCONCLUSIVE+fix 카드 🔄2]
  ─▶ 5 검수 ─▶ 결정: 기한 지나면 기본안 진행·장부 기록 🔄1 ─▶ 6 반영(사람 승인 유지)
```

## 3. 구현 결과 (12-03, 사용자 승인: 1~5 전부, 2번 수정)

2번은 사용자 수정대로 바꿨다. 건너뛰는 길을 남기지 않고, 증거를 못 만들면 막힘으로 둔다.

| 순위 | 바뀐 것 | 막는 곳 |
|---|---|---|
| 1 | 결정 카드에 `--reversible` 필수. 쉬움 30분·보통 2시간 기한이 질문에 붙고, 지나면 추천안으로 진행해 항목 댓글과 작업 공간 `decisions.tsv` 에 남긴다. 병합·ready·삭제(`D-DEL`)·외부 게시(`D-PUB`)는 기한 없이 사람 답 | `hub_report.py`, `orca_item.py expire`(통합 봇 「허브 보고 옮기기」가 drain 때 함께 부름), `decide_tiers.tsv` |
| 2 | `--no-capture` 없앰. Unity 저장소는 늘 캡처·녹화, 도구 저장소는 화면 파일 변경이 없을 때만 자동 생략. 녹화·부팅 실패는 `board-blocked`: 해결 카드를 열고, 원인·로그 근거·푸는 방법을 결정 요청으로 올리고, 해결 카드가 닫히기 전에는 완료 검사가 카드를 닫지 않는다 | `board-done`, 새 `board-blocked` |
| 3 | 접수 칸에 확인하는 사람·작업 종류 추가. 종류(기능·버그·리팩터링·화면·조사)별 단계 목록이 접수를 떠날 때 기능 카드에 붙는다 | `board_flow.py`, `board-stage`, `board/playbooks/`, `feature_open.sh --checker --kind` |
| 4 | 화면 종류는 바꾸기 전 캡처(`evidence:baseline`)가 없으면 구현 카드를 못 집고, 완료 때 `image_diff.py` 비교 결과(`evidence:diff`)를 요구한다 | `board_flow.claim_block`(board-claim·board-ready), `board-done` |
| 5 | 계획서에 지킬 규칙·깨지는 경로 칸 필수 | `plan_check.py`, `board/templates/plan.md` |

떠 있는 코디네이터: 도구(스크립트) 검사는 병합 즉시 모두에게 적용된다. 역할 문장(`role-feature.txt`)은 다음 재시작부터 읽힌다.

## 4. 진행 방법

- 항목마다 기능 1개 → 실제 과거 사례 재현으로 검사 실패 확인 → 통과 확인 → 커밋(make-mistakes-impossible 3절).
- 권장 순서는 표 순위대로다. 1·2 는 서로 파일이 겹치지 않아 병렬 가능하다.

<details><summary>참고</summary>

- pstack: github.com/backnotprop/pstack — `skills/poteto-mode/SKILL.md`, playbooks(feature·visual-parity), principle-never-block-on-the-human·prove-it-works·encode-lessons-in-structure, show-me-your-work.
- 11-18 정리: `~/Documents/90_정리기록/20261118-pstack-작업구조/handoff.md`, `시범-관찰기록.md`.
- 코디네이터 사례(녹화 막힘, 결정 카드 대기로 밤새 멈춤, 부팅 오류로 증거 불가)는 과제 지시문 기준이며 발생 시각·카드 번호는 미확인.

</details>
