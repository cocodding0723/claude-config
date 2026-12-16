# 변경 문서 — 관리자에게 넘기는 PR 문서와 설계 확인

봇이 만든 PR 을 Ready 뒤 오너(관리자)에게 넘기는 문서, 그리고 구현 전에 확인받는 설계·구조 문서다. Claude 문서(Artifact 도구가 있으면 HTML 아티팩트)로 올리고 링크로 전한다. 문서의 끝은 오너의 승인 또는 수정 요청이다. 견본: 실제 PR 1658 문서(오너 통과).

## 언제 만드나

- 봇이 관리하는 작업 공간의 PR 이 Ready 가 되면 만든다. 봇이 만들지 않은 PR 은 요청할 때만.
- 구현 전 설계 확인과 구조 확인은 한 장으로 합친다(`change_doc.py design`).

## 만드는 순서

```sh
S=skills/doc-kit/scripts
python3 $S/extract_facts.py --repo <게임 저장소> --pr <번호> --ref origin/dev --out facts.json   # 사실, 약 1초
python3 $S/change_doc.py render facts.json --out <폴더>        # index.html(개요) + 상세 장
# 봇이 class="todo" 칸을 채운다(아래 규칙)
python3 $S/change_doc.py check <폴더>                         # 남은 칸이 있으면 종료 1
```

- 범위로 뽑을 때는 `--range origin/dev..<브랜치>`, squash 병합 PR 은 `--commit <해시>`.
- 패키지 스크립트 이름까지 풀려면 `--pkg <프로젝트>/Library/PackageCache`. 없으면 `식별자:` 로 표시되고 그래도 못 찾은 guid 는 미확인 칸에 남는다.
- 설계 확인: `change_doc.py design --title "<주제>" --out <파일>` 로 빈 양식을 만들고 채운다.

## 칸을 섞지 않는다

| 칸 | 누가 쓰나 | 표시 |
|---|---|---|
| 사실 | 도구 출력·diff. 봇이 고치지 않는다 | `t-fact` 꼬리표 |
| 해설 | 봇이 PR 본문·코드를 읽고 쓴다. 틀릴 수 있다 | `t-note` 꼬리표 |
| 미확인 | 검증하지 않았거나 못 한 것 | `t-warn` 꼬리표 |

- 해설 문장을 사실 칸 안에 넣지 않는다. 사실 표 아래 덧붙일 때는 해설 꼬리표를 단 별도 문단으로.
- 사실 칸의 숫자·이름을 손으로 바꾸지 않는다. 틀렸으면 도구를 고치고 다시 뽑는다.

## 빈 칸을 지어내지 않는다

- 채울 내용이 없으면 `없음 — 이유` 로 쓴다. 예: "녹화 없음 — UI 변경이 없다", "조정 값 없음 — 상수만 바뀌었다".
- 근거 없는 추측으로 칸을 메우지 않는다. 모르면 미확인 칸으로 옮긴다.
- `check` 가 `class="todo"` 와 내용 없는 칸을 실패로 센다.

## 칸 구성(견본과 같다)

개요: 요약 → 먼저 볼 곳 → 구조 전·후 → 클래스 변경 → 코드 변경 비교 → 재사용·신규 → 프리팹 → 동작·증거 → 미확인·위험 → 조정 값 → 결정.

