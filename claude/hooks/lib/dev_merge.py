"""PR ready·병합 기계 조건 판정(12-03 도입, 12-10 항목 522: pr_guard 의 ready·병합 관문은 이 조건만 봄).
모든 저장소에 적용하고, dev_merge_repos.tsv 에 있는 저장소는 CI·AI 리뷰 게이트 필수 + 병합 대상 브랜치를 표의 것으로 제한. 조건은 훅이 gh 로 직접 조회(모델 주장 믿지 않음).
ready: 열린 draft·CI(AI 리뷰 제외) 전부 성공(표 밖 저장소는 검사 없으면 통과)·CHANGES_REQUESTED 0·미해결 스레드 0·충돌 없음.
  AI 리뷰는 draft 에서 돌지 않으므로(claude-code-review.yml if: !draft) ready 조건에 넣지 않음. 병합 단계에서 확인.
  표 저장소 ready 는 추가로 정적 분석 결과(adv_review)·로컬 검증 기록(lrm-verify gate)이 머리 커밋 또는 그 뒤 코드 변경 없는 커밋에 있어야 함(12-10 3단계). 기록은 있는지만 봄.
병합: 위 + 표 저장소는 대상 브랜치 일치 + draft 아님 + AI 리뷰 게이트·리뷰어 전부 성공(게이트 없는 표 밖 저장소는 생략)
  + mergeStateStatus CLEAN + 병합 방식 --merge 만
  + 기능 통합 브랜치면 board-merge-check --epic 범위 통과(역할 글로만 있던 "dev 반영 전 범위 검사"를 강제, 12-03).
조회 실패는 허용 아님. 기다리면 풀리는 거부(검사 진행 중)는 사유에 WAIT 낱말을 넣음."""
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.realpath(__file__))
RULES_FILE = os.path.join(HERE, "dev_merge_repos.tsv")
GH_TIMEOUT = 20
OK = {"SUCCESS", "NEUTRAL", "SKIPPED"}
PENDING = {"", "PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "EXPECTED"}  # 결론 전(statusCheckRollup 의 빈 conclusion 포함)
AI_GATE = re.compile(r"^AI Review Gate \((\d+)/(\d+)\)$")
AI_PART = re.compile(r"^(Review / |Publish reviews|Close gate check|AI Review Gate)")
BAD_FLAGS = {"--squash", "-s", "--rebase", "-r", "--admin", "--auto", "--disable-auto"}
THREADS_Q = ("query($o:String!,$n:String!,$p:Int!,$c:String){repository(owner:$o,name:$n){pullRequest(number:$p){"
             "reviewThreads(first:100,after:$c){pageInfo{hasNextPage endCursor} nodes{isResolved}}}}}")
THREAD_PAGES = 20  # 2,000개까지. 넘으면 조회 실패로 봄
DOC_ONLY = re.compile(r"(\.(md|txt|png|jpe?g|gif|svg|puml)$|^docs/)")  # 이것만 바뀐 커밋은 정적 분석·로컬 검증 기록을 이어 씀
WAIT = "진행 중"  # 기다리면 풀리는 거부의 표시(deny_hint·hook_stats 가 이 낱말로 가름)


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
                   "state,isDraft,baseRefName,headRefName,headRefOid,mergeable,mergeStateStatus,statusCheckRollup,latestReviews"])
        info["unresolved"] = unresolved(repo, num)
        return info
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def unresolved(repo, num):
    """미해결 리뷰 스레드 수. 100개씩 페이지를 넘겨 다 셈"""
    o, n = repo.split("/", 1)
    count, cursor = 0, None
    for _ in range(THREAD_PAGES):
        args = ["api", "graphql", "-f", f"query={THREADS_Q}", "-F", f"o={o}", "-F", f"n={n}", "-F", f"p={num}"]
        if cursor:
            args += ["-f", f"c={cursor}"]
        t = gh(args)["data"]["repository"]["pullRequest"]["reviewThreads"]
        count += sum(1 for x in t["nodes"] if not x.get("isResolved"))
        page = t.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            return count
        cursor = page.get("endCursor")
    raise ValueError("리뷰 스레드가 너무 많음")


def name_of(c):
    return c.get("name") or c.get("context") or ""


def concl(c):
    return (c.get("conclusion") or c.get("state") or "").upper()


RUN_ID = re.compile(r"/actions/runs/(\d+)")


