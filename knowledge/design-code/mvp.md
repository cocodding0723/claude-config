# MVP — 수동 View, 순수 Presenter

상태: 초안 — 사용자 검토 필요 (2026-12-01, LRM `origin/dev` 코드에서 추림)

## 규칙

- View 는 상태 하나를 받아 그리기만 한다(`IView<TState>.Render`). 도메인 규칙·분기를 모른다.
- Presenter 는 입력 → 명령·문구, 도메인 → 화면 상태 조립을 맡는다. `MonoBehaviour`·`GameObject` 에 의존하지 않아 EditMode 에서 바로 시험된다.
- 수명은 `IPresenter.BindAsync(ct)` 로 시작하고 `Dispose` 로 구독을 끊는다. 일회성 결과는 UniTask 결과 메서드로 낸다.
- 화면 상태 조립이 커지면 `*ViewStateBuilder` 로 떼어 Presenter 는 클릭 분기만 남긴다.

## 좋은 예 (LRM 경로)

- `Assets/Game/Core/UiContract/IView.cs`, `IPresenter.cs` — 공용 계약.
- `Assets/Game/Data/ExternalModule/PassModule/Presentation/PassPresenter.cs` — View 는 `PassViewState` 만 그림, 판정·문구는 Presenter 한 곳. 아트 Variant 가 여럿이어도 규칙 중복 없음.
- `Assets/Game/Data/ExternalModule/CharacterModule/Presentation/CharacterPresenter.cs`, `StageGraphModule/Presentation/StageSelectPresenter.cs` — 모듈 안 `Presentation/` 폴더 배치.

## 검토가 필요한 예

Presenter 파일에 Unity 의존(`using UnityEngine`·`MonoBehaviour`·`GameObject`)이 보이는 곳. 일부는 수학 타입(`Vector2`)만 써서 허용 범위일 수 있다.

- `Assets/Game/SceneView/MiniGame/CoinFlip/CoinFlipPresenter.cs`
- `Assets/Game/SceneView/Scene/Ingame/Component/Inventory/IngameInventoryPresenter.cs`
- `Assets/Game/SceneView/Scene/Ingame/View/RankingView/Component/RankingPresenter.cs`
- `Assets/Game/SceneView/Util/Module/CurrencyFly/CurrencyFlyPresenter.cs`
- 경계: `Assets/Game/Core/TapFx/TapEffectPresenter.cs` — 입력·UI 를 직접 다루지 않고 계산만, 할당 없는 배열 재사용.

## 흔한 실수

- View 에 `if (state.IsLocked && rules...)` 같은 판정을 넣음 → Presenter 로 옮기고 View 는 `state.ShowLock` 만 읽는다.
- 런타임에 `AddComponent`·`new GameObject` 로 UI 조립 → 프리팹으로 만든다(CI `runtimeUi` 규칙).
- Presenter 를 `static` 헬퍼로 만듦 → 인스턴스 + 생성자 주입.
