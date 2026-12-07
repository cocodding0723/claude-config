"""unity-run 을 거치지 않은 Unity 실행 판정(unity-guard.sh 가 부름). stdin: 원본 명령.
출력: hook JSON 한 줄(deny 또는 additionalContext), 해당 없으면 빈 출력.
단계 분리는 main_send_guard.segments 재사용. 실행 위치(단계 첫 단어, 감싸는 명령 뒤, -- 뒤)의 Unity 만 봄."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from main_send_guard import segments  # noqa: E402

ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
UNITY = re.compile(r"(Unity\.app/Contents/MacOS/Unity|^\$\{?UNITY(_PATH|_BIN)?\}?)$")
# 뒤에 오는 단어를 그대로 실행하는 접두. 숫자·옵션 인자는 함께 건너뜀
WRAPPERS = {"env", "nohup", "time", "timeout", "gtimeout", "exec", "command", "caffeinate", "nice", "sudo", "then", "do", "!"}
RUN_FLAGS = {"-batchmode", "-runTests", "-executeMethod"}
SHELLS = {"bash", "sh", "zsh"}

DENY = ('unity-run 없이 Unity 배치 직접 실행 — ~/.config/lrm-hubs/unity-run --name "<허브>:<작업>" -- <같은 명령> 으로 실행'
        "(자리 대기와 Accelerator 캐시). 자리를 직접 받은 경우만 앞에 LRM_UNITY_DIRECT=1")
WARN = ('경고: verify.sh 가 unity-run 없이 실행됨 — 배치로 돌면 Unity 자리를 받지 않음. '
        '~/.config/lrm-hubs/unity-run --name "<허브>:<작업>" -- bash Tools/verify/verify.sh … 권장')


def program(seg):
    """접두(대입·감싸는 명령)를 건너뛴 실행 단어의 위치"""
    i, wrapped = 0, False
    while i < len(seg):
        t = seg[i]
        if ASSIGN.match(t):
            i += 1
        elif t.rsplit("/", 1)[-1] in WRAPPERS:
            i, wrapped = i + 1, True
        elif wrapped and (t.startswith("-") or t.replace(".", "").rstrip("smh").isdigit()):
            i += 1
        else:
            break
    return i


def judge(seg):
    """'deny' | 'warn' | None"""
    if "LRM_UNITY_DIRECT=1" in seg:
        return None
    start = program(seg)
    heads = [start] + [i + 1 for i, t in enumerate(seg) if t == "--"]
    warn = None
    for h in heads:
        if h >= len(seg) or any(t.rsplit("/", 1)[-1] == "unity-run" for t in seg[:h]):
            continue
        rest = seg[h:]
        if UNITY.search(rest[0]) and RUN_FLAGS & set(rest):
            return "deny"
        script = next((t for t in rest[1:] if not t.startswith("-")), "") if rest[0] in SHELLS else rest[0]
        if script.endswith("Tools/verify/verify.sh") and not {"--editor", "--help", "-h"} & set(rest) and "-n" not in rest:
            warn = "warn"
    return warn


def main():
    found = {judge(s) for s in segments(sys.stdin.read().replace("\\\n", " "))}
    out = {"hookEventName": "PreToolUse"}
    if "deny" in found:
        out.update(permissionDecision="deny", permissionDecisionReason=DENY)
    elif "warn" in found:
        out["additionalContext"] = WARN
    else:
        return
    print(json.dumps({"hookSpecificOutput": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
