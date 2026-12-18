"""gh 명령 해석 + PR 규칙 판정(pr-draft-guard.sh 가 부름). 인자: 시작 cwd. stdin: 원본 명령.
ready·병합(12-10 항목 522): 승인 카드·장부·문장 대조 없이 기계 조건(dev_merge)만 봄. API·GraphQL 병합은 거부(gh pr merge 로).
규칙: 새 PR 은 draft 로만(11-13 D-PRDRAFT) + 생성 자체도 사용자 승인 뒤에만(11-16). 승인 = Orca 하위 작업 공간의 자기 브랜치(11-17, workspace_pr)
·D-PR<해시> 카드·계획 기록·계획 승인된 기능의 통합 브랜치(11-20, feature_plan)·터미널 승인·메인 대화의 사용자 직접 지시(11-17, 인자 2·3 = 훅 입력 transcript_path·session_id).
출력: 판정 있으면 hook JSON 한 줄(deny|ask), 통과면 빈 출력. 따옴표 안·heredoc 본문의 글자는 명령이 아니라 무시하되
bash -c·eval 문자열은 다시 해석함. 판정 불가(PR 번호·저장소 해석 실패, 기록 읽기 실패)는 deny 가 아니라 ask."""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import push_targets as pt  # noqa: E402  따옴표·heredoc·cd 해석 재사용
import plan_approval as pa  # noqa: E402
import prompt_approval as ua  # noqa: E402  메인 대화의 사용자 직접 지시
import workspace_pr as ws  # noqa: E402  Orca 하위 작업 공간 상시 허용
import shot_check  # noqa: E402
import feature_plan as fp  # noqa: E402  기능의 계획 승인(작업판)
import approval_request as areq  # noqa: E402  거부 → 봇 항목 승인 질문(12-03)
import dev_merge  # noqa: E402  ready·병합 기계 조건(12-10 항목 522)
import owner_gate  # noqa: E402  보고 문서 → 오너 승인 순서(12-16 항목 776)
import ticket_rule  # noqa: E402  jira 저장소 PR 의 티켓 키(오너 12-17)

