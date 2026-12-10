"""폴링 판정(12-09). 한 명령의 sleep 합계(for 반복 포함) 20초 초과·while/until sleep 루프는 경고.
우편 확인·PR 보기는 결과가 바뀌지 않은 호출만 셈: 30분 안 같은 결과가 2번 연달아 나온 뒤 3번째에 경고.
왜: 상태를 묻는 호출이 호출마다 누적 문맥(평균 약 20만 토큰)을 다시 읽음. 새 우편·push 뒤 바뀐 상태 확인은 막지 않음.
CLI: poll_guard.py pre|post <상태 파일>  stdin hook JSON → pre 는 위반이면 경고(additionalContext) JSON 한 줄, 실행은 막지 않음, post 는 결과를 상태 파일에 기록."""
import hashlib
import json
import os
import re
import sys
import time

SLEEP_MAX = 20          # 초. 서버 기동 대기 같은 짧은 sleep 은 둠
SAME_MAX = 2            # 같은 결과가 이만큼 연달아 나오면 다음 호출에 경고
WINDOW = 30 * 60
NOTICE_TAIL = 40000     # 새 우편 알림을 찾을 transcript 끝 바이트
SLEEP = re.compile(r"(?:^|[;&|(\s])sleep\s+(\d+(?:\.\d+)?)([smh]?)\b")
FOR = re.compile(r"\bfor\s+\w+\s+in\s+([^;\n]*?)\s*;?\s*do\b(.*?)\bdone\b", re.S)
LOOP = re.compile(r"\b(?:while|until)\b.*?\bdo\b.*?\bsleep\b", re.S)
PR = re.compile(r"\bgh\s+pr\s+(?:view|checks|status)\b([^|;&\n]*)")
MAIL = re.compile(r"\borca\s+orchestration\s+(?:check|inbox)\b([^|;&\n]*)")
NOTICE = re.compile(r"You have \d+ (?:new )?orchestration message|orchestration message\(s\) waiting")
UNIT = {"": 1, "s": 1, "m": 60, "h": 3600}

HINT = {
    "sleep": "대신: 끝나면 알려 주는 명령을 Bash run_in_background 로 돌리고 턴을 끝낸다(완료 알림이 깨움).",
    "pr": "대신: 상태가 바뀔 때 깨우게 `orca automations watch-pr <owner/repo#번호> --bot <봇 이름(orca bot list)> --prompt '<다음 단계>'` 를 걸고 턴을 끝낸다. 한 번 기다리려면 `gh pr checks <번호> --watch`.",
    "mail": "대신: `orca orchestration check --wait` 한 번으로 기다리거나 턴을 끝낸다(작업자 보고·worker_done 은 orca 가 깨움).",
}


def warn(why, kind):
    """막지 않고 안내만(12-10 오너 결정: 경고만). 명령은 그대로 실행됨"""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                              "additionalContext": f"poll-guard 경고: {why} {HINT[kind]}"}}, ensure_ascii=False)


def secs(text):
    return sum(float(n) * UNIT[u] for n, u in SLEEP.findall(text))


def loop_count(items):
    """for 목록 길이. 모르면(변수·명령 치환) None"""
    m = re.fullmatch(r"\{(\d+)\.\.(\d+)\}", items.strip()) or re.fullmatch(r"\$\(\s*seq\s+(?:(\d+)\s+)?(\d+)\s*\)", items.strip())
    if m:
        lo, hi = int(m.group(1) or 1), int(m.group(2))
        return max(hi - lo + 1, 0)
    if "$" in items or "`" in items:
        return None
    return len(items.split())


def sleep_total(cmd):
    """한 명령 안 sleep 합계(for 반복 곱함). 반복 횟수를 모르는 for 안 sleep 은 무한(inf)"""
    total, rest = 0.0, cmd
    for m in FOR.finditer(cmd):
        body = secs(m.group(2))
        if body:
            n = loop_count(m.group(1))
            total += float("inf") if n is None else body * n
        rest = rest.replace(m.group(0), " ")
    return total + secs(rest)


def target(kind, args):
    """같은 대상 판정 키. --watch·--wait 은 한 번에 깨는 대기라 세지 않음(None)"""
    if "--watch" in args or "--wait" in args:
        return None
    if kind == "pr":
        m = re.search(r"(?:^|\s)(?:#?(\d+)|\S*/pull/(\d+))", args)
        return f"pr:{(m.group(1) or m.group(2)) if m else 'cur'}"
    return "mail"


