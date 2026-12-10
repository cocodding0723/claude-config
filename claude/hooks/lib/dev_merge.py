"""PR ready·병합 기계 조건 판정(12-03 도입, 12-10 항목 522: pr_guard 의 ready·병합 관문은 이 조건만 봄).
모든 저장소에 적용하고, dev_merge_repos.tsv 에 있는 저장소는 대상 브랜치를 표의 것으로 제한. 조건은 훅이 gh 로 직접 조회(모델 주장 믿지 않음).
ready: 열린 draft·대상 브랜치 일치·CI(AI 리뷰 제외) 전부 성공·CHANGES_REQUESTED 0·미해결 스레드 0·충돌 없음.
  AI 리뷰는 draft 에서 돌지 않으므로(claude-code-review.yml if: !draft) ready 조건에 넣지 않음. 병합 단계에서 확인.
병합: 위 + draft 아님 + AI 리뷰 게이트·리뷰어 전부 성공 + mergeStateStatus CLEAN + 병합 방식 --merge 만
  + 기능 통합 브랜치면 board-merge-check --epic 범위 통과(역할 글로만 있던 "dev 반영 전 범위 검사"를 강제, 12-03).
조회 실패는 허용 아님(호출자가 기존 거부·카드 길로 감)."""
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.realpath(__file__))
RULES_FILE = os.path.join(HERE, "dev_merge_repos.tsv")
GH_TIMEOUT = 20
OK = {"SUCCESS", "NEUTRAL", "SKIPPED"}
AI_GATE = re.compile(r"^AI Review Gate \((\d+)/(\d+)\)$")
AI_PART = re.compile(r"^(Review / |Publish reviews|Close gate check|AI Review Gate)")
BAD_FLAGS = {"--squash", "-s", "--rebase", "-r", "--admin", "--auto", "--disable-auto"}
THREADS_Q = ("query($o:String!,$n:String!,$p:Int!){repository(owner:$o,name:$n){pullRequest(number:$p){"
             "reviewThreads(first:100){totalCount nodes{isResolved}}}}}")


def rules(path=RULES_FILE):
    """{(저장소 소문자, 대상 브랜치)}. 읽기 실패는 빈 집합"""
    try:
        with open(path, encoding="utf-8") as f:
            rows = [l.split() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return set()
    return {(r[0].lower(), r[1]) for r in rows if len(r) >= 2}


def covers(repo):
    """이 저장소에 자동 병합 규칙이 있는지(대상 브랜치는 PR 조회 뒤 확인)"""
    return any(r == (repo or "").lower() for r, _ in rules())


def gh(args):
    p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=GH_TIMEOUT)
    if p.returncode != 0:
        raise OSError(p.stderr.strip()[:200] or "gh 실패")
    return json.loads(p.stdout)