- 코드 비교는 diff2html(나란히, 줄 안 단어 비교) + highlight.js(C#). 실제 줄 번호, 새 파일은 한 열, 긴 줄은 줄바꿈. JS 가 막히면 원본 diff 가 pre 로 보인다. 라이브러리 CSS 는 `templates/change/vendor.css` 에 인라인(아티팩트가 외부 스타일시트를 막음).
- 클래스 칸의 선언 윤곽: 타입마다 바뀐 선언 줄만 +/− 코드로. public·직렬화 필드 → public 메서드 → 나머지(private·상수는 접음). 각 줄은 해당 diff 덩어리로 링크. 직렬화 필드 제거·이름 바뀜(FormerlySerializedAs 없음) 경고.
- 프리팹은 줄 비교 대신 바리언트 사슬, 계층(추가 노드 초록), 값이 바뀐 컴포넌트와 키, 노드별로 붙인 스크립트.
- 이름은 종류별로 강조한다: `code.f` 파일, `code.c` 클래스, `code.m` 함수, `code.v` 변수·값, `code.n` 프리팹 노드.
- 영상은 검증 단계 녹화를 아티팩트 자산으로 올려 `<video>` 로 넣는다. 없으면 "녹화 없음 — 이유".
- 프리팹·씬·셰이더·UI 파일이 바뀐 변경은 녹화가 있어야 한다. 이유 한 줄로는 `check` 를 통과하지 않는다.
- 재사용 표: 새 파일이 이름으로 참조한 기존 타입은 저장소 안 선언 파일이 하나일 때만 사실(선언 파일 표시), 여럿이면 "추정".
- 필드 타입이 바뀐 선언(전·후 같은 이름, 다른 타입)은 "타입 바뀜" 으로 따로 칠하고 클래스 칸에 모은다. 직렬화 필드면 프리팹 참조가 끊길 수 있어 먼저 볼 곳에 올린다.
- 이름이 그 파일의 타입과 같은 선언은 생성자로 보고 타입 색으로 둔다.
- 강조: 바뀐 줄에서 선언된 타입·메서드·필드 이름만 칠한다. 앞뒤 줄·지역 변수·새 파일 본문은 칠하지 않는다.

## 큰 변경은 두 단계까지

- 프리팹·새 타입이 없고 C# 파일 3개 이하면 개요 한 장만 만든다.
- 그 밖에는 개요 + 상세 최대 5장: 코드 구조, 프리팹·씬, 동작·증거, 결정·위험, 파일별 해설(파일 15개 이상). `render` 가 조건대로 장을 고른다.
- 상세 장 아래로 더 나누지 않는다. 개요에는 코드 비교 앞 4덩어리와 계층 앞 40줄만 두고 나머지는 상세 장 링크.

## 게시와 전달

- 기본 경로는 HTML 아티팩트다: `render` 결과를 채워 `check` 를 통과시킨 뒤 `publish_files` 로 올린다. 아티팩트 도구가 없는 세션만 Claude Docs 비공개 문서로 쓴다(`mcp__claude_ai_Claude_Docs__batch`, 지연 목록이면 ToolSearch 로 불러온다): 골격은 `scripts/docs_skeleton.py new --kind change --title <제목>` 출력을 그대로 `batch` 에 넘기고, `render` 결과의 사실 표·결정·위험을 각 pending 절에 채운 뒤 read 결과를 `docs_skeleton.py check --kind change` 로 통과시킨다.
- Artifact 도구가 실린 세션만 HTML 로 올린다. 개요를 페이지로, 상세 장(doctype 포함, render 가 넣음)을 `files` 로 함께 올린다(Artifact publish, `file_path=<폴더>/index.html`, `files={"code.html": ...}`).
- 회사 계정이 아닌 세션의 게시는 `docs-account-guard` 가 거부한다. 거부되면 원본 파일을 두고 코디네이터에게 넘긴다.
- 로컬 경로(`/tmp`·`/private/tmp`)만 주거나 `orca artifacts share` 공개 링크를 쓰지 않는다.
- 링크를 Orca 항목과 PR 본문 맨 위 한 줄(`변경 문서: https://claude.ai/artifact/…`)에 붙인다.
- 수정 뒤에는 같은 문서를 고친다. `render --since <조각.html>` 로 맨 위에 "지난번 이후 바뀐 것" 을 둔다.
- 알림은 Orca 항목으로만. 수정 요청의 원본은 PR 리뷰다.

## 아티팩트 규칙(양식에 이미 들어 있음)

문서 뼈대 태그(doctype·html·head·body) 없음, `<title>` 과 `claude:search` 메타, 밝은·어두운 테마 토큰, 외부 자원은 Google Fonts 와 허용 CDN 만, 넓은 표는 `.wrap`·`.cb-s` 안에서만 옆으로 밀림. 양식: `templates/change/`.
