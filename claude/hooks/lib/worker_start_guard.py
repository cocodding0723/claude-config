#!/usr/bin/env python3
"""작업자 기동 검사(PreToolUse 훅, `orca orchestration worker-start`). stdin: hook JSON. 출력: 거부·경고 hook JSON 한 줄, 통과면 빈 출력.
- 거부(중복): --item 항목에 살아 있는 작업자가 있거나, --worktree branch:/path: 작업 공간에 살아 있는 작업자가 있음
- 거부(담당): 코드를 고치지 않는 봇이 게임 저장소에 새 작업 공간 작업자를 띄움 → 담당 봇 안내
- 경고만: 야간(00~07시) 또는 명세 첫머리 [야간 자율], 명령 앞 HANDOFF_OK="사유"
- 통과: --worktree current·명세 첫머리 [읽기 전용], 조회 실패(작업을 막지 않음)
대상: 직접 호출과 hubs/scripts/worker_start.sh(-- 뒤 인자), 한 명령 안 여러 개. 조회는 orca CLI(worker-list 전 쪽·worktree ps·bot item show). 시험은 env WSG_FIXTURE(JSON 파일)로 대체."""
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
READ_ONLY = "[읽기 전용]"  # 명세 첫머리 표시
NIGHT_MARK = "[야간 자율]"  # 명세 첫머리 표시
NIGHT_HOURS = range(0, 7)
LIVE = {"live"}


UNBIND = ("ORCA_TERMINAL_HANDLE",)  # worker-list 가 호출 터미널의 Run 으로 좁히지 않게 뺌
DONE = {"succeeded", "failed", "canceled", "cancelled", "abandoned", "stopped"}


def orca(args):
    fx = os.environ.get("WSG_FIXTURE")
    if fx:
        return json.load(open(fx)).get(" ".join(args))
    env = {k: v for k, v in os.environ.items() if k not in UNBIND}
    try:
        out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=8, env=env).stdout
        return json.loads(out).get("result")
    except Exception:
        return None


SEP = set(";&|\n()`")


