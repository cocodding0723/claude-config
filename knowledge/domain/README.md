# 게임 도메인

상태: 골격. 용어·규칙을 한 줄씩 쌓고 근거(기획서·시트·메모리 이름)를 같이 적는다.

| 용어 | 뜻 | 근거 |
|---|---|---|
| 잠긴 칸 | 패스에서 구매로 열리는 칸. "판매 칸" 이라 부르지 않는다 | 메모리 `pass-term-locked-cell` |
| 스토리 ID | 챕터 `main.ch1`, 스테이지 `main.ch1.2`, 사이드 `main.ch1.2-1` | 메모리 `story-stage-id-string` |
| 오토마 | 경쟁 상대 AI. 추가되며 체크포인트 기능은 기획상 제거 | 메모리 `checkpoint-removed-with-automa` |