def fetch(repo, num):
    """PR 상태 + 미해결 스레드 수. 실패는 None"""
    try:
        info = gh(["pr", "view", str(num), "-R", repo, "--json",
                   "state,isDraft,baseRefName,headRefName,mergeable,mergeStateStatus,statusCheckRollup,latestReviews"])
        o, n = repo.split("/", 1)
        t = gh(["api", "graphql", "-f", f"query={THREADS_Q}", "-F", f"o={o}", "-F", f"n={n}", "-F", f"p={num}"])
        nodes = t["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        info["unresolved"] = sum(1 for x in nodes if not x.get("isResolved"))
        return info
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def name_of(c):
    return c.get("name") or c.get("context") or ""


def concl(c):
    return (c.get("conclusion") or c.get("state") or "").upper()


def common(repo, info):
    """ready·병합 공통 조건. 통과면 ''"""
    if not info:
        return "PR 정보 조회 실패"
    if info.get("state") != "OPEN":
        return "열린 PR 아님"
    # 12-10 항목 522: 관문은 모든 저장소에 적용. 표에 있는 저장소만 대상 브랜치를 표의 것으로 제한
    if covers(repo) and (repo.lower(), info.get("baseRefName")) not in rules():
        return f"병합 대상 브랜치 아님(대상: {info.get('baseRefName')})"
    checks = [c for c in info.get("statusCheckRollup") or [] if not AI_PART.match(name_of(c))]
    if not checks:
        return "CI 검사 없음"
    bad = [name_of(c) for c in checks if concl(c) not in OK]
    if bad:
        return f"CI 미통과·진행 중: {', '.join(bad[:3])}"
    if any(r.get("state") == "CHANGES_REQUESTED" for r in info.get("latestReviews") or []):
        return "변경 요청 리뷰 남음"
    if info.get("unresolved", 1):
        return f"미해결 리뷰 스레드 {info.get('unresolved')}개"
    if info.get("mergeable") == "CONFLICTING":
        return "충돌 있음"
    return ""


def feature_epic(branch):
    """열린 기능 epic 중 label branch:<branch> 인 것 → (epic id, repo label 값). 없거나 조회 실패는 None"""
    board = os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board")
    try:
        p = subprocess.run(["bd", "list", "--type", "epic", "--limit", "0", "--json"], cwd=board,
                           capture_output=True, text=True, timeout=GH_TIMEOUT)
        epics = json.loads(p.stdout) if p.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    for e in epics:
        labels = e.get("labels") or []
        if e.get("status") != "closed" and f"branch:{branch}" in labels:
            repo = next((l[5:] for l in labels if l.startswith("repo:")), "")
            return e.get("id"), repo
    return None


def scope_why(info):
    """기능 통합 브랜치 PR 이면 카드 범위 검사. 통과·해당 없음이면 ''"""
    head = info.get("headRefName") or ""
    found = feature_epic(head) if head else None
    if not found:
        return ""
    epic, repo = found
    check = os.environ.get("BOARD_MERGE_CHECK") or os.path.expanduser("~/orca/board/bin/board-merge-check")
    args = [check, "--epic", epic, f"origin/{head}", "--base", f"origin/{info.get('baseRefName')}"]
    if repo:
        args += ["--repo", os.path.expanduser(repo)]
    try:
        rc = subprocess.run(args, capture_output=True, text=True, timeout=60).returncode
    except (OSError, subprocess.SubprocessError):
        rc = 3
    if rc == 0:
        return ""
    if rc == 4:
        return f"카드 범위 밖 파일 있음(board-merge-check --epic {epic})"
    return f"범위 검사 실패(board-merge-check 종료 {rc}) — 직접 실행해 원인 확인"


def ai_passed(info):
    """AI 리뷰 게이트 N/N 성공 + 리뷰어 전부 성공. 실패·진행 중이 하나라도 있으면 아님"""
    roll = info.get("statusCheckRollup") or []
    gates = [c for c in roll if AI_GATE.match(name_of(c))]
    if not gates or any(concl(c) != "SUCCESS" for c in gates):
        return False
    m = AI_GATE.match(name_of(gates[-1]))
    if m.group(1) != m.group(2) or m.group(2) == "0":
        return False
    parts = [c for c in roll if name_of(c).startswith("Review / ") and concl(c) != "SKIPPED"]
    return bool(parts) and all(concl(c) == "SUCCESS" for c in parts)


def why_not_ready(repo, num, info=None):
    info = info if info is not None else fetch(repo, num)
    why = common(repo, info)
    if why:
        return why
    return "" if info.get("isDraft") else "draft 아님"


def why_not_merge(repo, num, flags, info=None):
    """병합 허용이면 ''. flags 는 gh pr merge 의 옵션"""
    if "--merge" not in flags and "-m" not in flags:
        return "병합 방식은 --merge 만(저장소 규칙)"
    used = sorted(set(flags) & BAD_FLAGS)
    if used:
        return f"허용 안 되는 옵션: {' '.join(used)}"
    info = info if info is not None else fetch(repo, num)
    why = common(repo, info)
    if why:
        return why
    if info.get("isDraft"):
        return "draft PR"
    if not ai_passed(info):
        return "AI 리뷰 전부 통과 아님"
    if info.get("mergeStateStatus") != "CLEAN":
        return f"병합 상태 CLEAN 아님({info.get('mergeStateStatus')})"
    return scope_why(info)
