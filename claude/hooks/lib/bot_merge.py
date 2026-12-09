"""봇 항목 승인 병합 판정(12-03 사용자 결정). 봇 세션이 `ORCA_BOT_ITEM=<n> gh pr merge <PR>` 로 근거 항목을 밝히면
그 항목(orca bot item show <n> --json)에서 owner 가 단 병합 승인 답과 PR 번호를 확인. 봇이 쓴 댓글·제목은 승인 아님."""
import json
import os
import re
import subprocess

import orca_item

APPROVE = re.compile(r"(병합|병합해\s*줘?|merge)\W*$", re.I)  # 답이 병합으로 끝남('병합', '7건 모두 병합')
# ready(draft 해제, 12-03): 병합 승인도 ready 를 포함. 승인 요청 질문의 1번 선택지 문구('승인')도 인정
APPROVE_READY = re.compile(r"(병합|병합해\s*줘?|merge|ready|승인|열어\s*줘?|올려\s*줘?|진행)\W*$", re.I)
APPROVE_OF = {"merge": APPROVE, "ready": APPROVE_READY}
REFUSE = re.compile(r"보류|하지\s*마|말아|취소|금지|안\s*함|그대로\s*두|하나씩|직접\s*병합|don'?t|no\b", re.I)
BOTS_DIR = os.path.join(os.path.expanduser("~"), ".orca", "bots")


def load(num):
    """항목 JSON(result). 실패는 None"""
    return orca_item.show(num, orca="orca")


def bot_session(cwd, item):
    """봇 폴더(~/.orca/bots/<봇>) 아래거나, 항목에 진행 중 dispatch 가 걸린 작업자"""
    real = os.path.realpath(cwd or "")
    if real.startswith(os.path.realpath(BOTS_DIR) + os.sep):
        return True
    return any(l.get("kind") == "dispatch" and l.get("state") == "working" for l in item.get("item", {}).get("links", []))


def mentions(item, pr):
    """PR 번호가 항목 제목·본문·링크에 있는지(#1234 꼴, 숫자 경계)"""
    it = item.get("item", {})
    texts = [it.get("title") or "", it.get("description") or ""]
    for l in it.get("links", []):
        texts += [str(l.get("ref") or ""), str(l.get("title") or ""), json.dumps(l.get("pr") or "")]
    pat = re.compile(rf"(#|/pull/){pr}(?!\d)")
    return any(pat.search(t) for t in texts)


def owner_approved(item, kind="merge"):
    """owner 답 중 kind(merge·ready) 승인이 있는지. 봇 actor 사건은 보지 않음"""
    pat = APPROVE_OF[kind]
    answers = [e for e in item.get("events", []) if e.get("kind") == "commented"
               and (e.get("actor") or {}).get("kind") == "owner" and pat.search((e.get("data") or {}).get("text", ""))]
    return any(not REFUSE.search(e["data"]["text"]) for e in answers)


def why_not(num, pr, cwd, item=None, kind="merge"):
    """허용이면 None, 아니면 거부 사유"""
    item = item if item is not None else load(num)
    if not item:
        return f"봇 항목 {num} 을 읽지 못함"
    if not (item.get("item", {}).get("owner") or {}).get("botId"):
        return f"항목 {num} 은 봇 항목이 아님"
    if not bot_session(cwd, item):
        return "봇 세션(~/.orca/bots/<봇> 또는 항목에 걸린 작업자)이 아님"
    if not mentions(item, pr):
        return f"항목 {num} 의 제목·본문·링크에 #{pr} 이 없음"
    if not owner_approved(item, kind):
        return f"항목 {num} 에 owner 의 {'병합' if kind == 'merge' else 'ready'} 승인 답이 없음"
    return None


def _orca_json(args):
    try:
        out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=15)
        return json.loads(out.stdout)["result"] if out.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def links_pr(item, repo, pr):
    """항목이 정확히 그 PR(저장소#번호)을 가리키는지. 직접 PR 링크, 작업자 링크에 붙은 PR, 제목·본문의 PR 주소(저장소 포함)만.
    '#번호' 글자만은 저장소를 몰라 보지 않음"""
    ref = f"{repo}#{pr}".lower()
    it = item.get("item", item)
    for l in it.get("links") or []:
        if l.get("kind") == "pr" and str(l.get("ref") or "").lower() == ref:
            return True
        # 12-10: 작업자(dispatch)가 연 PR 은 링크 안 pr 칸에만 있고 --link 목록에도 안 잡힘(항목 210·PR #420)
        if str((l.get("pr") or {}).get("ref") or "").lower() == ref:
            return True
    url = re.compile(rf"github\.com/{re.escape(repo)}/pull/{pr}(?!\d)", re.I)
    return any(url.search(it.get(k) or "") for k in ("title", "description"))


SCAN = 100  # 링크 목록에 안 잡히는 항목을 찾으려 훑는 봇별 최근 항목 수


def linked_approval(repo, pr, kind="merge"):
    """ORCA_BOT_ITEM 없이: 그 PR 을 가리키는 봇 항목에 owner 의 kind 승인 답이 있으면 항목 번호, 없으면 None(12-07 승인 한 번).
    허용 범위(12-10 확대): 그 저장소#번호를 직접 링크·작업자 링크의 PR·제목·본문의 PR 주소로 가리키는 봇 항목의 owner 답만.
    저장소 없는 '#번호' 글자·봇이 쓴 댓글·거절 표현이 섞인 답은 제외. orca 를 못 읽으면 None(지금처럼 카드 길로)"""
    if not (repo and str(pr).isdigit()):
        return None
    bots = _orca_json(["bot", "list"]) or {}
    for bot in bots.get("bots", []):
        name = bot.get("name", "")
        nums = [r.get("number") for r in (_orca_json(["bot", "item", "list", "--bot", name, "--link", f"pr:{repo}#{pr}", "--all"]) or {}).get("items", [])]
        recent = (_orca_json(["bot", "item", "list", "--bot", name, "--all", "--limit", str(SCAN)]) or {}).get("items", [])
        nums += [r.get("number") for r in recent if links_pr(r, repo, pr)]
        for num in dict.fromkeys(n for n in nums if n):
            item = load(num)
            if item and (item.get("item", {}).get("owner") or {}).get("botId") and links_pr(item, repo, pr) and owner_approved(item, kind):
                return num
    return None