def split_cmds(cmd):
    parts, cur, word, i, quote, inword = [], [], "", 0, None, False
    cmd = cmd.replace("\\\n", " ")
    while i < len(cmd):
        c = cmd[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                word += c
        elif quote == '"':
            if c == "\\" and i + 1 < len(cmd) and cmd[i + 1] in '"\\$`':
                word += cmd[i + 1]
                i += 1
            elif c == '"':
                quote = None
            else:
                word += c
        elif c in "'\"":
            quote, inword = c, True
        elif c == "\\" and i + 1 < len(cmd):
            word += cmd[i + 1]
            i += 1
            inword = True
        elif c == "#" and not inword:
            while i < len(cmd) and cmd[i] != "\n":
                i += 1
            continue
        elif c in " \t\r" or c in SEP:
            if inword:
                cur.append(word)
            word, inword = "", False
            if c in SEP:
                parts.append(cur)
                cur = []
        else:
            word += c
            inword = True
        i += 1
    if inword:
        cur.append(word)
    parts.append(cur)
    return [p for p in parts if p]


def parse_one(toks):
    if "--help" in toks:
        return None
    start = None
    for i, t in enumerate(toks):
        if t == "worker-start" and i > 0 and toks[i - 1] == "orchestration":
            start = i + 1
            break
        if t.endswith("worker_start.sh") and "--" in toks[i:]:
            start = toks.index("--", i) + 1
            break
    if start is None:
        return None
    opts, j = {}, start
    while j < len(toks):
        if toks[j].startswith("--") and "=" in toks[j]:
            k, _, v = toks[j][2:].partition("=")
            opts[k] = v
            j += 1
        elif toks[j].startswith("--") and j + 1 < len(toks) and not toks[j + 1].startswith("--"):
            opts[toks[j][2:]] = toks[j + 1]
            j += 2
        else:
            j += 1
    opts["_pre"] = " ".join(toks[:start])
    return opts


HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2[ \t]*(?=\n|$)", re.S)
RAW = re.compile(r"orchestration\s+worker-start|worker_start\.sh\b.*\s--\s", re.S)


def parse(cmd):
    try:
        return [o for o in map(parse_one, split_cmds(HEREDOC.sub("<<HEREDOC", cmd))) if o is not None]
    except ValueError:
        return []


def caller(cwd, trees):
    best = None
    for w in trees or []:
        p = w.get("path") or ""
        if cwd == p or cwd.startswith(p.rstrip("/") + "/"):
            if best is None or len(p) > len(best.get("path", "")):
                best = w
    return best or {}


def live_workers():
    seen = []
    for state in ("active", "retained"):
        cursor = None
        for _ in range(50):
            res = orca(["orchestration", "worker-list", "--terminal-state", state, "--limit", "100"]
                       + (["--cursor", cursor] if cursor else [])) or {}
            seen += [w for w in res.get("workers") or [] if w.get("liveness") in LIVE and w.get("state") not in DONE]
            cursor = res.get("nextCursor")
            if not cursor:
                break
    return seen


def live_paths(workers):
    return {(w.get("workspace") or "").split("::")[-1] for w in workers or [] if w.get("liveness") in LIVE}


def repo_name(sel, trees):
    if not sel:
        return ""
    kind, _, val = sel.partition(":")
    if not val:
        return sel
    if kind == "path":
        val = os.path.normpath(val)
        return next((w.get("repo", "") for w in trees or [] if os.path.normpath(w.get("path", "")) == val),
                    os.path.basename(val))
    if kind == "id":
        return next((w.get("repo", "") for w in trees or [] if w.get("repoId") == val), val)
    return val


def targets(sel, trees, repo):
    if not sel or ":" not in sel:
        return []
    kind, val = sel.split(":", 1)
    if kind == "path":
        val = os.path.normpath(val)
        return [w for w in trees or [] if os.path.normpath(w.get("path", "")) == val] or [{"path": val}]
    if kind == "branch":
        return [w for w in trees or [] if (w.get("branch") or "").removeprefix("refs/heads/") == val
                and (not repo or w.get("repo") == repo)]
    if kind == "id":
        return targets("path:" + val.split("::")[-1], trees, repo)
    if kind == "name":
        return [w for w in trees or [] if w.get("displayName") == val]
    if kind == "identity":
        return [w for w in trees or [] if (w.get("identity") or {}).get("key") == val]
    return []


def check(o, cwd, hour, workers, trees, links_of):
    spec = o.get("spec", "") + " " + o.get("task-title", "")
    sel = o.get("worktree", "")
    night = hour in NIGHT_HOURS or spec.lstrip().startswith(NIGHT_MARK)
    override = "HANDOFF_OK=" in o["_pre"]
    others = [w for w in workers if not o.get("terminal") or w.get("terminal") != o.get("terminal")]
    live = live_paths(others)
    msgs = []
    item = o.get("item") or (re.match(r"\s*항목\s*(\d+)", spec) or [None, None])[1]
    if item:
        links = links_of(item)
        ids = {w.get("dispatchId") for w in others}
        busy = [lk for lk in links if lk.get("kind") == "dispatch" and (lk.get("latest") in ids or lk.get("ref") in ids)]
        if busy:
            msgs.append(f"항목 {item} 에 살아 있는 작업자({busy[0].get('latest') or busy[0].get('ref')})가 있음 — 새로 띄우지 말고 그 작업자에게 send 로 지시")
    me = caller(cwd, trees)
    given = repo_name(o.get("repo"), trees)
    want = given or me.get("repo", "")
    tws = targets(sel, trees, given)
    if ":" in sel and not tws:
        msgs.append(f"대상 {sel} 을 작업 공간 목록에서 못 찾아 검사 못 함 — path:·branch: 로 다시")
    if any("$" in (o.get(k) or "") for k in ("worktree", "repo", "item")):
        msgs.append(f"대상 {sel} 에 변수가 있어 검사 못 함 — 풀린 경로로 다시")
    busy_ws = [w["path"] for w in tws if w.get("path") in live]
    if busy_ws:
        msgs.append(f"작업 공간 {busy_ws[0]} 에 살아 있는 작업자가 있음 — 같은 브랜치에 둘째 작업자 금지")
    tw = next((w for w in tws if w.get("repo") in OWNER_OF), tws[0] if tws else {})
    if sel != "current" and not spec.lstrip().startswith(READ_ONLY):
        bot = me.get("bot")
        repo = tw.get("repo") or want
        if bot in NO_CODE_BOTS and repo in OWNER_OF:
            msgs.append(f"{bot} 은 코드를 고치지 않는 봇 — {repo} 수정 작업은 {OWNER_OF[repo]} 에게 넘김")
    return msgs, night or override


def item_links(n):
    return ((orca(["bot", "item", "show", str(n)]) or {}).get("item") or {}).get("links") or []


def judge(cmd, cwd, hour):
    cmds = parse(cmd)
    if not cmds:
        if RAW.search(cmd) and "--help" not in cmd:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext":
                    "worker-start-guard: 명령 모양(따옴표 안 치환 등) 때문에 중복·담당 검사를 못 함 — 직접 확인"}}
        return None
    workers = live_workers()
    trees = (orca(["worktree", "ps", "--since", "1d"]) or {}).get("worktrees")
    msgs, soft = [], True
    for o in cmds:
        m, s = check(o, cwd, hour, workers, trees, item_links)
        if m:
            msgs += m
            soft = soft and s
    if not msgs:
        return None
    text = "worker-start-guard: " + " / ".join(msgs)
    if soft:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "additionalContext": text + " (야간·예외 표시라 경고만)"}}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": text + ". 꼭 필요하면 명령 앞에 HANDOFF_OK=\"사유\""}}


def main():
    try:
        data = json.load(sys.stdin)
        cmd = (data.get("tool_input") or {}).get("command") or ""
        if "worker-start" not in cmd and "worker_start" not in cmd:
            return
        hour = int(os.environ.get("WSG_HOUR", time.localtime().tm_hour))
        out = judge(cmd, os.path.realpath(data.get("cwd") or os.getcwd()), hour)
        if out:
            print(json.dumps(out, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        print(f"worker-start-guard: 실행 실패 — 통과 처리({e})", file=sys.stderr)


if __name__ == "__main__":
    main()
