# 작업 카드: <할 일>

labels: `kind:task`(생략 가능) · `file:<고칠 경로 접두>`

순서: 독립 | 순차(<앞 카드 id>) — 계획서 카드 표와 같게. 순차 카드는 앞 카드 작업자가 이어 받는다.

## 지시(사용자 원문 + 뒤 지시)

비우면 board-claim 이 거부한다. 요약하지 말고 그대로 옮긴다. 추가 지시가 오면 이 칸에 덧붙이고 새 작업자에게 준다.

- 원문(<날짜>): "<사용자 말 그대로>"
- 뒤 지시(<날짜>): "<추가 지시 그대로>"

## 완료 기준

- <확인 가능한 결과 한 줄씩>

## 작업

게임 저장소 카드는 이 순서(로컬 검증 흐름, 사용자 승인 12-06). 시험 코드는 로컬 전용 브랜치에만 — 기능 브랜치에 넣지 않는다.

- [ ] 경계값 표 먼저: `lrm-verify suite pull` 뒤 `.lrm-local/suite/Tests.Local/<기능>/edges.md` 에 0·최대·음수·빈 값·동점·취소·연타·재진입·일시정지 줄(해당 없으면 `해당 없음 — 이유`)
- [ ] 순수 시험 먼저(TDD): 도메인·Presenter 는 표의 줄마다 시험 → 실패 확인 → 구현. 대상은 `Build.Port<포트>()`·`Build.Make<T>()` 로만 만들고 공개 계약만 본다. 수치 로직은 FsCheck 무작위 시험 선택
- [ ] 구현
- [ ] `lrm-verify gate` 통과(정적 분석 → 순수 시험 → 경계값 표 → 영향 범위). 통과 뒤 `lrm-verify suite save -m "<기능> 시험"`
- [ ] 영향 표: `lrm-verify impact` 출력 표를 PR 검증 절에 붙임(blast-radius 기준으로 '확인'·'높음' 줄마다 근거)
- [ ] 화면이 바뀌면 `lrm-verify observe` 가 고른 화면만 디버그 진입·가짜 상태 프리셋으로 녹화, 영상은 비공개 Artifact 링크
- [ ] 컴파일 → `~/orca/board/bin/board-run compile -- <컴파일 명령>` 이 출력한 `evidence:compile=… commit=…` 줄
- [ ] 관련 EditMode → `board-run editmode --result <xml> -- <EditMode 명령>` 이 출력한 `evidence:editmode=…` 줄(통과 1개 이상, 전부 건너뜀 거부)

## 살아 있음 표시(heartbeat)

단계가 바뀔 때(조사 끝·구현 끝·시험 통과)와 30분 넘게 길어질 때 `~/orca/board/bin/board-beat <카드 id> <작업자> "<한 줄>"` 로 갱신한다. 시험은 `~/orca/board/bin/board-run … --card <카드 id> --actor <작업자> -- …` 로 돌리면 갱신과 증거 기록이 함께 된다. 30분 넘게 갱신이 없으면 패널에 ⚠ 가 뜬다.

## 완료

완료 보고 전에 자가 검증을 통과한다. 불합격이면 항목마다 만들 명령이 나온다. 통과 뒤 커밋이 더 생기면 다시 돌린다.

```bash
board-verify <카드 id> <작업자>
board-done <카드 id> <작업자>
```

증거 줄은 카드 notes 나 코멘트에 한 줄씩 단다(`bd comments add <id> "evidence:compile=/abs/compile.log commit=<브랜치 끝>"`).
board-run 로그는 실행한 작업 트리 내용(tree)이 브랜치 끝과 같아야 한다. 커밋 전에 돌렸어도 그대로 커밋했으면 인정된다.
손으로 쓴 로그·빈 로그는 거부된다. Unity 프로젝트가 아닌 저장소의 카드는 도구 카드로 판정돼 `board-run test -- <시험 명령>` 증거를 낸다(`kind:tool` 을 붙이지 않아도 됨. 일반 카드로 강제하려면 `kind:task`).