HOME = os.path.expanduser("~")
EV = {}  # 훅 입력의 세션 정보(transcript_path·session_id). main() 이 채움
VALUE_WRAPPERS = {"timeout", "xargs", "nice"}  # 옵션·시간 값 뒤에 명령이 오는 실행기
WRAPPERS = {"env", "command", "nohup", "time", "exec", "builtin"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"}
SHELLS = {"bash", "sh", "zsh", "dash"}
CREATE_REASON = "새 PR 은 draft 로만(사용자 11-13 D-PRDRAFT). --draft 를 붙여 다시 실행"
READY_REASON = "{pr} ready 조건 미충족: {why}. 조건을 채운 뒤 다시 실행"
UNKNOWN_REASON = "{pr} 조건 판정 불가: PR 정보 조회 실패(gh 3번 시도) — gh 인증·네트워크 확인 뒤 사람이 조건을 보고 판단"
MERGE_REASON = "{pr} 병합 조건 미충족: {why}. 조건(전체 검사 성공·AI 리뷰 N/N·충돌 없음·미해결 지적 0·변경 문서 링크, --merge)을 채운 뒤 다시 실행"
API_MERGE_REASON = "API·GraphQL 병합은 조건 검사를 거치지 않음 — gh pr merge <번호> -R <저장소> --merge 로 실행"
# 오너 12-10 항목 522: 병합은 오너 승인을 직접 들은 봇·메인 세션만. 작업자·코디네이터·허브 세션은 거부
SESSION_REASON = "Ready 까지 만들고 보고한다. 병합은 오너 승인을 직접 들은 봇·메인 세션이 한다"
MERGE_NOTE = "병합 뒤 정리 훅(merge-cleanup)이 --body 의 승인 인용 줄을 {repo}#{num} 댓글로 옮김(주간 통계가 셈)"
# 오너 승인 원문은 병합 명령이 직접 싣고 훅은 항목 오너 댓글에 글자 그대로 있는지만 봄(추측 없음, 12-10 항목 555)
# 같은 세션 오너 발화로 확인되면 항목 번호는 생략 가능(12-10 항목 555 오너 "같은 세션이면 시간 제한 없음")
QUOTE_RE = re.compile(r'승인 인용: "(.+?)"(?: \(항목 (\d+)\))?')
QUOTE_EXAMPLE = "gh pr merge {num} -R {repo} --merge --body '승인 인용: \"<오너 원문 그대로>\" (항목 <번호>)'"
QUOTE_REASON = "병합 명령에 오너 승인 원문 없음 — 오너가 Orca 항목에 남긴 승인 문장을 그대로 넣어 다시 실행: " + QUOTE_EXAMPLE
QUOTE_OTHER_PR = "인용 \"{quote}\" 은 다른 PR 번호를 적은 승인 — #{num} 병합 승인 원문으로 다시 실행: " + QUOTE_EXAMPLE
QUOTE_MISMATCH = ("이 세션 오너 발화에도 항목 {item} 의 오너 댓글에도 \"{quote}\" 문장이 없음 — 이 세션에서 오너가 한 말 한 줄 "
                  "또는 항목 오너 댓글을 한 글자도 바꾸지 말고 옮겨 다시 실행: " + QUOTE_EXAMPLE)
LITERAL_REASON = "저장소·PR 번호에 변수($)가 있음 — 저장소를 글자 그대로 써서 gh pr merge <번호> -R <owner/repo> --merge 로 다시 실행"
API_MERGE = re.compile(r"/pulls/[^/\s]+/merge/?$")
GRAPHQL_MERGE = re.compile(r"\b(mergePullRequest|enablePullRequestAutoMerge)\b")
BOOL_SHORT = re.compile(r"^-[fwed]*d[fwed]*$")  # -d 단독·불리언 짧은 옵션 묶음
PR_URL = re.compile(r"^https?://[^/]+/([\w.\-]+/[\w.\-]+)/pull/(\d+)")
API_PULL = re.compile(r"repos/([\w.\-]+/[\w.\-]+)/pulls(?:/(\d+))?/?$")
REPO_RE = re.compile(r"[\w.\-]+/[\w.\-]+")
PR_PREFIX = "D-PR"
API_CREATE_REASON = "gh api 로 새 PR 생성 — 승인 기록을 확인할 수 없음. gh pr create --draft 로 다시 실행(D-PR 승인 검사)하거나 사용자 승인 확인"
CREATE_APPROVAL_REASON = ("새 PR 생성은 사용자 승인 뒤에만(사용자 11-16) — [{repo} {branch}]. Orca 하위 작업 공간(부모 있음)에서 그 공간의 "
                          "작업 브랜치로 여는 draft PR 은 승인 없이 통과하므로 그 공간 폴더에서 다시 실행. feat/·fix/·hotfix/·feature/·sprint-*/ 브랜치는 어디서든 통과. "
                          "그 밖에는 결정 카드 {did} 의 1번 답 필요. 예: "
                          "slack_notify.sh --kind decide --decision-id {did} --options '1=PR 올리기 => draft PR 생성,2=보류 => 로컬 유지' "
                          "--recommend 1 --no-doc $'{repo} {branch} PR 생성 승인\\n배경: …\\n용어: 없음'. 또는 메인 세션이면 사용자가 메인 대화에서 "
                          "직접 'PR 올려' 처럼 지시한 뒤 60분 안(세션 기록 대조, 모델이 문장을 지어내지 않음). 또는 사용자가 이 PR 을 묶음 승인 "
                          "→ 메인이 plan-approvals/<plan-id>.json 의 prs 에 {{repo, branch}} 기록(계획서 컨펌은 12-02 폐기). Slack 봇이 꺼져 있으면 사용자에게 프롬프트에서 "
                          "'! ~/orca/board/bin/board-approve {repo} {branch} \"<원문>\"' 한 줄을 직접 치도록 안내(모델은 실행하지 않음)")


SELF_MERGE_FILE = os.path.join(HERE, "self_merge_repos.tsv")


def pr_state(repo, num):
    """(제목, 상태) 상태는 draft·open·merged·closed. 조회 실패는 None"""
    try:
        p = subprocess.run(["gh", "pr", "view", str(num), "-R", repo, "--json", "title,state,isDraft"],
                           capture_output=True, text=True, timeout=20)
        d = json.loads(p.stdout) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(d, dict):
        return None
    st = "draft" if d.get("isDraft") and d.get("state") == "OPEN" else str(d.get("state", "")).lower()
    return d.get("title") or "", st


def ask_human(did, title, reason, here="", repo="", num="", why="", yes="", no=""):
    """사람 승인 거부 문구 + 봇 항목 승인 요청(12-03). 카드에 작업 공간·기능·PR 제목·상태·승인/거절 결과를 넣음(12-03 사용자 지적).
    대상 PR 이 이미 병합·닫힘이면 카드를 만들지 않고 거부만 돌려줌(잘못된 번호 차단). 요청을 못 올리면 원문 그대로"""
    info = pr_state(repo, num) if repo and str(num).isdigit() else None
    if info and info[1] in ("merged", "closed"):
        return f"{repo}#{num} 은 이미 {'병합' if info[1] == 'merged' else '닫힘'} 상태라 승인 요청을 만들지 않음. PR 번호를 확인하고 다시 실행"
    d = here or os.getcwd()
    ctx = {"ws": os.path.basename(os.path.normpath(d)) or d, "work": current_branch(d) or "미확인",
           "pr": (f"{repo}#{num} 「{info[0]}」 ({info[1]})" if info else f"{repo}#{num} (상태 미확인)") if str(num).isdigit()
           else f"{repo} 새 PR(아직 없음)",
           "why": why or reason, "yes": yes or "훅이 같은 명령의 다음 재시도를 통과시킴", "no": no or "명령은 계속 막히고 세션은 다른 방법을 찾음"}
    note = areq.request(did, title, reason, hub_dir(), store_module_dir(), ctx, repo) if store_module_dir() else ""
    return f"{reason} — {note}" if note else reason


def self_merge(repo):
    """ready·병합을 승인 없이 허용하는 저장소인지(self_merge_repos.tsv). 읽기 실패는 허용 아님"""
    try:
        with open(SELF_MERGE_FILE, encoding="utf-8") as f:
            return (repo or "").lower() in {l.strip().lower() for l in f if l.strip() and not l.startswith("#")}
    except OSError:
        return False


class Unknown(Exception):
    """판정 불가 사유. ask 로 돌림"""


def hub_dir():
    return os.environ.get("LRM_HUB_DIR") or os.path.join(HOME, ".config", "lrm-hubs")


def store_module_dir():
    """approval_ledger.py 위치. 이 저장소의 hubs/scripts → 설치된 ~/.config/lrm-hubs 순"""
    for d in (os.environ.get("LRM_HUB_SCRIPTS"), os.path.join(HERE, "..", "..", "..", "hubs", "scripts"), os.path.join(HOME, ".config", "lrm-hubs")):
        if d and os.path.isfile(os.path.join(d, "approval_ledger.py")):
            return os.path.realpath(d)
    return ""


def origin_repo(d):
    try:
        url = subprocess.run(["git", "-C", d, "remote", "get-url", "origin"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.match(r"^(?:git@[^:]+:|https?://[^/]+/|ssh://[^/]+/)([\w.\-]+/[\w.\-]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


def open_store():
    """승인 장부(읽기 전용). 모듈·폴더·파일을 못 읽으면 Unknown"""
    mod = store_module_dir()
    if not mod:
        raise Unknown("승인 장부 모듈(approval_ledger.py)을 찾지 못함")
    d = hub_dir()
    if not os.path.isdir(d):
        raise Unknown(f"승인 기록 폴더 없음: {d}")
    sys.path.insert(0, mod)
    import approval_ledger
    p = os.path.join(d, approval_ledger.NAME)
    if os.path.exists(p) and not (os.path.isfile(p) and os.access(p, os.R_OK)):
        raise Unknown(f"승인 기록을 읽지 못함: {p}")
    return approval_ledger.Ledger(d)


def prompt_ok(kind, num=""):
    """메인·봇 대화의 사용자 직접 지시(prompt_approval). 세션 기록을 못 읽으면 Unknown"""
    try:
        return bool(ua.find(EV, kind, num=num))
    except OSError as e:
        raise Unknown(f"세션 기록을 읽지 못함: {e}")


def plan_ok(find, *args):
    """계획 승인 기록 조회(새 PR·Jira 발급·상태 전환 전용). 읽기 실패는 Unknown"""
    try:
        return bool(find(hub_dir(), *args))
    except OSError as e:
        raise Unknown(f"계획 승인 기록을 읽지 못함: {e}")


def decided(did, repo=""):
    """결정 did 의 owner 승인(Orca 항목 답, 12-09 결정: 승인 원천은 항목 답만). 기록 형식·모듈 오류는 Unknown"""
    try:
        return areq.approved(did, open_store(), hub_dir(), repo=repo)
    except Unknown:
        raise
    except Exception as e:  # noqa: BLE001
        raise Unknown(f"승인 기록 확인 실패: {e}")


def parse_gh(toks):
    """gh 토큰 → (하위 명령 목록, 플래그, 위치 인자). -R/--repo 값은 repo 로 뺌"""
    flags, pos, repo, k = [], [], "", 0
    while k < len(toks):
        t = toks[k]
        if t == "--":
            pos += toks[k + 1:]; break
        if t in ("-R", "--repo") and k + 1 < len(toks):
            repo = toks[k + 1]; k += 2; continue
        if t.startswith("--repo="):
            repo = t.split("=", 1)[1]
        elif t.startswith("-") and t != "-":
            flags.append(t)
        else:
            pos.append(t)
        k += 1
    return flags, pos, repo


def has_draft(flags):
    for f in flags:
        if f in ("--draft", "--draft=true") or BOOL_SHORT.match(f):
            return True
    return False


def resolve_pr(arg, repo, here):
    """(저장소, 번호). 번호·URL 만 해석. 브랜치·빈 값은 Unknown"""
    m = PR_URL.match(arg or "")
    if m:
        return m.group(1), m.group(2)
    if re.fullmatch(r"#?\d+", arg or ""):
        if not repo and not os.environ.get("GH_REPO") and here is None:
            raise Unknown("cd 경로에 변수·치환 — 저장소를 알 수 없음(-R 로 지정)")
        repo = repo or os.environ.get("GH_REPO", "") or origin_repo(here)
        if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", repo):  # HOST/OWNER/REPO 형태도 해석 불가로 둠
            raise Unknown("저장소를 알 수 없음(-R 로 지정)")
        return repo, arg.lstrip("#")
    raise Unknown(f"PR 번호를 해석하지 못함({arg or '인자 없음'}) — 번호나 URL 로 지정")


def pr_create_id(repo, branch):
    """새 PR 승인 결정 번호. D-PR + sha1("저장소:브랜치") 앞 8자(결정 번호 16자 제한이라 브랜치 이름을 그대로 못 씀)"""
    return PR_PREFIX + hashlib.sha1(f"{repo}:{branch}".encode()).hexdigest()[:8]


def current_branch(d):
    try:
        return subprocess.run(["git", "-C", d, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def check_create(toks, flags, repo, here):
    """gh pr create: --draft 필수. 작업 브랜치는 바로 통과, 그 밖은 D-PR<해시> 승인. 저장소·브랜치를 못 풀면 Unknown"""
    if not has_draft(flags):
        return "deny", CREATE_REASON
    head = base = ""
    for i, t in enumerate(toks):
        if t in ("-H", "--head") and i + 1 < len(toks):
            head = toks[i + 1]
        elif t.startswith("--head="):
            head = t.split("=", 1)[1]
        elif t in ("-B", "--base") and i + 1 < len(toks):
            base = toks[i + 1]
        elif t.startswith("--base="):
            base = t.split("=", 1)[1]
    head = head.split(":", 1)[-1]  # owner:branch 형태
    if here is None and not (repo and head):
        raise Unknown("cd 경로에 변수·치환 — 저장소·브랜치를 알 수 없음(-R·--head 로 지정)")
    repo = repo or os.environ.get("GH_REPO", "") or origin_repo(here)
    head = head or current_branch(here)
    if not REPO_RE.fullmatch(repo or "") or not head:
        raise Unknown("새 PR 의 저장소·브랜치를 알 수 없음(-R·--head 로 지정)")
    why = ticket_rule.why_missing(repo, head, toks)
    if why:
        return "deny", why
    if ws.WORK_BRANCH.match(head):  # 작업 브랜치 draft 는 카드 없이(사용자 12-01). 되돌릴 수 있고 ready·병합은 따로 막음
        return None
    if ws.allowed(here, repo, head, origin_repo) or plan_ok(pa.find_pr, repo, head, base) or prompt_ok("pr"):
        return None
    if fp.find_pr(hub_dir(), repo, head, origin_repo):  # 계획 승인된 기능의 통합 브랜치(11-20). 작업판 조회는 위 길이 다 아닐 때만
        return None
    did = pr_create_id(repo, head)
    if not decided(did, repo):
        return "deny", ask_human(did, f"{head} PR 만들기 승인", CREATE_APPROVAL_REASON.format(repo=repo, branch=head, did=did),
                                 here, repo, why=f"{head} 브랜치 작업을 PR 로 올리려 함",
                                 yes="draft PR 이 만들어짐(병합은 따로 승인)", no="PR 없이 브랜치에만 남음")
    return None


def check_ready(arg, repo, here):
    r, n = resolve_pr(arg, repo, here)
    return gate_ready(r, n)


def gate_ready(r, n):
    """ready 관문(12-10 항목 522): 승인 카드·장부·문장 대조 없이 기계 조건만.
    허용 범위: 열린 draft·전체 검사(AI 리뷰 제외, draft 에서 안 돎) 성공·변경 요청 0·미해결 지적 0·충돌 없음. 조회 실패는 거부"""
    if self_merge(r):
        return None
    why = dev_merge.why_not_ready(r, n)
    # 허용 범위 완화(거부→확인 창): gh 조회가 재시도 뒤에도 실패한 판정 불가만. 사람이 확인 창에서 정하고, 조건 미충족은 그대로 거부
    if why == dev_merge.FETCH_FAIL:
        return "ask", UNKNOWN_REASON.format(pr=f"{r}#{n}")
    if why:
        return "deny", READY_REASON.format(why=why, pr=f"{r}#{n}")
    shot = shot_check.check(r, n)
    return ("allow", shot) if shot else None


def api_checks(toks, here):
    """gh api 우회: PR 생성(draft 아님)·draft 해제(PATCH draft=false)·GraphQL 변이"""
    flags, pos, repo = parse_gh(toks)
    body = " ".join(toks)
    if "markPullRequestReadyForReview" in body:
        raise Unknown("GraphQL markPullRequestReadyForReview 는 PR 번호를 알 수 없음 — 승인 기록 확인 필요")
    if GRAPHQL_MERGE.search(body):
        return "deny", API_MERGE_REASON
    if "createPullRequest" in body:
        return ("ask", API_CREATE_REASON) if re.search(r"draft\W{0,3}true", body) else ("deny", CREATE_REASON)
    method, kv = "GET", []
    for i, t in enumerate(toks):
        if t in ("-X", "--method") and i + 1 < len(toks):
            method = toks[i + 1].upper()
        elif t.startswith("--method="):
            method = t.split("=", 1)[1].upper()
        elif re.fullmatch(r"-X=?[A-Za-z]+", t):
            method = t[2:].lstrip("=").upper()
        elif t in ("-f", "-F", "--field", "--raw-field") and i + 1 < len(toks):
            kv.append(toks[i + 1])
        elif re.match(r"--(raw-)?field=", t):
            kv.append(t.split("=", 1)[1])
        elif re.match(r"-[fF]\w", t):
            kv.append(t[2:])
    path = next((t for t in toks[1:] if "repos/" in t), "").split("?")[0]
    if API_MERGE.search(path) and method != "GET":
        return "deny", API_MERGE_REASON
    m = API_PULL.search(path)
    if not m:
        return None
    if not m.group(2):  # repos/o/r/pulls : 생성
        if method == "POST" or (method == "GET" and kv):
            return ("ask", API_CREATE_REASON) if "draft=true" in kv else ("deny", CREATE_REASON)
        return None
    if method in ("PATCH", "PUT") and "draft=false" in kv:
        return gate_ready(m.group(1), m.group(2))
    return None


def check_segment(toks, here, depth=0):
    while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in WRAPPERS or toks[0] in KEYWORDS):
        toks = toks[1:]
    if not toks:
        return None
    if os.path.basename(toks[0]) in VALUE_WRAPPERS and depth < 3:  # 값 개수를 몰라도 뒤의 gh·셸을 찾음
        k = next((i for i, t in enumerate(toks) if i and os.path.basename(t) in SHELLS | {"gh", "eval"}), None)
        return check_segment(toks[k:], here, depth + 1) if k else None
    exe = os.path.basename(toks[0])
    if exe in SHELLS | {"eval"} and depth < 3:  # 문자열을 다시 실행하는 형태는 안을 해석
        inner = None
        if exe == "eval":
            inner = " ".join(toks[1:])
        else:
            for i, t in enumerate(toks[1:], 1):
                if re.fullmatch(r"-[a-zA-Z]*c", t) and i + 1 < len(toks):
                    inner = toks[i + 1]; break
        return check_cmd(inner, here, depth + 1) if inner else None
    if exe != "gh":
        return None
    rest = toks[1:]
    flags, pos, repo = parse_gh(strip_body(rest))
    if pos[:1] == ["api"]:
        return api_checks(rest, here)
    if pos[:2] == ["pr", "merge"]:
        m = PR_URL.match(pos[2]) if len(pos) > 2 else None  # URL 인자면 그 저장소가 대상
        target = m.group(1) if m else (repo or os.environ.get("GH_REPO", "") or (origin_repo(here) if here else ""))
        return check_merge(pos[2] if len(pos) > 2 else "", target, flags, merge_body(rest))
    if pos[:2] in (["pr", "create"], ["pr", "new"]):
        return check_create(rest, flags, repo, here)
    if pos[:2] == ["pr", "ready"]:
        if "--undo" in flags:
            return None  # draft 로 되돌림
        return check_ready(pos[2] if len(pos) > 2 else "", repo, here)
    return None


BODY_FLAGS = ("--body", "-b", "--body-file", "-F")


def merge_body(toks):
    """gh pr merge 의 --body 값. --body-file 은 읽지 않음('' → 원문 없음으로 거부)"""
    for i, t in enumerate(toks):
        if t in ("--body", "-b") and i + 1 < len(toks):
            return toks[i + 1]
        if t.startswith("--body="):
            return t.split("=", 1)[1]
    return ""


def strip_body(toks):
    """--body 값이 위치 인자(PR 번호 자리)로 섞이지 않게 뺌"""
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        if t in BODY_FLAGS:
            skip = True
            continue
        out.append(t)
    return out


def owner_texts(item):
    """항목 오너 댓글 원문들. 조회 실패는 Unknown"""
    return owner_texts_of(item_events(item))


def item_events(item):
    """항목 이벤트 전부(item_asked 로 쪽 넘김). 조회 실패는 Unknown"""
    mod = store_module_dir()
    if not mod:
        raise Unknown("항목 조회 모듈(item_asked.py)을 찾지 못함")
    sys.path.insert(0, mod)
    import item_asked

    def show(args):
        p = subprocess.run([os.environ.get("ORCA_BIN", "orca"), "bot", "item", "show", *args, "--json"],
                           capture_output=True, text=True, timeout=30)
        d = json.loads(p.stdout or "{}") if p.returncode == 0 else {}
        if not d or d.get("ok") is False:
            raise OSError(p.stderr.strip()[:200] or "orca 조회 실패")
        return d.get("result", d)
    try:
        events = item_asked.events_of(item, show)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise Unknown(f"항목 {item} 조회 실패({e}) — Orca 앱 실행 확인 뒤 다시 실행")
    return events


REPORT_ITEM = "병합 인용에 항목 번호가 없음 — 보고 문서가 오너 승인보다 먼저 올라갔는지 항목에서 대조하므로 (항목 <번호>)를 붙여 다시 실행: " + QUOTE_EXAMPLE


def report_why(body, repo, num):
    """보고 문서(claude.ai) 링크가 오너 승인 댓글보다 먼저 항목에 있었나(12-16 항목 776). 통과면 ''"""
    m = QUOTE_RE.search(body or "")
    if not m:
        return ""
    quote, item = m.groups()
    if not item:
        return REPORT_ITEM.format(repo=repo, num=num)
    events = item_events(item)
    hit = lambda t: said(quote, t)  # noqa: E731
    if not any(hit(t) for t in owner_texts_of(events)):  # 같은 세션 오너 발화로 받은 승인: 항목에 보고 문서가 있기만 하면 됨
        return "" if owner_gate.reports(events) else owner_gate.ask_why(events, "")
    return owner_gate.merge_why(events, hit)


def owner_texts_of(events):
    return [str((e.get("data") or {}).get("text") or "") for e in events
            if (e.get("actor") or {}).get("kind") == "owner" and e.get("kind") == "commented"]


def said(quote, text):
    """인용이 오너 댓글의 한 줄 전체이거나, '질문 → 답' 줄의 답 전체인지(앞뒤 공백 무시). 부분 문자열은 아님"""
    q = quote.strip()
    for line in text.splitlines():
        if q == line.strip() or ("→" in line and q == line.rsplit("→", 1)[1].strip()):
            return True
    return False


def quote_why(body, repo, num):
    """승인 인용 원문 확인. 통과면 ''"""
    m = QUOTE_RE.search(body or "")
    if not m:
        return QUOTE_REASON.format(repo=repo, num=num)
    quote, item = m.groups()
    nums = ua.NUM.findall(quote)
    if nums and num not in nums:  # 원문에 PR 번호가 있으면 병합 대상 번호여야 함(다른 PR 승인 재사용 방지)
        return QUOTE_OTHER_PR.format(quote=quote, repo=repo, num=num)
    try:
        if ua.said_here(EV, quote):  # 같은 세션 오너 발화(병합 명령보다 앞, 시간 제한 없음)면 항목 조회 생략
            return ""
    except OSError:
        pass  # 세션 기록을 못 읽으면 항목 대조로
    if not item or not any(said(quote, t) for t in owner_texts(item)):
        return QUOTE_MISMATCH.format(item=item or "<번호>", quote=quote, repo=repo, num=num)
    return ""


def check_merge(arg, repo, flags, body=""):
    """병합 관문(12-10 항목 522): 봇·메인 세션만 + 승인 카드·장부·문장 대조 없이 기계 조건만(dev_merge.why_not_merge 재사용).
    허용 범위: --merge 방식·전체 검사 성공·AI 리뷰 N/N·변경 요청 0·미해결 지적 0·충돌 없음(CLEAN)·기능 브랜치 범위 검사.
    오너 승인은 말로 받고, 병합 뒤 PR 에 인용 한 줄을 남겨 주간 통계가 셈(막지 않음)"""
    if self_merge(repo):
        return None
    # 허용 범위: 메인 세션(main_role.is_main)·봇 세션(~/.orca/bots/<봇> 에서 시작, prompt_approval.bot_session)만.
    # 세션 기록 위치로 판별하므로 cd 로 바뀌지 않음. 그 밖 세션은 조건 판정 전에 거부
    if not (ua.main_role.is_main(EV) or ua.bot_session(EV)):
        return "deny", SESSION_REASON
    u = PR_URL.match(arg)
    num = u.group(2) if u else arg.lstrip("#")
    # 변수 풀이는 하지 않음(재대입·따옴표·중첩 셸을 다 막을 수 없음, 12-10 항목 555). '$' 가 든 값은 판정 없이 거부
    if "$" in repo or "$" in num:
        return "deny", LITERAL_REASON
    if not num.isdigit() or not repo:
        raise Unknown("병합할 PR 번호·저장소를 알 수 없음 — gh pr merge <번호> -R <저장소> --merge 로 다시 실행")
    # 허용 범위: --body 의 '승인 인용: "<원문>" (항목 N)' 원문이 이 세션 사람 발화 한 줄이거나 항목 N 오너 댓글에 글자 그대로 있을 때만
    why = quote_why(body, repo, num)
    if why:
        return "deny", why
    # 허용 범위(12-16 항목 776): 오너가 자료를 보고 승인했는지. 보고 문서 링크 댓글 시각 < 승인 댓글 시각일 때만
    why = report_why(body, repo, num)
    if why:
        return "deny", why
    why = dev_merge.why_not_merge(repo, num, flags)
    # 허용 범위 완화(거부→확인 창): gh 조회가 재시도 뒤에도 실패한 판정 불가만. 사람이 확인 창에서 정하고, 조건 미충족은 그대로 거부
    if why == dev_merge.FETCH_FAIL:
        return "ask", UNKNOWN_REASON.format(pr=f"{repo}#{num}")
    if why:
        return "deny", MERGE_REASON.format(why=why, pr=f"{repo}#{num}")
    return "allow", MERGE_NOTE.format(repo=repo, num=num)


def walk(cmd, here):
    """조각마다 (토큰, 그때 위치). cd 만 따라감. 변수는 풀지 않음(병합 대상의 '$' 는 check_merge 가 거부)"""
    for toks in pt.segments(pt.drop_heredoc(cmd)):
        if toks and toks[0] == "cd":
            args = [t for t in toks[1:] if t not in ("-P", "-L", "--")]
            # 경로를 못 풀어도 여기서 ask 하지 않음. gh 조각이 저장소를 필요로 할 때만 판정 불가(here=None)
            here = pt.resolve(here, args[0]) if args else HOME
            continue
        yield toks, here


def check_cmd(cmd, here, depth=0):
    note = None
    for toks, where in walk(cmd, here):
        res = check_segment(toks, where, depth)
        if res and res[0] != "allow":
            return res
        note = note or res
    return note


def merge_target(cmd, here):
    """명령 속 첫 gh pr merge 의 '저장소#번호<TAB>승인 인용 줄'(merge-cleanup 이 씀). 못 풀면 ''"""
    for toks, where in walk(cmd, here):
        k = next((i for i, t in enumerate(toks) if os.path.basename(t) == "gh"), None)
        if k is None:
            continue
        flags, pos, repo = parse_gh(strip_body(toks[k + 1:]))
        if pos[:2] != ["pr", "merge"] or len(pos) < 3:
            continue
        m = PR_URL.match(pos[2])
        repo, num = (m.group(1), m.group(2)) if m else (repo or os.environ.get("GH_REPO", "") or (origin_repo(where) if where else ""), pos[2].lstrip("#"))
        q = QUOTE_RE.search(merge_body(toks[k + 1:]))
        line = q.group(0) if q else ""
        return f"{repo}#{num}\t{line}" if REPO_RE.fullmatch(repo or "") and num.isdigit() else ""
    return ""


def main():
    if sys.argv[1:2] == ["--merge-target"]:  # 인자: --merge-target <cwd>. stdin: 명령
        print(merge_target(sys.stdin.read(), sys.argv[2] if len(sys.argv) > 2 else os.getcwd()))
        return
    cwd = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else os.getcwd()
    EV.update(transcript_path=sys.argv[2] if len(sys.argv) > 2 else "", session_id=sys.argv[3] if len(sys.argv) > 3 else "")
    try:
        res = check_cmd(sys.stdin.read(), cwd)
    except Unknown as e:
        res = ("ask", f"PR 규칙 판정 불가: {e}. 이 PR 생성·열기가 사용자 승인된 것인지 확인 필요")
    if res and res[0] == "allow":  # 병합 통과: 막지 않고 인용 안내만 덧붙임
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": res[1]}}, ensure_ascii=False))
    elif res:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": res[0], "permissionDecisionReason": res[1]}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
