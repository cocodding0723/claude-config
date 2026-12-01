# DI·비동기 — VContainer·R3·UniTask·ZLinq

상태: 초안 — 사용자 검토 필요 (2026-12-01. 사용 빈도는 `Assets/Game` C# 7개 중 1개 표본: UniTask 85, ZLinq 12, R3 6, VContainer 3, INeedDI 2)

## 규칙

- 조립은 기능별 `*Installer.cs` 에서 한다. 예: `Assets/Game/Data/ExternalModule/UserModule/UserNickname/NicknameResolverInstaller.cs`, `Assets/Game/SceneView/Scene/Main/View/StageSelectView/StageSelectInstaller.cs`.
- 바꿔 끼울 구현이 있거나 상태가 있으면 인스턴스 + 생성자 주입. `public static` 전역 값 금지.
- 비동기는 UniTask. 공개 비동기 메서드는 `CancellationToken` 을 받고, 화면 수명 토큰과 연결한다.
- 이벤트 스트림은 R3. 구독은 Presenter `Dispose` 에서 끊는다(`CompositeDisposable` 등).
- 프레임마다 도는 컬렉션 처리는 ZLinq 로 할당을 줄인다. 한 번 도는 코드는 일반 LINQ 도 괜찮다.

## 흔한 실수

- `async void` → `async UniTaskVoid` 또는 UniTask 반환.
- `Forget()` 뒤 예외 무시 → 로그·사용자 안내 경로를 둔다.
- 구독을 만들고 끊지 않음 → 화면 재진입마다 중복 호출.
