#!/usr/bin/env python3
"""작업자 기동 검사(PreToolUse 훅, `orca orchestration worker-start`). stdin: hook JSON. 출력: 거부·경고 hook JSON 한 줄, 통과면 빈 출력.
- 거부(중복): --item 항목에 살아 있는 작업자가 있거나, --worktree branch:/path: 작업 공간에 살아 있는 작업자가 있음
- 거부(담당): 코드를 고치지 않는 봇이 게임 저장소에 새 작업 공간 작업자를 띄움 → 담당 봇 안내
- 경고만: 야간(00~07시) 또는 명세에 '야간'·'자율' 이 있는 자율 작업, 명령 앞 HANDOFF_OK="사유"
- 통과: --worktree current·명세에 '읽기 전용'·'조사만'·'코드 변경 없음', 조회 실패(작업을 막지 않음)
조회는 orca CLI(worker-list·worktree ps·bot item show). 시험은 env WSG_FIXTURE(JSON 파일)로 대체."""
import json
import os
import re
import shlex
import subprocess
import sys
import time

NO_CODE_BOTS = {"개발짱짱짱", "PR리뷰짱짱짱", "논쟁짱짱짱"}
OWNER_OF = {  # 저장소 → 수정 작업 담당
    "LoveRevolutionMaker": "기능 코디네이터(개발짱짱짱이 feature_open 으로 엶) 또는 리팩터링은 설계구조짱짱짱",
    "student_maker_2_generator": "제너레이터짱짱짱",
}
READ_ONLY = ("읽기 전용", "조사만", "코드 변경 없음")
NIGHT_WORDS = ("야간", "자율")
NIGHT_HOURS = range(0, 7)
LIVE = {"live"}


def orca(args):
    fx = os.environ.get("WSG_FIXTURE")
    if fx:
        return json.load(open(fx)).get(" ".join(args))
    try:
        out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=8).stdout
        return json.loads(out).get("result")
    except Exception:
        return None


def parse(cmd):
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    for i in range(len(toks) - 1):
        if toks[i] == "orchestration" and toks[i + 1] == "worker-start":
            pre = toks[:i]
            opts, j, rest = {}, i + 2, toks[i + 2:]
            while j < len(toks):
                t = toks[j]
                if t.startswith("--") and j + 1 < len(toks) and not toks[j + 1].startswith("--"):
                    opts[t[2:]] = toks[j + 1]
                    j += 2
                else:
                    j += 1
            opts["_pre"] = " ".join(pre)
            opts["_rest"] = " ".join(rest)
            return opts
    return None


def caller(cwd, trees):
    best = None
    for w in trees or []:
        p = w.get("path") or ""
        if cwd == p or cwd.startswith(p.rstrip("/") + "/"):
            if best is None or len(p) > len(best.get("path", "")):
                best = w
    return best or {}


def live_paths(workers):
    return {(w.get("workspace") or "").split("::")[-1] for w in workers or [] if w.get("liveness") in LIVE}


def target_path(sel, trees):
    if not sel or ":" not in sel:
        return None
    kind, val = sel.split(":", 1)
    for w in trees or []:
        if kind == "path" and w.get("path") == val:
            return val
        if kind == "branch" and (w.get("branch") or "").removeprefix("refs/heads/") == val:
            return w.get("path")
    return None


def judge(cmd, cwd, hour):
    o = parse(cmd)
    if o is None:
        return None
    spec = o.get("spec", "") + " " + o.get("task-title", "")
    sel = o.get("worktree", "")
    night = hour in NIGHT_HOURS or any(w in spec for w in NIGHT_WORDS)
    override = "HANDOFF_OK=" in o["_pre"]
    workers = (orca(["orchestration", "worker-list"]) or {}).get("workers")
    trees = (orca(["worktree", "ps", "--since", "1d"]) or {}).get("worktrees")
    live = live_paths(workers)
    msgs = []
    item = o.get("item") or (re.search(r"항목\s*(\d+)", spec) or [None, None])[1]
    if item:
        show = orca(["bot", "item", "show", str(item)]) or {}
        links = (show.get("item") or {}).get("links") or []
        ids = {w.get("dispatchId") for w in workers or [] if w.get("liveness") in LIVE}
        busy = [lk for lk in links if lk.get("kind") == "dispatch" and (lk.get("latest") in ids or lk.get("ref") in ids)]
        if busy:
            msgs.append(f"항목 {item} 에 살아 있는 작업자({busy[0].get('latest') or busy[0].get('ref')})가 있음 — 새로 띄우지 말고 그 작업자에게 send 로 지시")
    tp = target_path(sel, trees)
    if tp and tp in live:
        msgs.append(f"작업 공간 {tp} 에 살아 있는 작업자가 있음 — 같은 브랜치에 둘째 작업자 금지")
    if sel != "current" and not any(w in spec for w in READ_ONLY):
        me = caller(cwd, trees)
        bot = me.get("bot")
        repo = (o.get("repo") or "").split(":")[-1] or me.get("repo", "")
        if bot in NO_CODE_BOTS and repo in OWNER_OF:
            msgs.append(f"{bot} 은 코드를 고치지 않는 봇 — {repo} 수정 작업은 {OWNER_OF[repo]} 에게 넘김")
    if not msgs:
        return None
    text = "worker-start-guard: " + " / ".join(msgs)
    if night or override:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "additionalContext": text + " (야간·예외 표시라 경고만)"}}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": text + ". 꼭 필요하면 명령 앞에 HANDOFF_OK=\"사유\""}}


def main():
    try:
        data = json.load(sys.stdin)
        cmd = (data.get("tool_input") or {}).get("command") or ""
        if "worker-start" not in cmd:
            return
        hour = int(os.environ.get("WSG_HOUR", time.localtime().tm_hour))
        out = judge(cmd, os.path.realpath(data.get("cwd") or os.getcwd()), hour)
        if out:
            print(json.dumps(out, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        print(f"worker-start-guard: 실행 실패 — 통과 처리({e})", file=sys.stderr)


if __name__ == "__main__":
    main()
