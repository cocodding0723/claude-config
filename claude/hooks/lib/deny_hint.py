#!/usr/bin/env python3
"""훅 거부 사유에 사유 코드와 '대신 이렇게' 명령을 붙임(deny-hint.sh 가 부름).

왜: 같은 거부가 세션마다 반복됨(11월 7일간 582건). 막기만 하고 갈 길을 안 알려 주면 모델이 우회·재시도를 되풀이함.
입력: stdin 감싼 훅의 출력(JSON 한 줄 또는 빈 값). 
출력: deny 면 사유 앞에 '[코드]', 뒤에 '대신: …'. 그 밖은 원문 그대로.
"""
import json
import re
import sys

# (코드, 사유 원문 패턴, 대신 할 일). 코드는 hook_stats 가 묶는 키라 바꾸지 않음. 위에서부터 첫 일치
HINTS = (
    ("find-wide", r"검색 대상 .* 루트·홈 전체",
     "폴더를 지정 — rg --files ~/orca/workspaces/<저장소> | rg <이름> · 이름만 찾으면 mdfind -name <이름> · 저장소 안이면 git ls-files | rg <이름>"),
    ("write-opaque", r"쓰기 대상을 해석할 수 없음",
     "파일 내용은 Write 도구로 쓰고(heredoc·python -c 로 파일 쓰기 금지), 임시 스크립트는 scratchpad 에 Write 한 뒤 ~/.config/lrm-hubs/test-box <스크립트> 로 실행"),
    ("worktree-add", r"작업 공간을 직접 만들지 않음",
     "skills/orca-hub-create/scripts/create_worker_ws.sh --help 로 인자 확인 뒤 실행 · Orca 밖 저장소는 사용자에게 git worktree add 를 요청"),
    ("bot-token", r"봇 토큰 파일",
     "존재만 test -f ~/.config/lrm-hubs/slack-bot.env 로 확인 · 보낼 글은 hub_report.py add --hub <허브> --task <작업> --text '<글>'"),
    ("main-game-edit", r"메인은 (게임 저장소|쓰기 도구|워커를 직접)",
     "사용자에게 '목표 + 확인 방법' 한 줄을 넘겨 코디네이터 허브에 맡김"),
    ("stash-drop", r"git stash drop/clear",
     "임시 보관은 WIP 커밋(git commit -m wip)으로 · stash 정리는 사용자에게 요청"),
    ("direct-merge", r"통합 브랜치.*board-merge",
     "board-merge <카드> <작업자> --repo <통합 작업 공간> (사용법: board-merge --help)"),
    ("pr-merge", r"PR 병합은 사용자 승인",
     "사용자에게 병합 요청(PR 번호·검증 결과 한 줄) · 카드 병합은 board-merge"),
    ("approval", r"사용자 승인 뒤에만",
     "무엇을·왜 한 줄로 결정 카드(decide)에 올려 승인받은 뒤 다시 실행"),
    ("night", r"^야간 모드",
     "이 일은 건너뛰고 확인 없이 할 수 있는 다음 일로 · 같은 명령 재시도 금지"),
    ("epic-scope", r"다른 에픽 카드|자기 에픽 아래에만",
     "자기 에픽 카드만 수정·생성 · 다른 에픽 일은 코디네이터에게 보고"),
    ("local-gate", r"로컬 게이트 우회 금지",
     "Tools/ci/local-gate.sh 실행 → 실패 원인 수정 → 일반 git push"),
    ("tree-revert", r"작업 트리 전체 되돌리기",
     "git restore <파일> 처럼 파일을 지정"),
    ("branch-force-delete", r"git branch -D",
     "git branch -d <브랜치>(병합된 것만) · 미병합 브랜치 삭제는 사용자에게"),
    ("reset-hard", r"git reset --hard",
     "되돌릴 파일만 git restore <파일> · 전체 초기화는 사용자에게"),
)
CODE_PREFIX = re.compile(r"^\[[a-z0-9-]+\] ")


def classify(reason: str):
    for code, pat, hint in HINTS:
        if re.search(pat, reason):
            return code, hint
    return None, None


def rewrite(reason: str, session: str) -> str:
    if CODE_PREFIX.match(reason):
        return reason
    code, hint = classify(reason)
    if not code:
        return reason
    return f"[{code}] {reason} — 대신: {hint}"


def main() -> int:
    raw = sys.stdin.read()
    session = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        d = json.loads(raw) if raw.strip() else None
        out = d["hookSpecificOutput"] if isinstance(d, dict) else None
    except (ValueError, KeyError, TypeError):
        out = None
    if not isinstance(out, dict) or out.get("permissionDecision") != "deny":
        sys.stdout.write(raw)
        return 0
    out["permissionDecisionReason"] = rewrite(str(out.get("permissionDecisionReason") or ""), session)
    print(json.dumps(d, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