def run_key(c):
    """실행 순서 키: (Actions 실행 ID, 완료 시각). 실행 ID 는 만든 순서라 옛 실행을 다시 돌려도 앞에 남음.
    진행 중(결론 전·gh 가 주는 0001- 완료 시각)은 같은 실행 안에서 가장 뒤"""
    m = RUN_ID.search(c.get("detailsUrl") or "")
    t = c.get("completedAt") or ""
    if concl(c) in PENDING or not t or t.startswith("0001-"):
        t = "~"
    return int(m.group(1)) if m else 0, t


def ai_roll(info):
    """AI 리뷰 검사는 같은 워크플로·같은 이름(게이트는 (n/m) 뗀 이름)의 가장 최근 실행 하나만 봄. 그 밖 검사는 그대로.
    허용 범위: draft 때 실패한 옛 AI 리뷰 실행(다시 돌려도 draft 이벤트로 또 실패)이 더 새 실행으로 덮인 경우만 풀림.
    SKIPPED·NEUTRAL 새 실행은 옛 결론을 덮지 않음. CI 검사 실패는 실행이 여럿이어도 하나라도 실패면 거부(변경 전과 같음).
    완료 시각이 아니라 실행 ID 우선인 까닭: 옛 실행 재실행은 성공 실행보다 늦게 끝남(LoveRevolutionMaker #1760).
    한계: 옛 실행을 재실행해 생긴 실패도 덮임. draft 재실행과 구분할 값이 statusCheckRollup 에 없어 받아들임"""
    keep, last = [], {}
    for c in info.get("statusCheckRollup") or []:
        # 실행 ID 없는 항목(커밋 상태·외부 check run)은 순서를 믿을 수 없어 덮기 대상에서 뺌 — 하나라도 실패면 거부(변경 전과 같음)
        if not AI_PART.match(name_of(c)) or not RUN_ID.search(c.get("detailsUrl") or ""):
            keep.append(c)
            continue
        k = (c.get("workflowName") or "", "AI Review Gate" if AI_GATE.match(name_of(c)) else name_of(c))
        if concl(c) in {"SKIPPED", "NEUTRAL"} and k in last:
            continue
        if k not in last or run_key(c) >= run_key(last[k]) or concl(last[k]) in {"SKIPPED", "NEUTRAL"}:
            last[k] = c
    return keep + list(last.values())


def common(repo, num, info):
    """ready·병합 공통 조건. 통과면 ''"""
    if not info:
        return "PR 정보 조회 실패"
    if info.get("state") != "OPEN":
        return "열린 PR 아님"
    checks = [c for c in info.get("statusCheckRollup") or [] if not AI_PART.match(name_of(c))]
    # 표(dev_merge_repos.tsv) 저장소는 CI 가 있어야 함. 표 밖 저장소(CI 없는 개인·외부 저장소)는 있는 검사만 봄(12-10 반론 검토)
    if not checks and covers(repo):
        return "CI 검사 없음"
    failed = [name_of(c) for c in checks if concl(c) not in OK | PENDING]
    if failed:
        return f"CI 실패: {', '.join(failed[:3])}"
    pending = [name_of(c) for c in checks if concl(c) in PENDING]
    if pending:
        return f"CI {WAIT}: {', '.join(pending[:3])} — gh pr checks {num} -R {repo} --watch 로 끝날 때까지 기다린 뒤 한 번만 다시 실행"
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


def ai_why(repo, info):
    """AI 리뷰 조건. 통과면 ''. 게이트가 없으면 표 저장소만 거부(표 밖은 AI 리뷰를 안 돌리는 저장소)"""
    roll = ai_roll(info)
    gates = [c for c in roll if AI_GATE.match(name_of(c))]
    if not gates:
        return "AI 리뷰 게이트 없음" if covers(repo) else ""
    if any(concl(c) in PENDING for c in gates):
        return f"AI 리뷰 {WAIT}"
    return "" if ai_passed(info) else "AI 리뷰 전부 통과 아님"


def ai_passed(info):
    """AI 리뷰 게이트 N/N 성공 + 리뷰어 전부 성공. 실패·진행 중이 하나라도 있으면 아님"""
    roll = ai_roll(info)
    gates = [c for c in roll if AI_GATE.match(name_of(c))]
    if not gates or any(concl(c) != "SUCCESS" for c in gates):
        return False
    m = AI_GATE.match(name_of(gates[-1]))
    if m.group(1) != m.group(2) or m.group(2) == "0":
        return False
    parts = [c for c in roll if name_of(c).startswith("Review / ") and concl(c) != "SKIPPED"]
    return bool(parts) and all(concl(c) == "SUCCESS" for c in parts)