def keys(cmd):
    return [k for k in ([target("pr", a) for a in PR.findall(cmd)] + [target("mail", a) for a in MAIL.findall(cmd)]) if k]


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(path, state):
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def turn_text(line):
    """도구 결과가 아닌 user 줄(사용자 글·알림·봇 이벤트)의 글. 아니면 None"""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    if d.get("type") != "user":
        return None
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        return " ".join(b.get("text", "") for b in c if isinstance(b, dict))
    return None


def woke(transcript, since):
    """마지막 기록 뒤 새 턴(사용자 글·새 우편 알림·봇 이벤트)이 왔는지. transcript 끝만 봄"""
    try:
        if os.path.getmtime(transcript) < since:
            return False
        with open(transcript, "rb") as f:
            f.seek(max(os.path.getsize(transcript) - NOTICE_TAIL, 0))
            tail = f.read().decode("utf-8", "ignore")
    except OSError:
        return False
    if NOTICE.search(tail):
        return True
    for line in reversed(tail.splitlines()[1:]):
        text = turn_text(line)
        if text is None:
            continue
        m = re.search(r'"timestamp"\s*:\s*"([^"]+)"', line)
        if not m:
            return True
        try:
            from datetime import datetime
            return datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp() > since
        except ValueError:
            return True
    return False


def pre(hook, state, now):
    cmd = (hook.get("tool_input") or {}).get("command") or ""
    total = sleep_total(cmd)
    if total > SLEEP_MAX:
        why = "반복 횟수를 모르는 for 안 sleep." if total == float("inf") else f"한 명령 안 sleep 합계 {total:g}초가 상한 {SLEEP_MAX}초를 넘음."
        return warn(why, "sleep")
    if LOOP.search(cmd):
        return warn("셸 반복 대기(while/until … sleep).", "sleep")
    for k in keys(cmd):
        s = state.get(k) or {}
        if s.get("same", 0) >= SAME_MAX and now - s.get("at", 0) < WINDOW:
            if woke(hook.get("transcript_path") or "", s.get("at", 0)):
                continue  # 새 우편 알림·새 이벤트 뒤 확인은 정상 읽기
            kind = "mail" if k == "mail" else "pr"
            what = "우편 확인" if kind == "mail" else f"PR {k[3:]} 상태 보기"
            return warn(f"{what}가 30분 안 같은 결과로 {s['same']}번 연달아 나옴.", kind)
    return None


def post(hook, state, now):
    """결과 지문이 직전과 같으면 same+1, 다르면(새 우편·push 뒤 상태 변화) 1 로 초기화. 빈 우편은 지문 '' 로 같게 셈"""
    cmd = (hook.get("tool_input") or {}).get("command") or ""
    if re.search(r"\bgit\s+push\b", cmd):  # push 뒤 PR 상태는 바뀜: PR 기록 초기화
        for k in [k for k in state if k.startswith("pr:")]:
            del state[k]
        return True
    ks = keys(cmd)
    if not ks:
        return False
    out = hook.get("tool_response")
    text = json.dumps(out, sort_keys=True, ensure_ascii=False) if not isinstance(out, str) else out
    text = re.sub(r"\b\d{4}-\d\d-\d\dT[\d:.]+Z?\b|\b\d+(?:\.\d+)?\s*(?:s|ms|m)\b", "", text)  # 시각·경과 시간은 비교에서 뺌
    finger = hashlib.sha1(text.encode()).hexdigest()
    for k in ks:
        s = state.get(k) or {}
        fresh = now - s.get("at", 0) >= WINDOW or s.get("finger") != finger
        state[k] = {"finger": finger, "same": 1 if fresh else s.get("same", 0) + 1, "at": now}
    return True


def main():
    mode, path = (sys.argv[1:3] + ["", ""])[:2]
    try:
        hook = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    state, now = load(path), time.time()
    if mode == "pre":
        out = pre(hook, state, now)
        if out:
            print(out)
    elif mode == "post" and path and post(hook, state, now):
        save(path, state)


if __name__ == "__main__":
    main()
