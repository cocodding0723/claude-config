# 로컬 시험 모음 (test/local-suite 전용)

이 폴더는 게임 저장소의 로컬 전용 브랜치 `test/local-suite` 에만 있다. push·dev 병합 금지(훅이 막음).

- 꺼내기: `lrm-verify suite pull` → `.lrm-local/suite/Tests.Local/`(git 무시 위치)
- 저장: `lrm-verify suite save -m "<기능> 시험"` → 체크아웃 없이 브랜치에 커밋
- 실행: `lrm-verify pure`(바뀐 순수 코드 관련만) · `lrm-verify pure --all`

규칙
1. 기능마다 폴더 하나: 시험 `.cs` + `edges.md`(경계값 표, 구현 전에 먼저).
2. 대상 생성은 `Build.Port<IPort>(...)` 로만. 타입 이름·생성자를 시험에 쓰지 않는다.
3. 공개 계약(입력·결과·포트 호출)만 본다. 비공개 필드·리플렉션 접근은 `lrm-verify` 가 실패로 낸다.
4. 수치 로직은 FsCheck 무작위 시험을 붙일 수 있다(`using FsCheck.NUnit;` 이 있으면 자동으로 패키지 추가).
