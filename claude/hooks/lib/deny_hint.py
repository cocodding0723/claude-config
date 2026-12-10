#!/usr/bin/env python3
"""훅 거부 사유에 사유 코드와 '대신 이렇게' 명령을 붙임(deny-hint.sh 가 부름).

왜: 같은 거부가 세션마다 반복됨(11월 7일간 582건). 막기만 하고 갈 길을 안 알려 주면 모델이 우회·재시도를 되풀이함.
입력: stdin 감싼 훅의 출력(JSON 한 줄 또는 빈 값). 인자: 세션 id(없으면 반복 판정 안 함).
출력: deny 면 사유 앞에 '[코드]', 뒤에 '대신: …'. 같은 세션에서 같은 코드 2회째부터는 짧은 안내만. STOP_AFTER 횟수째면 continue:false 로 멈춤. 그 밖은 원문 그대로.
상태: <CLAUDE_HOOKS_STATE>/sessions/<세션>.denies (코드별 횟수, 7일 지나면 common.sh prune_state 가 지움)
"""
import json
import os
import re
import sys

# (코드, 사유 원문 패턴, 대신 할 일). 코드는 hook_stats 가 묶는 키라 바꾸지 않음. 위에서부터 첫 일치
HINTS = (
    ("find-wide", r"검색 대상 .* 루트 전체",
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
    # 12-10 항목 522: pr_guard 의 ready·병합 조건 미충족 글. 진행 중(기다리면 풀림)을 먼저 가름
    ("pr-wait", r"(ready|병합) 조건 미충족: .*진행 중",
     "gh pr checks <번호> -R <저장소> --watch 로 끝날 때까지 기다린 뒤 한 번만 다시 실행 · 기다리는 동안 다른 일"),
    ("pr-session", r"병합은 오너 승인을 직접 들은 봇·메인 세션이",
     "병합을 다시 시도하지 말 것 · ready 까지 만들고 PR 링크·검증 결과를 코디네이터에게 보고"),
    ("pr-merge", r"병합 조건 미충족",
     "사유의 조건을 고친 뒤(지적 답변·충돌 해소·CI 수정) 다시 실행 · 오너가 직접이라고 적힌 대상은 오너에게 병합 요청"),
    ("pr-evidence", r"ready 조건 미충족: .*(정적 분석|로컬 검증) 기록 없음",
     "사유에 적힌 명령(adv_review.py --pr <번호> --head <커밋> · lrm-verify gate --base origin/dev)을 돌려 기록을 남긴 뒤 한 번만 다시 실행"),
    ("pr-ready", r"ready 조건 미충족",
     "사유의 조건을 고친 뒤(지적 답변·충돌 해소·CI 수정) 다시 실행"),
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
    ("unity-direct", r"^unity-run 없이 Unity",
     "~/.config/lrm-hubs/unity-run --name '<허브>:<작업>' -- <Unity 명령> (사용법: unity-run --help)"),
)
# 같은 세션에서 이 횟수째 거부면 도구 호출을 멈추게 함(continue:false). 승인은 세션 안에서 못 얻으므로 다음 항목으로 넘어가며 같은 거부를 쌓지 않게.
# 12-04 기준 approval 거부 7일 66회 중 50회가 하위 에이전트 3개가 Jira 티켓을 하나씩 바꿔 가며 되풀이한 것
STOP_AFTER = {"approval": 3}
CODE_PREFIX = re.compile(r"^\[[a-z0-9-]+\] ")


def classify(reason: str):
    for code, pat, hint in HINTS:
        if re.search(pat, reason):
            return code, hint
    return None, None


def _path(session: str) -> str:
    d = os.path.join(os.environ.get("CLAUDE_HOOKS_STATE") or os.path.expanduser("~/.claude/hooks/state"), "sessions")
    return os.path.join(d, f"{session}.denies")


def bump(session: str, code: str) -> int:
    """이번 거부까지 센 횟수. 상태를 못 쓰면 1(첫 안내)"""
    if not session or not re.fullmatch(r"[\w.-]+", session):
        return 1
    path = _path(session)
    d = os.path.dirname(path)
    counts = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                k, _, v = ln.rstrip("\n").partition("\t")
                if v.isdigit():
                    counts[k] = int(v)
    except OSError:
        pass
    counts[code] = counts.get(code, 0) + 1
    try:
        os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(f"{k}\t{v}\n" for k, v in counts.items())
    except OSError:
        return 1
    return counts[code]


def rewrite(reason: str, session: str):
    """(고친 사유, 멈춤 여부)"""
    if CODE_PREFIX.match(reason):
        return reason, False
    code, hint = classify(reason)
    if not code:
        return reason, False
    # PR 관문 거부는 (저장소·PR·사유) 단위로 셈: 사유 원문에 저장소#번호와 사유가 들어 있음.
    # 다른 PR·다른 사유를 "같은 거부 n회째" 로 묶어 처음 보는 거부의 원인을 가리던 문제(#1794, 12-11)
    key = f"{code}:{' '.join(reason.split())}" if code.startswith("pr-") else code
    n = bump(session, key)
    if n >= 2:
        return f"[{code}] 같은 거부 {n}회째 — 같은 명령을 고쳐 다시 시도하지 말 것. 대신: {hint}", n >= STOP_AFTER.get(code, 0) > 0
    return f"[{code}] {reason} — 대신: {hint}", False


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
    out["permissionDecisionReason"], stop = rewrite(str(out.get("permissionDecisionReason") or ""), session)
    if stop:
        d["continue"] = False
        d["stopReason"] = f"승인 필요한 거부 반복으로 멈춤. {out['permissionDecisionReason']}"
    print(json.dumps(d, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
