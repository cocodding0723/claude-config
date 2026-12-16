#!/usr/bin/env python3
"""PR 봇 예약 실행의 사전 검사(orca automations --precheck). GitHub connector 없이 gh 로 열린 PR 전부(작성자 무관)와
dev 브랜치 최신 커밋 CI 를 보고, 지난 검사 뒤 새로 생긴 일(CI 실패·충돌·리뷰/댓글 증가·검사 경고)이 있을 때만 종료 0 → 봇이 깨어남. 없으면 종료 1 → 이번 회차 건너뜀(토큰 0).
깨어날 일은 할 일 파일(JSON)에 남기고 봇은 그 파일만 읽음. 같은 상태는 한 번만 알림(상태 파일).

사용: pr_bot_precheck.py [--repo owner/repo ...] [--state 파일] [--out 파일]
환경: LRM_PR_BOT_REPOS(쉼표 구분, 기본 Basakansoft/LoveRevolutionMaker), LRM_GH(gh 실행 파일)"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import draft_gate  # noqa: E402

HUB = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
DEF_REPOS = os.environ.get("LRM_PR_BOT_REPOS", "Basakansoft/LoveRevolutionMaker").split(",")
# 취소·건너뜀은 실패 아님(재실행 전 취소된 회차가 오탐을 냄)
FAIL = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
# 검사 통과여도 annotation 으로 다는 경고(예: Principle Guard)를 모음
WARN_LEVELS = {"warning", "failure"}
SKIP_RUN = {"cancelled", "skipped"}
# 러너 소음. (path 와 같음, 메시지 포함 문구) 중 하나라도 맞으면 제외
NOISE = [("path", ".github"), ("msg", "Node.js 20 is deprecated"), ("msg", "is deprecated. The following actions")]
FIELDS = "number,title,url,author,headRefName,headRefOid,isDraft,mergeable,statusCheckRollup,reviews,comments"
DEV = os.environ.get("LRM_PR_BOT_DEV", "dev")


def open_prs(repo):
    out = subprocess.run([os.environ.get("LRM_GH", "gh"), "pr", "list", "-R", repo, "--state", "open",
                          "--json", FIELDS, "--limit", "50"], capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise RuntimeError(out.stderr.strip()[:200])
    return json.loads(out.stdout or "[]")


def latest_checks(rollup):
    """체크 이름별 최신 결과만. 같은 head 의 재실행이 이전 회차를 덮음"""
    last = {}
    for c in rollup or []:
        name = c.get("name") or c.get("context") or "?"
        when = c.get("completedAt") or c.get("startedAt") or ""
        if name not in last or when >= last[name][0]:
            last[name] = (when, c)
    return {n: c for n, (_, c) in last.items()}


def gh_json(path):
    out = subprocess.run([os.environ.get("LRM_GH", "gh"), "api", path], capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise RuntimeError(out.stderr.strip()[:200])
    return json.loads(out.stdout or "null")


def latest_runs(runs):
    """체크 이름별 최신 run. 취소·건너뜀 제외"""
    last = {}
    for r in runs or []:
        if (r.get("conclusion") or "").lower() in SKIP_RUN:
            continue
        when = r.get("completed_at") or r.get("started_at") or ""
        if r["name"] not in last or when >= last[r["name"]][0]:
            last[r["name"]] = (when, r)
    return [r for _, r in last.values()]


def is_noise(a):
    for kind, val in NOISE:
        if kind == "path" and (a.get("path") or "") == val:
            return True
        if kind == "msg" and val in (a.get("message") or ""):
            return True
    return False


def warn_key(check, a):
    """체크명|path|line|메시지 해시. 같은 경고는 같은 키"""
    h = hashlib.sha1((a.get("message") or "").encode()).hexdigest()[:10]
    return f"{check}|{a.get('path')}|{a.get('start_line')}|{h}"


def warnings(runs, fetch):
    """최신 run 의 경고 annotation 키 목록. fetch(run_id) → annotation 목록"""
    keys = set()
    for r in latest_runs(runs):
        if not (r.get("output") or {}).get("annotations_count"):
            continue
        for a in fetch(r["id"]) or []:
            if a.get("annotation_level") in WARN_LEVELS and not is_noise(a):
                keys.add(warn_key(r["name"], a))
    return sorted(keys)


def commit_runs(repo, sha):
    return gh_json(f"repos/{repo}/commits/{sha}/check-runs?per_page=100").get("check_runs")


def fetch_warnings(repo, sha, runs=None):
    runs = commit_runs(repo, sha) if runs is None else runs
    return warnings(runs, lambda rid: gh_json(f"repos/{repo}/check-runs/{rid}/annotations?per_page=100"))


def dev_signals(sha, runs, fetch):
    """dev 최신 커밋 신호. PR 신호와 같은 모양(충돌·댓글 없음)"""
    failed = sorted(r["name"] for r in latest_runs(runs) if (r.get("conclusion") or "").upper() in FAIL)
    return {"head": sha[:12], "conflict": False, "failed": failed, "talk": 0, "warns": warnings(runs, fetch)}


def dev_todo(repo):
    """(키, 신호, sha). dev 브랜치 없으면 None"""
    try:
        sha = gh_json(f"repos/{repo}/commits/{DEV}")["sha"]
    except RuntimeError as e:
        if "404" in str(e) or "No commit found" in str(e):
            return None
        raise
    fetch = lambda rid: gh_json(f"repos/{repo}/check-runs/{rid}/annotations?per_page=100")  # noqa: E731
    return f"{repo}@{DEV}", dev_signals(sha, commit_runs(repo, sha), fetch), sha


def is_bot(author):
    a = author or {}
    login = a.get("login") or ""
    return bool(a.get("is_bot")) or a.get("type") == "Bot" or login.endswith("[bot]") or login == "github-actions"


def signals(pr):
    """PR 하나의 현재 신호. 키가 바뀌면 새 일"""
    failed = sorted(draft_gate.real_fails([n for n, c in latest_checks(pr.get("statusCheckRollup")).items()
                                           if (c.get("conclusion") or c.get("state") or "").upper() in FAIL], pr.get("isDraft")))
    talk = [x for x in (pr.get("reviews") or []) + (pr.get("comments") or []) if not is_bot(x.get("author"))]
    return {"head": pr["headRefOid"][:12], "conflict": pr.get("mergeable") == "CONFLICTING",
            "failed": failed, "talk": len(talk)}


def news(prev, cur):
    """이전 대비 새로 생긴 일 목록"""
    out = []
    if cur["conflict"] and not (prev and prev["conflict"] and prev["head"] == cur["head"]):
        out.append("충돌")
    if cur["failed"] and not (prev and prev["head"] == cur["head"] and prev["failed"] == cur["failed"]):
        out.append("CI 실패: " + ", ".join(cur["failed"][:5]))
    # 이전 상태에 warns 가 없으면(기능 도입 전) 기준선으로만 씀
    seen = (prev or {}).get("warns", cur.get("warns") if prev else [])
    fresh = sorted(set(cur.get("warns") or []) - set(seen or []))
    by_check = {}
    for k in fresh:
        check, path, line, _ = k.rsplit("|", 3)
        by_check.setdefault(check, []).append(f"{path}:{line}")
    for check, locs in by_check.items():
        out.append(f"검사 경고: {check} {len(locs)}건 ({' '.join(locs[:5])})")
    if cur["talk"] > (prev["talk"] if prev else 0):
        out.append(f"리뷰·댓글 {cur['talk'] - (prev['talk'] if prev else 0)}건 새로")
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", action="append", help="대상 저장소(반복). 기본 LRM_PR_BOT_REPOS")
    p.add_argument("--state", default=os.path.join(HUB, "pr-bot-state.json"))
    p.add_argument("--out", default=os.path.join(HUB, "pr-bot-todo.json"))
    a = p.parse_args(argv)
    try:
        state = json.load(open(a.state))
    except (OSError, ValueError):
        state = {}
    todo, new_state = [], {}
    for repo in a.repo or DEF_REPOS:
        try:
            prs = open_prs(repo.strip())
        except Exception as e:  # gh 실패는 건너뜀(다음 회차 재시도)
            print(f"gh 실패 {repo}: {e}", file=sys.stderr)
            return 1
        for pr in prs:
            key = f"{repo}#{pr['number']}"
            cur = signals(pr)
            try:
                cur["warns"] = fetch_warnings(repo.strip(), pr["headRefOid"])
            except Exception as e:  # 경고 조회 실패는 이전 값 유지(사라진 것으로 보고 다시 알리지 않게)
                print(f"경고 조회 실패 {key}: {e}", file=sys.stderr)
                cur["warns"] = (state.get(key) or {}).get("warns") or []
            new_state[key] = cur
            # 첫 실행·처음 보는 키는 기준선만 저장(도입 직후 옛 일로 몰아 깨우지 않음)
            items = news(state[key], cur) if key in state else []
            if items:
                todo.append({"pr": key, "author": (pr.get("author") or {}).get("login"), "title": pr["title"],
                             "url": pr["url"], "branch": pr["headRefName"], "new": items})
        try:
            dev = dev_todo(repo.strip())
        except Exception as e:  # dev 조회 실패는 이전 상태 유지
            print(f"dev 조회 실패 {repo}: {e}", file=sys.stderr)
            dev = None
            old = state.get(f"{repo}@{DEV}")
            if old:
                new_state[f"{repo}@{DEV}"] = old
        if dev:
            key, cur, sha = dev
            new_state[key] = cur
            items = news(state[key], cur) if key in state else []
            if items:
                todo.append({"pr": key, "branch": DEV, "sha": sha, "new": items})
    tmp = a.state + ".tmp"
    json.dump(new_state, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, a.state)
    if not todo:
        return 1
    json.dump(todo, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(f"새 일 {len(todo)}건 → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
