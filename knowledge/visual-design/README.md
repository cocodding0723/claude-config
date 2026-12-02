# 비주얼 디자인

상태: 골격. vfx-library(`~/orca/vfx-library`) 방식을 따른다: 원본 파일 + MANIFEST + 이유 한 줄 + 태그.

- `refs/` — 레퍼런스 이미지 원본. 파일만 두고 설명은 MANIFEST 에.
- `MANIFEST.tsv` — 파일·출처·이유 한 줄·태그·추가일. 태그 예: `ui`·`color`·`motion`·`font`·`avoid`.
- `principles.md` — 확정된 방향. 피드백이 같은 지적 2회 이상이면 후보로 올라오고, 사용자 확인 뒤 여기로 옮긴다.
- `feedback.tsv` — 사용자 디자인 피드백 원문 기록. `design-feedback add` 로만 쓴다.

참고: 연출 시간·Ease 기준은 `motion-design` 스킬, UI 미감 기준은 `frontend-design` 스킬.