def hub_dir():
    return os.environ.get("LRM_HUB_DIR") or os.path.join(os.path.expanduser("~"), ".config", "lrm-hubs")


def adv_shas(num):
    """정적 분석 결과가 있는 커밋(12자). 결과 파일 이름 PR-<번호>-<커밋>-adv.md"""
    d = os.path.join(hub_dir(), "ci-review")
    pre = f"PR-{num}-"
    try:
        names = sorted(os.listdir(d), key=lambda f: -os.path.getmtime(os.path.join(d, f)))
    except OSError:
        return []
    return [f[len(pre):-7] for f in names if f.startswith(pre) and f.endswith("-adv.md")]


def verify_shas():
    """로컬 검증 기록이 있는 커밋(12자). lrm-verify gate 가 <허브>/local-verify/<커밋>.json 에 남김"""
    d = os.path.join(hub_dir(), "local-verify")
    try:
        names = sorted(os.listdir(d), key=lambda f: -os.path.getmtime(os.path.join(d, f)))
    except OSError:
        return []
    return [f[:-5] for f in names if f.endswith(".json")]


def code_changed(repo, old, head):
    """old..head 에 문서·그림 밖 파일 변경이 있나. 조회 실패는 변경 있음으로 봄"""
    try:
        files = gh(["api", f"repos/{repo}/compare/{old}...{head}", "--jq", "[.files[].filename]"])
    except (OSError, ValueError, subprocess.SubprocessError):
        return True
    return any(not DOC_ONLY.search(f) for f in files)


def has_record(repo, shas, head):
    """머리 커밋 기록, 아니면 최근 기록 3개 중 머리까지 코드 변경 없는 것"""
    if head[:12] in shas:
        return True
    return any(code_changed(repo, s, head) is False for s in shas[:3])


def evidence_why(repo, num, info):
    """표 저장소 ready 증거(정적 분석·로컬 검증). 통과면 ''. 거부 글에 돌릴 명령을 붙임"""
    if not covers(repo):
        return ""
    head = info.get("headRefOid") or ""
    miss = []
    if not head or not has_record(repo, adv_shas(num), head):
        miss.append(f"정적 분석 기록 없음 — python3 ~/.config/lrm-hubs/adv_review.py --pr {num} --head {head or '<머리 커밋>'} --force")
    if not head or not has_record(repo, verify_shas(), head):
        miss.append("로컬 검증 기록 없음 — PR 브랜치 작업 공간에서 lrm-verify gate --base origin/dev")
    return " · ".join(miss)


def why_not_ready(repo, num, info=None):
    info = info if info is not None else fetch(repo, num)
    why = common(repo, num, info)
    if why:
        return why
    if not info.get("isDraft"):
        return "draft 아님"
    return evidence_why(repo, num, info)


def why_not_merge(repo, num, flags, info=None):
    """병합 허용이면 ''. flags 는 gh pr merge 의 옵션"""
    if "--merge" not in flags and "-m" not in flags:
        return "병합 방식은 --merge 만(저장소 규칙)"
    used = sorted(set(flags) & BAD_FLAGS)
    if used:
        return f"허용 안 되는 옵션: {' '.join(used)}"
    info = info if info is not None else fetch(repo, num)
    why = common(repo, num, info)
    if why:
        return why
    # 대상 브랜치 제한은 병합에만(ready 는 검토 시작이라 대상과 무관). 표 저장소의 dev 밖 대상(release/* 등)은 오너가 직접 병합
    if covers(repo) and (repo.lower(), info.get("baseRefName")) not in rules():
        return f"{info.get('baseRefName')} 대상 병합은 오너가 직접(에이전트 병합 대상 아님)"
    if info.get("isDraft"):
        return "draft PR"
    why = ai_why(repo, info)
    if why:
        return why
    if info.get("mergeStateStatus") == "UNKNOWN":  # GitHub 가 병합 가능 여부를 계산하는 중
        return f"병합 상태 계산 {WAIT} — 잠시 뒤 한 번만 다시 실행"
    if info.get("mergeStateStatus") != "CLEAN":
        return f"병합 상태 CLEAN 아님({info.get('mergeStateStatus')})"
    return scope_why(info)
