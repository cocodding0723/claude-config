#!/usr/bin/env python3
"""PR 봇 예약 실행의 사전 검사(orca automations --precheck). GitHub connector 없이 gh 로 내 열린 PR 을 보고,
지난 검사 뒤 새로 생긴 일(CI 실패·충돌·리뷰/댓글 증가)이 있을 때만 종료 0 → 봇이 깨어남. 없으면 종료 1 → 이번 회차 건너뜀(토큰 0).
깨어날 일은 할 일 파일(JSON)에 남기고 봇은 그 파일만 읽음. 같은 상태는 한 번만 알림(상태 파일).

사용: pr_bot_precheck.py [--repo owner/repo ...] [--state 파일] [--out 파일]
환경: LRM_PR_BOT_REPOS(쉼표 구분, 기본 Basakansoft/LoveRevolutionMaker), LRM_GH(gh 실행 파일)"""
import argparse
import json
import os
import subprocess
import sys

HUB = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
DEF_REPOS = os.environ.get("LRM_PR_BOT_REPOS", "Basakansoft/LoveRevolutionMaker").split(",")
# 취소·건너뜀은 실패 아님(재실행 전 취소된 회차가 오탐을 냄)
FAIL = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
FIELDS = "number,title,url,headRefName,headRefOid,mergeable,statusCheckRollup,reviews,comments"


def open_prs(repo):
    out = subprocess.run([os.environ.get("LRM_GH", "gh"), "pr", "list", "-R", repo, "--author", "@me", "--state", "open",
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


def is_bot(author):
    a = author or {}
    login = a.get("login") or ""
    return bool(a.get("is_bot")) or a.get("type") == "Bot" or login.endswith("[bot]") or login == "github-actions"


def signals(pr):
    """PR 하나의 현재 신호. 키가 바뀌면 새 일"""
    failed = sorted(n for n, c in latest_checks(pr.get("statusCheckRollup")).items()
                    if (c.get("conclusion") or c.get("state") or "").upper() in FAIL)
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
    first = not state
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
            new_state[key] = cur
            items = [] if first else news(state.get(key), cur)  # 첫 실행은 기준선만 저장(옛 일로 깨우지 않음)
            if items:
                todo.append({"pr": key, "title": pr["title"], "url": pr["url"], "branch": pr["headRefName"], "new": items})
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
