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
# 조회만 하고 끝나는 인자. 에디터를 띄우지 않으므로 통과
QUERY_FLAGS = {"-version", "-help", "--version", "--help"}
# 번들 ID·앱 이름으로 끄면 떠 있는 Unity 중 아무거나 하나가 꺼짐(12-09 cunner 를 끄려다 skimmer 가 꺼짐)
QUIT_BY_NAME = re.compile(r"osascript\b.*\bquit\s+app\s+(id\s+\S*com\.unity3d|\S*\"?Unity\b)", re.I | re.S)
SHELLS = {"bash", "sh", "zsh"}

DENY = ('unity-run 없이 Unity 배치 직접 실행 — ~/.config/lrm-hubs/unity-run --name "<허브>:<작업>" -- <같은 명령> 으로 실행'
        "(자리 대기와 Accelerator 캐시). 자리를 직접 받은 경우만 앞에 LRM_UNITY_DIRECT=1")
DENY_GUI = ('unity-run 없이 Unity 에디터 실행(open·직접 실행) — 슬롯 밖 에디터는 자리 계산에서 빠져 메모리 사고(12-09 42GB). '
            '~/.config/lrm-hubs/unity-run --name "<허브>:<작업>" -- "$UNITY" -projectPath "$PWD" 를 백그라운드로 실행'
            '(open 명령을 그대로 넘겨도 unity-run 이 바이너리 직접 실행으로 바꿈). 자리를 직접 받은 경우만 앞에 LRM_UNITY_DIRECT=1')
DENY_QUIT = ("osascript 로 앱 이름·번들 ID(com.unity3d…)로 Unity 끄기 금지 — 떠 있는 Unity 중 아무거나 하나가 꺼짐. "
             "pid 로 끄기: pgrep -f -- '-projectPath <작업 공간 경로>' 로 찾아 kill <pid>")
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


def opens_unity(rest):
    """open … Unity.app … 형태. -a Unity 처럼 이름만 준 경우도 포함"""
    if not rest or rest[0].rsplit("/", 1)[-1] != "open":
        return False
    args = rest[1:rest.index("--args")] if "--args" in rest else rest[1:]
    return any(re.search(r"Unity\.app/?$", t) or (prev in ("-a", "-na", "-ga", "-gna", "-nga") and t == "Unity")
               for prev, t in zip([""] + args, args))


def judge(seg):
    """'deny' | 'gui' | 'warn' | None"""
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
        # 12-09: 슬롯 밖 GUI 에디터가 자리 계산에서 빠져 메모리 고갈. 허용 범위: unity-run 뒤·LRM_UNITY_DIRECT=1·조회 인자(-version 등)만
        if opens_unity(rest) or (UNITY.search(rest[0]) and not QUERY_FLAGS & set(rest)):
            return "gui"
        script = next((t for t in rest[1:] if not t.startswith("-")), "") if rest[0] in SHELLS else rest[0]
        if script.endswith("Tools/verify/verify.sh") and not {"--editor", "--help", "-h"} & set(rest) and "-n" not in rest:
            warn = "warn"
    return warn


def main():
    raw = sys.stdin.read()
    found = {judge(s) for s in segments(raw.replace("\\\n", " "))}
    out = {"hookEventName": "PreToolUse"}
    # 끄기 자체는 막지 않음. 이름·번들 ID 로 고르는 방식만 거부하고 kill <pid> 안내
    if QUIT_BY_NAME.search(raw):
        out.update(permissionDecision="deny", permissionDecisionReason=DENY_QUIT)
    elif "deny" in found:
        out.update(permissionDecision="deny", permissionDecisionReason=DENY)
    elif "gui" in found:
        out.update(permissionDecision="deny", permissionDecisionReason=DENY_GUI)
    elif "warn" in found:
        out["additionalContext"] = WARN
    else:
        return
    print(json.dumps({"hookSpecificOutput": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
