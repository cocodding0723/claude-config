#!/usr/bin/env python3
"""작업 순위(1~4) 조회. unity_res·feature_queue 가 읽음.

Jira 우선순위 칸은 봇이 발급 때 직접 매기므로 쓰지 않음(자기 순위를 자기가 정하는 순환, 12-15 오너 지적).
순위(개발 단계, 12-15 오너 승인)
  1 빌드·테스터를 막는 문제: dev 최신 CI 실패(기계 신호) 중의 fix 브랜치·버그 티켓, 또는 사람이 붙인 `우선` 라벨
  2 현재 스프린트 소속 티켓(스프린트는 사람이 시작)
  3 개발 도구·CI(chore·ci), 그 밖
  4 따로 떨어진 리팩터링·문서(refactor·docs)
라이브 단계(hubs/project_stage.tsv)면 hotfix 브랜치가 맨 위. 작업 이름(브랜치·작업 공간 경로)의 LRM 키로 찾고, 키가 없거나 캐시에 없으면 브랜치 유형으로 보조 판정. 그것도 없으면 0(모름).

사용:
  work_rank.py rank <작업 이름>   순위 한 줄(0 = 모름)
  work_rank.py refresh            Jira 를 다시 읽어 캐시·스프린트 시작일 파일 갱신. 실패면 종료 1, 캐시는 그대로
환경: LRM_WORK_RANK_CACHE(캐시 파일, 기본 ~/.config/lrm-hubs/work-rank.json) LRM_SPRINT_FILE(스프린트 시작일 파일)
      LRM_PROJECT_STAGE(단계 표) LRM_JIRA_CONF·LRM_JIRA_ENV(Jira 주소·인증 파일. board_sweep 과 같은 파일)
"""
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))

# 스프린트 시작일 파일. feature_open.sh·unity_res 가 읽음. Jira 현재 스프린트로 덮어 손으로 고치지 않게 함
SPRINT_FILE = os.environ.get("LRM_SPRINT_FILE") or os.path.expanduser("~/.config/lrm-hubs/sprint-start")
CACHE = os.environ.get("LRM_WORK_RANK_CACHE") or os.path.expanduser("~/.config/lrm-hubs/work-rank.json")
JIRA_CONF = os.environ.get("LRM_JIRA_CONF") or "~/.config/lrm-hubs/qa-bot.json"
JIRA_ENV = os.environ.get("LRM_JIRA_ENV") or "~/.config/lrm-hubs/slack-bot.env"
# 내 담당 + 미배정 미완료
JQL = "project = LRM AND statusCategory != Done AND (assignee = currentUser() OR assignee is EMPTY) ORDER BY updated DESC"
SPRINT_FIELD = "customfield_10020"  # Jira Cloud 기본 스프린트 필드
FIELDS = f"labels,issuetype,{SPRINT_FIELD}"
TTL_S = 1800  # 캐시 수명. 마지막 시도 기준이라 Jira 가 죽어도 30분에 한 번만 다시 부름
LIMIT = 100
# 사용자 전용 맨 앞 라벨. 봇 발급 경로(qa_jira.create·jira-issue issue_check)가 이 라벨을 거부함
OVERRIDE_LABEL = "우선"
# dev 막힘 신호: 게임 저장소 dev 최신 CI 실행 결론
GAME_REPO = os.environ.get("LRM_GAME_REPO", "Basakansoft/LoveRevolutionMaker")
GH = os.environ.get("LRM_GH", "gh")
BUG_TYPES = {"Bug", "버그"}
STAGE_TSV = os.environ.get("LRM_PROJECT_STAGE") or os.path.join(HERE, "..", "project_stage.tsv")
PROJECT = "lrm"  # 키 패턴이 LRM 하나라 단계도 이 프로젝트 줄만 봄
HOTFIX_RE = re.compile(r"(?:^|[\s/])hotfix[/-]")
KEY_RE = re.compile(r"(?<![A-Za-z0-9])LRM-\d+(?!\d)", re.I)  # 밑줄은 경계로 봄(feat_LRM-1_x)
# 키 없을 때 보조. 브랜치 접두어 → 순위
BRANCH_RANK = {"fix": 3, "feat": 3, "feature": 3, "chore": 3, "ci": 3, "refactor": 4, "docs": 4}
FIX_RE = re.compile(r"(?:^|[\s/])fix[/-]")
BRANCH_RE = re.compile(r"(?:^|[\s/])(" + "|".join(BRANCH_RANK) + r")[/-]")


def issue_rank(issue, dev_broken=False):
    f = issue.get("fields") or {}
    kind = (f.get("issuetype") or {}).get("name", "")
    if OVERRIDE_LABEL in (f.get("labels") or []) or (dev_broken and kind in BUG_TYPES):
        return 1
    if any((s or {}).get("state") == "active" for s in f.get(SPRINT_FIELD) or []):
        return 2
    return 3


def sprint_start(issues):
    """현재 스프린트 시작일 YYYYMMDD. 없으면 빈 문자열"""
    for i in issues:
        for s in (i.get("fields") or {}).get(SPRINT_FIELD) or []:
            d = (s or {}).get("startDate") or ""
            if (s or {}).get("state") == "active" and re.match(r"\d{4}-\d{2}-\d{2}", d):
                # UTC 시각이라 현지 날짜로 바꿈(한국 09:00 전 시작이면 전날로 잘림)
                day = datetime.datetime.fromisoformat(d.replace("Z", "+00:00"))
                return (day.astimezone() if day.tzinfo else day).strftime("%Y%m%d")
    return ""


