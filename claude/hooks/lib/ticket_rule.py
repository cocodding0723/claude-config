"""새 PR 의 티켓 키 검사(오너 12-17 "작업 진행할때 무조건 티켓 발급"). pr_guard.check_create 가 부름.
트래커가 jira <키> 인 저장소만 대상. 브랜치 이름이나 제목에 <키>-<숫자> 가 없으면 거부 사유를 돌려줌."""
import importlib.util
import os
import re

HERE = os.path.dirname(os.path.realpath(__file__))
REASON = ("{repo} 는 Jira {key} 티켓 없이 PR 을 열 수 없음(오너 12-17). 브랜치 이름이나 --title 에 {key}-<번호> 가 없음 — "
          "jira-issue 스킬로 티켓을 먼저 발급하고 제목을 '[{key}-<번호>] …' 로 붙여 다시 실행")


def _tracker_module():
    for d in (os.environ.get("LRM_HUB_SCRIPTS"), os.path.join(HERE, "..", "..", "..", "hubs", "scripts"),
              os.path.expanduser("~/.config/lrm-hubs")):
        p = os.path.join(d or "", "tracker_of.py")
        if d and os.path.isfile(p):
            spec = importlib.util.spec_from_file_location("tracker_of", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def jira_key(repo):
    """trackers.tsv 표에서 저장소의 Jira 키. 표에 없거나 github·읽기 실패면 ''(검사 안 함)"""
    mod = _tracker_module()
    if not mod:
        return ""
    try:
        hit = mod.from_table(repo)
    except (ValueError, OSError):
        return ""
    return hit[1] if hit and hit[0] == "jira" else ""


def title_of(toks):
    for i, t in enumerate(toks):
        if t in ("-t", "--title") and i + 1 < len(toks):
            return toks[i + 1]
        if t.startswith("--title="):
            return t.split("=", 1)[1]
    return ""


def why_missing(repo, branch, toks):
    """통과면 '', 아니면 거부 사유"""
    key = jira_key(repo)
    if not key:
        return ""
    pat = re.compile(rf"(?<![A-Za-z0-9]){key}-\d+", re.I)
    if pat.search(branch or "") or pat.search(title_of(toks)):
        return ""
    return REASON.format(repo=repo, key=key)
