"""gh 명령 해석 + PR 규칙 판정(pr-draft-guard.sh 가 부름). PR 병합(gh pr merge·API)은 거부하되, 봇 세션이 ORCA_BOT_ITEM=<n> 으로 owner 승인 항목을 밝힌 gh pr merge 만 허용(12-03, bot_merge). 인자: 시작 cwd. stdin: 원본 명령.
규칙: 새 PR 은 draft 로만(11-13 D-PRDRAFT) + 생성 자체도 사용자 승인 뒤에만(11-16). 승인 = Orca 하위 작업 공간의 자기 브랜치(11-17, workspace_pr)
·D-PR<해시> 카드·계획 기록·계획 승인된 기능의 통합 브랜치(11-20, feature_plan)·터미널 승인·메인 대화의 사용자 직접 지시(11-17, 인자 2·3 = 훅 입력 transcript_path·session_id) /
draft 해제(ready)는 그 PR 에 대한 사용자 승인 기록이 있거나, 화면·위험 변경 없이 검사를 통과한 PR(auto_ready, 12-01)만.
출력: 판정 있으면 hook JSON 한 줄(deny|ask), 통과면 빈 출력. 따옴표 안·heredoc 본문의 글자는 명령이 아니라 무시하되
bash -c·eval 문자열은 다시 해석함. 판정 불가(PR 번호·저장소 해석 실패, 기록 읽기 실패)는 deny 가 아니라 ask."""
import hashlib
import json
import os
import re
import shlex
import subprocess
import time
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import push_targets as pt  # noqa: E402  따옴표·heredoc·cd 해석 재사용
import plan_approval as pa  # noqa: E402
import prompt_approval as ua  # noqa: E402  메인 대화의 사용자 직접 지시
import workspace_pr as ws  # noqa: E402  Orca 하위 작업 공간 상시 허용
import feature_plan as fp  # noqa: E402  기능의 계획 승인(작업판)
import auto_ready  # noqa: E402  카드 없는 ready 판정(12-01)
import bot_merge  # noqa: E402  봇 항목 승인 병합(12-03)
import approval_request as areq  # noqa: E402  거부 → 봇 항목 승인 질문(12-03)
import dev_merge  # noqa: E402  dev 대상 조건 충족 PR 자동 ready·병합(12-03)
import pr_doc  # noqa: E402  기능 PR 변경 문서 전송 기록(12-03)