def jira_client():
    """board_sweep.jira_client 와 같은 파일·규칙. 설정·인증 없으면 None"""
    sys.path.insert(0, HERE)
    import qa_jira
    try:
        with open(os.path.expanduser(JIRA_CONF), encoding="utf-8") as f:
            conf = json.load(f).get("jira") or {}
        env = {}
        with open(os.path.expanduser(JIRA_ENV), encoding="utf-8") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                key = key.removeprefix("export ").strip()
                if key.startswith("JIRA_"):
                    env[key] = value.strip().strip('"').strip("'")
    except (OSError, ValueError, AttributeError):
        return None
    client = qa_jira.Jira(conf, env.get("JIRA_EMAIL", ""), env.get("JIRA_TOKEN", ""))
    return client if client.ready else None


def load(path=None):
    try:
        with open(path or CACHE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("ranks"), dict) else {"ranks": {}}
    except (OSError, ValueError):
        return {"ranks": {}}


def save(data, path=None):
    path = path or CACHE
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".work-rank.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def write_sprint(day, path=None):
    """시작일이 바뀌었을 때만 파일을 씀"""
    path = path or SPRINT_FILE
    try:
        with open(path, encoding="utf-8") as f:
            if f.read().strip() == day:
                return False
    except OSError:
        pass
    # feature_open.sh·unity_res 가 빈 파일을 읽지 않게 바꿔치기로 씀
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".sprint-start.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(day + "\n")
    os.replace(tmp, path)
    return True


def dev_broken(run=subprocess.run):
    """dev 최신 CI 실행이 실패면 True. 조회 실패는 False(막힘으로 보지 않음)"""
    try:
        out = run([GH, "run", "list", "-R", GAME_REPO, "--branch", "dev", "--limit", "1", "--json", "conclusion"],
                  capture_output=True, text=True, timeout=30).stdout
        return any(r.get("conclusion") == "failure" for r in json.loads(out or "[]"))
    except Exception:  # noqa: BLE001
        return False


def refresh(client=None, path=None, now=None, sprint_path=None, broken=None):
    """Jira → 캐시. 성공 True. 실패해도 시도 시각은 남겨 TTL 동안 다시 부르지 않음(대기 루프가 5초마다 부름)"""
    data = load(path)
    data["tried"] = now or time.time()
    ok = False
    try:
        client = client or jira_client()
        if client:
            issues = client.search(JQL, FIELDS, limit=LIMIT)
            br = dev_broken() if broken is None else broken
            data.update(ranks={i["key"].upper(): issue_rank(i, br) for i in issues if i.get("key")}, dev_broken=br,
                        sprint=sprint_start(issues), fetched=data["tried"],
                        truncated=len(issues) >= LIMIT)  # 한 쪽만 읽음. 최근 갱신순
            if data["sprint"]:
                write_sprint(data["sprint"], sprint_path)
            ok = True
    except Exception:  # noqa: BLE001 — 네트워크·인증 오류 모두 마지막 값 유지
        ok = False
    try:
        save(data, path)
    except OSError:
        pass
    return ok


def cached(path=None, now=None):
    data = load(path)
    if (now or time.time()) - float(data.get("tried") or 0) < TTL_S:
        return data
    # 한 프로세스만 갱신. 잠금을 못 만들거나(캐시 폴더 쓰기 불가) 남이 쥐고 있으면 지금 값 그대로
    try:
        fd = os.open((path or CACHE) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return data
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return data
    try:
        refresh(path=path, now=now)
        return load(path)
    finally:
        os.close(fd)


def branch_rank(name):
    m = BRANCH_RE.search(name)
    return BRANCH_RANK[m.group(1)] if m else 0


def stage(project=PROJECT, path=None):
    """dev | live. 표에 없으면 dev"""
    try:
        with open(path or STAGE_TSV, encoding="utf-8") as f:
            rows = [ln.rstrip("\n").split("\t") for ln in f if ln.strip() and not ln.startswith("#")]
    except OSError:
        return "dev"
    return next((r[1] for r in rows if len(r) > 1 and r[0] == project), "dev")


def rank(name, data=None, stage_of=stage, fallback=True):
    """작업 이름 → 순위 1~4, 모르면 0. 키가 여럿이면 가장 높은 순위. 라이브 단계 hotfix 는 무조건 1. fallback=False 면 브랜치 보조 판정 안 함"""
    if HOTFIX_RE.search(name) and stage_of() == "live":
        return 1
    data = cached() if data is None else data
    found = [data["ranks"][k.upper()] for k in KEY_RE.findall(name) if k.upper() in data["ranks"]]
    b = branch_rank(name)
    if data.get("dev_broken") and FIX_RE.search(name):
        return 1
    if found:
        # 스프린트 밖 리팩터링·문서 티켓은 따로 떨어진 일(4)
        return 4 if min(found) == 3 and b == 4 else min(found)
    return b if fallback else 0


def main(argv):
    if argv[:1] == ["rank"] and len(argv) == 2:
        print(rank(argv[1]))
        return 0
    if argv == ["refresh"]:
        return 0 if refresh() else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
