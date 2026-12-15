# 이름·매직 값·주석·개행

상태: 초안 — 사용자 검토 필요. 상세 기준은 `pretty-code` 스킬(`~/.claude/skills/pretty-code/SKILL.md`)이 정본이다. Codex 는 스킬을 못 읽으므로 핵심만 여기 둔다.

- 클래스: 역할이 드러나게. 동작은 `-er/-or`, 관례 접미사(`Rule`·`Policy`·`Config`·`State`·`Format`)는 허용. `Util`·`Helper`·`Logic` 금지.
- 매직 값: 기획 값은 설정 객체·시트로. 시트 키 목록 코드젠은 상수 배열이 아니라 `enum`.
- 주석: 기본 없음. 코드로 안 드러나는 외부 제약 한 줄만 남긴다. 문체는 명사형(`~함`).
- 개행: `if`·`for` 한 줄이어도 중괄호, 블록 사이 빈 줄(`csharp-readable-layout`).
- 테스트 이름: 한글.
- `.cs.meta` 2줄 형식은 Unity 6000.3 기본이라 고치지 않는다.
