# CI 원칙 검사(Principle Guard)

상태: 초안 — 사용자 검토 필요. 정본은 LRM `Tools/ci/principles/check.mjs`·`.github/workflows/principle-guard.yml`. PR 에서 추가·바뀐 줄만 본다.

| 규칙 | 걸리는 것 | 고치는 법 |
|---|---|---|
| `debugLog` | `Assets/Game`·`Assets/Tests` 의 `Debug.Log*` | 프로젝트 로거 사용 |
| `runtimeUi` | `AddComponent`·`new GameObject` | 프리팹으로 |
| `configNumber` | `public`·`[SerializeField]` 정수 필드 기본값(0·1 제외) | 설정 객체·시트로 |
| `localJson` | `Assets/RawAssets/Local/Data/*.json` 새 파일 | 시트 → 코드젠 경로 |
| `addressablesJson` | Addressables 주소에 `.json` | 표 주소 사용 |
| `aiTrace` | 커밋·PR 본문의 `Co-Authored-By`·`Generated with` | LRM 저장소에서는 지운다 |

예외는 그 줄 끝에 `// principle-ok: 이유`. `Editor/` 폴더는 일부 규칙 제외.
