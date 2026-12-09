"""폴링 판정(12-09). 긴 sleep·셸 대기 루프는 늘 거부, PR 보기·우편 확인은 같은 대상을 30분 안에 3번째부터 거부.
왜: 15일 동안 우편 확인 4,594번·PR 보기 3,267번·sleep 2,835번. 호출마다 누적 문맥(평균 19만 토큰)을 다시 읽음.
대신 할 일: 작업자 보고·worker_done 은 orca 가 깨움, PR·CI 는 orca automations watch-pr, 우편은 check --wait.
CLI: poll_guard.py <상태 파일>  stdin 원본 명령 → 위반이면 hook JSON(deny) 한 줄, 아니면 빈 출력. 통과한 PR·우편 호출은 상태 파일에 기록."""
import json
import os
import re
import sys
import time

SLEEP_MAX = 20          # 초. 서버 기동 대기 같은 짧은 sleep 은 둠
REPEAT_MAX = 2          # 같은 대상을 창 안에서 이만큼까지 허용
WINDOW = 30 * 60
SLEEP = re.compile(r"(?:^|[;&|(\s])sleep\s+(\d+(?:\.\d+)?)([smh]?)\b")
LOOP = re.compile(r"\b(?:while|until)\b[^\n]*?;?\s*do\b.*?\bsleep\b", re.S)
PR = re.compile(r"\bgh\s+pr\s+(?:view|checks|status)\b([^|;&\n]*)")
MAIL = re.compile(r"\borca\s+orchestration\s+(?:check|inbox)\b([^|;&\n]*)")
UNIT = {"": 1, "s": 1, "m": 60, "h": 3600}

WAIT_HINT = ("기다릴 일만 남았으면 턴을 끝낸다. 작업자 보고는 orca 가 깨우고, PR·CI 는 "
             "`orca automations watch-pr <owner/repo#n> --bot PR --prompt '<다음 단계>'`, 우편은 `orca orchestration check --wait` 한 번.")


def deny(why):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                              "permissionDecisionReason": f"poll-guard: {why} {WAIT_HINT}"}}, ensure_ascii=False)


def target(kind, args):
    """같은 대상 판정 키. --watch·--wait 은 한 번에 깨는 대기라 세지 않음(None)"""
    if "--watch" in args or "--wait" in args:
        return None
    if kind == "pr":
        m = re.search(r"(?:^|\s)(?:#?(\d+)|\S*/pull/(\d+))", args)
        return f"pr:{(m.group(1) or m.group(2)) if m else 'cur'}"
    return "mail"


def check(cmd, log, now):
    """(거부 사유 또는 None, 기록할 키 목록)"""
    for n, u in SLEEP.findall(cmd):
        if float(n) * UNIT[u] > SLEEP_MAX:
            return f"sleep {n}{u} 는 {SLEEP_MAX}초 상한을 넘음.", []
    if LOOP.search(cmd):
        return "셸 반복 대기(while/until … sleep)는 막음.", []
    keys = [k for k in ([target("pr", a) for a in PR.findall(cmd)] + [target("mail", a) for a in MAIL.findall(cmd)]) if k]
    recent = [k for k, t in log if now - t < WINDOW]
    for k in keys:
        if recent.count(k) >= REPEAT_MAX:
            what = "같은 PR 상태 보기" if k.startswith("pr:") else "우편 확인"
            return f"{what}가 30분 안에 {REPEAT_MAX + 1}번째.", []
    return None, keys


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    log = []
    try:
        with open(path, encoding="utf-8") as f:
            log = [tuple(json.loads(x)) for x in f if x.strip()]
    except (OSError, ValueError):
        pass
    now = time.time()
    why, keys = check(sys.stdin.read(), log, now)
    if why:
        print(deny(why))
        return
    if keys and path:
        keep = [e for e in log if now - e[1] < WINDOW] + [(k, now) for k in keys]
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in keep)
        os.replace(tmp, path)


if __name__ == "__main__":
    main()
