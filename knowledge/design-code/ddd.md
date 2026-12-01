# DDD — 순수 도메인, 포트/어댑터

상태: 초안 — 사용자 검토 필요 (2026-12-01, LRM `origin/dev` 코드에서 추림)

## 규칙

- 모듈 폴더는 `Domain/`(순수 규칙) · `Application/`·`Presentation/`(조립·화면) · `Integration/`·`Infrastructure/`(바깥 세계 어댑터)로 나눈다.
- `Domain/` 은 Unity·Firebase·시트 로더를 모른다. 입력은 값 객체, 출력은 결과 값.
- 바깥 의존은 도메인 쪽 인터페이스(포트)로 받는다. 구현(어댑터)은 `Integration/` 에, 테스트는 기록용 가짜로 바꿔 끼운다.
- 범용 구현(파서·트리·토크나이저)은 기능 모듈 밖 공용 모듈에 둔다.

## 좋은 예 (LRM 경로)

- `Assets/Game/Data/ExternalModule/CharacterModule/Domain/*Rules.cs` — 성장·만남·시너지 규칙이 순수 클래스.
- `Assets/Game/Data/Module/AutomaModule/Run/IAutomaPlayerPort.cs` — 포트. 인게임은 PlayerManager 어댑터, 테스트는 가짜.
- `Assets/Game/Data/ExternalModule/CharacterModule/Integration/CharacterIngameAdapters.cs` — 인게임 매니저 위 어댑터, `internal sealed`.
- `Assets/Game/Data/ExternalModule/PassModule/Domain/Atoms/*AtomEvaluator.cs` — 조건식 원자마다 평가기 하나.
- `Assets/Game/Data/ExternalModule/FeedbackModule/Domain/BugReport*.cs` — 입력·제한·형식을 값 객체로 분리.

## 흔한 실수

- 도메인에서 `PlayerManager.Instance` 같은 전역 호출 → 포트로 받는다.
- 어댑터를 `public` 으로 열어 다른 모듈이 직접 씀 → `internal`, 주입으로만 노출.
- 규칙 값을 도메인 안 `const` 로 흩뿌림 → 모듈 설정 객체(`*Config`·`*Settings`) 한 곳.