HOME = os.path.expanduser("~")
EV = {}  # 훅 입력의 세션 정보(transcript_path·session_id). main() 이 채움
VALUE_WRAPPERS = {"timeout", "xargs", "nice"}  # 옵션·시간 값 뒤에 명령이 오는 실행기
WRAPPERS = {"env", "command", "nohup", "time", "exec", "builtin"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"}
SHELLS = {"bash", "sh", "zsh", "dash"}
CREATE_REASON = "새 PR 은 draft 로만(사용자 11-13 D-PRDRAFT). --draft 를 붙여 다시 실행"
READY_REASON = "이 PR 을 여는 건 사용자 승인 뒤에만 — 결정 카드(번호 D-RDY{num})로 승인 요청"
MERGE_REASON = "PR 병합은 사용자 승인 뒤에만 — 세션에서 직접 병합하지 않음. 사용자에게 요청하거나 작업판 병합 절차(board-merge)를 씀"
API_MERGE = re.compile(r"/pulls/[^/\s]+/merge/?$")
GRAPHQL_MERGE = re.compile(r"\b(mergePullRequest|enablePullRequestAutoMerge)\b")
BOOL_SHORT = re.compile(r"^-[fwed]*d[fwed]*$")  # -d 단독·불리언 짧은 옵션 묶음
PR_URL = re.compile(r"^https?://[^/]+/([\w.\-]+/[\w.\-]+)/pull/(\d+)")
API_PULL = re.compile(r"repos/([\w.\-]+/[\w.\-]+)/pulls(?:/(\d+))?/?$")
REPO_RE = re.compile(r"[\w.\-]+/[\w.\-]+")
CARD_REPO_RE = re.compile(r"([\w.\-]+/[\w.\-]+)#\d+")
RDY_PREFIX = "D-RDY"
PR_PREFIX = "D-PR"
MRG_PREFIX = "D-MRG"  # 훅이 올리는 병합 승인 질문 번호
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
    note = areq.request(did, title, reason, hub_dir(), store_module_dir(), ctx) if store_module_dir() else ""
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
    """answer_store.py 위치. 이 저장소의 hubs/scripts → 설치된 ~/.config/lrm-hubs 순"""
    for d in (os.environ.get("LRM_HUB_SCRIPTS"), os.path.join(HERE, "..", "..", "..", "hubs", "scripts"), os.path.join(HOME, ".config", "lrm-hubs")):
        if d and os.path.isfile(os.path.join(d, "answer_store.py")):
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
    """승인 기록 저장소(읽기 전용). 모듈·폴더·파일을 못 읽으면 Unknown"""
    mod = store_module_dir()
    if not mod:
        raise Unknown("승인 기록 모듈(answer_store.py)을 찾지 못함")
    d = hub_dir()
    if not os.path.isdir(d):
        raise Unknown(f"승인 기록 폴더 없음: {d}")
    for name in ("slack-inbox.jsonl", "pr-approve.jsonl"):
        p = os.path.join(d, name)
        if os.path.exists(p) and not (os.path.isfile(p) and os.access(p, os.R_OK)):
            raise Unknown(f"승인 기록을 읽지 못함: {p}")
    sys.path.insert(0, mod)
    import answer_store
    return answer_store.AnswerStore(d)


AUTO_SOURCE = "auto"  # answer_store.AUTO. 설치본 모듈이 옛 판이어도 같은 값으로 거름


def card_ok(store, did, repo=""):
    """결정 카드 did 의 가장 최근 답이 approve 또는 pick 1 이면 True. repo 를 주면 제목에 다른 저장소#번호만 적힌 카드는 무시"""
    recs = [r for r in store.read_inbox() if r.get("decision_id") == did and r.get("kind") == "decide" and r.get("parent_ts")]
    done, last = store.read_done(), None
    for ts in dict.fromkeys(r["parent_ts"] for r in recs):  # 올라온 순서 유지
        _, rec = store.judge(store.read_inbox(), done, did, ts)
        if not rec or rec.get("source") == AUTO_SOURCE:  # 결정 등급 auto 의 자동 진행 기록은 사람 승인이 아님
            continue
        card = store.find_card(did, ts) or {}
        named = CARD_REPO_RE.findall(f"{card.get('title', '')} {rec.get('title', '')}")
        if repo and named and repo not in named:
            continue  # 다른 저장소의 같은 번호 카드
        last = rec
    return bool(last) and (last.get("action") == "approve" or str(last.get("pick")) == "1")


def prompt_ok(kind):
    """메인 대화의 사용자 직접 지시(prompt_approval). 세션 기록을 못 읽으면 Unknown"""
    try:
        return bool(ua.find(EV, kind))
    except OSError as e:
        raise Unknown(f"세션 기록을 읽지 못함: {e}")


def plan_ok(find, *args):
    """계획 승인 기록 조회(새 PR·Jira 발급·상태 전환 전용). 읽기 실패는 Unknown"""
    try:
        return bool(find(hub_dir(), *args))
    except OSError as e:
        raise Unknown(f"계획 승인 기록을 읽지 못함: {e}")


def decided(did, repo=""):
    """card_ok 의 안전한 입구. 기록 형식·모듈 오류는 Unknown"""
    try:
        store = open_store()
        return card_ok(store, did, repo) or areq.approved(did, store, hub_dir())
    except Unknown:
        raise
    except Exception as e:  # noqa: BLE001
        raise Unknown(f"승인 기록 확인 실패: {e}")


def approved(repo, num):
    """draft 해제 승인 조회. ① 문서 사이트 PR 병합 승인(pr:저장소#번호) ② 결정 카드 D-RDY<번호> 1번 답. 기록을 못 읽으면 Unknown"""
    try:
        store = open_store()
        if f"pr:{repo}#{num}" in store.approvals():
            return True
        return card_ok(store, f"{RDY_PREFIX}{num}", repo) or areq.approved(f"{RDY_PREFIX}{num}", store, hub_dir())
    except Unknown:
        raise
    except Exception as e:  # noqa: BLE001 기록 형식·모듈 오류는 판정 불가
        raise Unknown(f"승인 기록 확인 실패: {e}")


ADMIN_USED = "admin-merge-used.json"  # --admin 병합 승인 소모 기록(PR → 사용 시각)
ADMIN_TTL = 24 * 3600  # pr: 승인 기록의 --admin 유효 기한


def admin_ok(repo, num, now=None):
    """--admin 병합 허용: 이 PR 번호의 승인 기록이 있고 아직 쓰지 않았을 때만. 허용하면 소모 기록. 못 읽으면 False"""
    now = time.time() if now is None else now
    key = f"{repo}#{num}"
    path = os.path.join(hub_dir(), ADMIN_USED)
    try:
        with open(path, encoding="utf-8") as f:
            used = json.load(f)
        used = used if isinstance(used, dict) else {}
    except (OSError, ValueError):
        used = {}
    try:
        rec = open_store().approvals().get(f"pr:{key}") or {}
        at = rec.get("at", 0)
        # 허용 범위: 기한 안의 pr:<저장소>#<번호> 승인이 마지막 사용보다 새로울 때, 또는 D-MRG<번호> 카드 승인이 한 번도 안 쓰였을 때
        ok = (now - at <= ADMIN_TTL and at > used.get(key, 0)) or (key not in used and decided(f"{MRG_PREFIX}{num}", repo))
    except Unknown:
        return False
    if not ok:
        return False
    used[key] = int(now)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(used, f)
        os.replace(path + ".tmp", path)
    except OSError:
        return False  # 소모를 못 남기면 재사용을 막을 수 없어 거부
    return True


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


def check_ready(arg, repo, here, item=""):
    r, n = resolve_pr(arg, repo, here)
    if self_merge(r) or approved(r, n):
        return None
    if item.isdigit() and not bot_merge.why_not(item, n, here, kind="ready"):  # 봇 항목 owner 승인(12-03, 병합과 같은 확인)
        return None
    # 승인 한 번(12-07): 이 PR 이 링크된 봇 항목에 owner 가 ready·병합으로 답했으면 카드를 다시 올리지 않음.
    # 허용 범위: 그 저장소#번호를 링크로 단 봇 항목의 owner 답만(bot_merge.linked_approval). 다른 PR·글자 언급은 통과 안 함
    if bot_merge.linked_approval(r, n, "ready"):
        return None
    # dev 자동 ready 는 사람 확인 없이 병합까지 가므로, 변경 문서(HTML·PDF)를 Orca 항목으로 보낸 기록(pr_doc_send.py)이 있을 때만 허용(사용자 12-03).
    # 허용 범위: dev_merge 경로만. 사용자 승인·봇 항목 승인·auto_ready 경로는 이 검사를 받지 않음
    if dev_merge.covers(r) and not dev_merge.why_not_ready(r, n):  # dev 대상·CI·리뷰 지적 해결(12-03)
        if pr_doc.sent(r, n, hub_dir()):
            return None
        return "deny", (f"{r}#{n} 변경 문서 전송 기록 없음. doc-kit 으로 HTML·PDF 를 만든 뒤 "
                        f"python3 ~/.config/lrm-hubs/pr_doc_send.py --repo {r} --pr {n} --file <문서> --hub <허브> 로 보내고 다시 실행. "
                        "같은 명령에 전송과 gh pr ready 를 이어 붙이면 전송 전에 판정되어 거부됨 — 전송 성공을 본 뒤 ready 를 따로 실행")
    why = auto_ready.why_not(r, n)  # 화면·위험 변경 없고 검사 통과면 카드 없이(12-01)
    if not why:
        return None
    # 승인 등급 auto(사장님 12-06): ready 는 사후 보고로 통과. 허용 범위: dev 자동 병합 대상(dev_merge.covers)이 아닌 저장소만 —
    # dev 대상 ready 는 곧 병합이라 위 변경 문서 검사를 그대로 받음. 병합 자체는 merge 검사(D-MRG owner)가 따로 막음
    if not dev_merge.covers(r) and store_module_dir() and areq.auto_grant(f"{RDY_PREFIX}{n}", f"{r}#{n} ready 전환", store_module_dir()):
        return None
    return "deny", ask_human(f"{RDY_PREFIX}{n}", f"PR #{n} 검토 시작(ready) 승인", READY_REASON.format(num=n) + f" [{r}#{n}] (자동 통과 안 됨: {why})",
                             here, r, n, why=f"작업을 마쳐 검토를 받으려 함. 자동 통과 안 된 이유: {why}",
                             yes="PR 이 검토 대기로 바뀌고 AI 리뷰가 돎", no="PR 은 초안(draft)으로 남음")


def api_checks(toks, here):
    """gh api 우회: PR 생성(draft 아님)·draft 해제(PATCH draft=false)·GraphQL 변이"""
    flags, pos, repo = parse_gh(toks)
    body = " ".join(toks)
    if "markPullRequestReadyForReview" in body:
        raise Unknown("GraphQL markPullRequestReadyForReview 는 PR 번호를 알 수 없음 — 승인 기록 확인 필요")
    if GRAPHQL_MERGE.search(body):
        return "deny", MERGE_REASON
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
        return "deny", MERGE_REASON
    m = API_PULL.search(path)
    if not m:
        return None
    if not m.group(2):  # repos/o/r/pulls : 생성
        if method == "POST" or (method == "GET" and kv):
            return ("ask", API_CREATE_REASON) if "draft=true" in kv else ("deny", CREATE_REASON)
        return None
    if method in ("PATCH", "PUT") and "draft=false" in kv:
        # 승인 등급 auto(12-06): check_ready 와 같은 범위(dev 자동 병합 대상 저장소 제외)
        auto = not dev_merge.covers(m.group(1)) and store_module_dir() and areq.auto_grant(
            f"{RDY_PREFIX}{m.group(2)}", f"{m.group(1)}#{m.group(2)} ready 전환", store_module_dir())
        if not auto and not approved(m.group(1), m.group(2)):
            return "deny", ask_human(f"{RDY_PREFIX}{m.group(2)}", f"PR #{m.group(2)} 검토 시작(ready) 승인",
                                     READY_REASON.format(num=m.group(2)) + f" [{m.group(1)}#{m.group(2)}]",
                                     here, m.group(1), m.group(2), why="작업을 마쳐 검토를 받으려 함",
                                     yes="PR 이 검토 대기로 바뀌고 AI 리뷰가 돎", no="PR 은 초안(draft)으로 남음")
    return None


def check_segment(toks, here, depth=0):
    item = os.environ.get("ORCA_BOT_ITEM", "")
    for t in toks:  # 명령 앞 ORCA_BOT_ITEM=<n> 이 병합·ready 근거 항목
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            break
        if t.startswith("ORCA_BOT_ITEM="):
            item = t.split("=", 1)[1]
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
    flags, pos, repo = parse_gh(rest)
    if pos[:1] == ["api"]:
        return api_checks(rest, here)
    if pos[:2] == ["pr", "merge"]:
        m = PR_URL.match(pos[2]) if len(pos) > 2 else None  # URL 인자면 그 저장소가 대상
        target = m.group(1) if m else (repo or os.environ.get("GH_REPO", "") or (origin_repo(here) if here else ""))
        if self_merge(target):
            return None
        if "--admin" in flags:  # 오너 12-04: --admin 은 이 PR 승인 기록이 있을 때 한 번만, 없으면 거부
            u = PR_URL.match(pos[2]) if len(pos) > 2 else None
            num = u.group(2) if u else (pos[2].lstrip("#") if len(pos) > 2 else "")
            if num.isdigit() and target and admin_ok(target, num):
                return None
            return "deny", MERGE_REASON + f" (--admin 은 PR #{num or '?'} 승인 기록(결정 카드 {MRG_PREFIX}{num or '<번호>'}·pr: 승인)이 있을 때 한 번만)"
        if dev_merge.covers(target):  # dev 대상 조건 충족 병합(12-03). 미충족이면 사유를 붙여 아래 길로
            why = dev_merge.why_not_merge(target, (pos[2] if len(pos) > 2 else "").split("/")[-1].lstrip("#"), flags)
            if not why:
                return None
            if not item.isdigit():
                return "deny", MERGE_REASON + f" (dev 자동 병합 조건 미충족: {why})"
        return check_bot_merge(item, pos[2] if len(pos) > 2 else "", target, here)
    if pos[:2] in (["pr", "create"], ["pr", "new"]):
        return check_create(rest, flags, repo, here)
    if pos[:2] == ["pr", "ready"]:
        if "--undo" in flags:
            return None  # draft 로 되돌림
        return check_ready(pos[2] if len(pos) > 2 else "", repo, here, item)
    return None


def check_bot_merge(item, arg, repo, here):
    """봇 항목 근거 병합(12-03). 근거 항목 없거나 PR 번호를 못 풀면 지금처럼 거부"""
    u = PR_URL.match(arg)
    num = u.group(2) if u else arg.lstrip("#")
    if not item.isdigit():
        if not num.isdigit():
            return "deny", MERGE_REASON
        did = f"{MRG_PREFIX}{num}"
        try:
            if decided(did, repo):  # 훅이 올린 병합 승인 질문에 owner 가 승인(12-03)
                return None
        except Unknown:
            pass  # 기록을 못 읽으면 지금처럼 거부(ask 로 풀지 않음)
        # 승인 한 번(12-07): 이 PR 이 링크된 봇 항목에 owner 가 '병합'으로 답했으면 카드를 다시 올리지 않음.
        # 허용 범위: 그 저장소#번호를 링크로 단 봇 항목의 owner 병합 답만. ready 답은 병합 근거가 아님(APPROVE 만 봄)
        if repo and bot_merge.linked_approval(repo, num, "merge"):
            return None
        return "deny", ask_human(did, f"PR #{num} 병합 승인", MERGE_REASON, here, repo, num,
                                 why="검토가 끝나 대상 브랜치에 합치려 함",
                                 yes="PR 이 대상 브랜치에 병합됨(되돌리려면 revert 필요)", no="PR 은 병합되지 않고 열린 채 남음")
    if not num.isdigit():
        return "deny", MERGE_REASON + " (봇 항목 병합은 PR 번호를 명시)"
    why = bot_merge.why_not(item, num, here)
    return ("deny", MERGE_REASON + f" (봇 항목 {item}: {why})") if why else None


def check_cmd(cmd, here, depth=0):
    for toks in pt.segments(pt.drop_heredoc(cmd)):
        if toks and toks[0] == "cd":
            args = [t for t in toks[1:] if t not in ("-P", "-L", "--")]
            # 경로를 못 풀어도 여기서 ask 하지 않음. gh 조각이 저장소를 필요로 할 때만 판정 불가(here=None)
            here = pt.resolve(here, args[0]) if args else HOME
            continue
        res = check_segment(toks, here, depth)
        if res:
            return res
    return None


def main():
    cwd = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else os.getcwd()
    EV.update(transcript_path=sys.argv[2] if len(sys.argv) > 2 else "", session_id=sys.argv[3] if len(sys.argv) > 3 else "")
    try:
        res = check_cmd(sys.stdin.read(), cwd)
    except Unknown as e:
        res = ("ask", f"PR 규칙 판정 불가: {e}. 이 PR 생성·열기가 사용자 승인된 것인지 확인 필요")
    if res:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": res[0], "permissionDecisionReason": res[1]}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
