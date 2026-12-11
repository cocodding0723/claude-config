"""시안·비주얼 전달 검수 판정 검사(12-11 항목 629). 오너는 봇 항목 댓글·bot reply 의 아티팩트 링크·그림으로 시안을 봄.
12-08 오너 규칙(시안은 gpt-6-astra 가 시각 검수) 을 확인하는 장치가 없어 작성 세션 자체 검수만 거친 시안이 그대로 갔음.

대상: `orca bot item comment|set|link`·`orca bot reply` 중 claude.ai 아티팩트 링크나 그림 첨부(--file)가 있는 것.
통과: 명령 앞 `VISUAL_REVIEW=<판정 json>` 이 board-done check_review 를 통과하고 reviewer_model 이 astra 계열,
      reviewer_session 이 author_session 과 다름. 또는 `NOT_MOCKUP="<사유>"`(사유를 visual-review-skips.jsonl 에 남김).
자동 제외: '변경 문서:' 줄의 링크(doc-kit 변경 문서), 이름·경로가 스크린샷·녹화인 첨부.
CLI: stdin hook JSON → 거부면 hook JSON 한 줄, 통과면 빈 출력."""
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
BOARD_DONE = os.environ.get("BOARD_DONE") or os.path.join(HERE, "..", "..", "..", "board", "bin", "board-done")
HUB = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
SKIPS = "visual-review-skips.jsonl"
REVIEWER = "astra"  # 12-08 오너 규칙: 시안 시각 검수 모델(gpt-6-astra 계열)
LINK = re.compile(r"https://claude\.ai/(?:code/)?artifact/[\w\-]+")
DOC_LINE = re.compile(r"변경 문서\s*[:：]")
IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|svg|mp4|mov|html?)$", re.I)
CAPTURE = re.compile(r"(screenshot|스크린샷|recording|녹화|capture|캡처|screen-?rec)", re.I)
SUBS = (("item", "comment"), ("item", "set"), ("item", "link"), ("reply",))
ORCA = {"orca", "$ORCA_CLI_COMMAND", "${ORCA_CLI_COMMAND}"}
FIX = ("gpt-6-astra 다른 세션이 시안을 시각 검수해 판정 json {verdict, reviewer_model, reviewer_session, author_model, author_session} 을 쓰고 "
       "명령 앞에 VISUAL_REVIEW=<json 경로> 를 붙일 것. 시안이 아니면 NOT_MOCKUP=\"<사유>\" 를 붙임")


def deny(why):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                              "permissionDecisionReason": f"시안 검수 판정 확인 실패: {why} — {FIX}"}}, ensure_ascii=False)


def segments(cmd):
    """명령을 ; && || | 줄바꿈으로 나눈 토큰 목록들. 해석 실패는 []"""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|\n")
        lex.whitespace = " \t\r"  # 줄바꿈은 공백이 아니라 구분자(여러 줄 명령의 둘째 줄 orca 를 놓치지 않게)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        return []
    out, cur = [], []
    for t in toks:
        if t and set(t) <= set(";&|\n"):
            out.append(cur); cur = []
        else:
            cur.append(t)
    return out + [cur]


def target(toks):
    """(환경 값 dict, orca bot 뒤 인자) 또는 None"""
    env, i = {}, 0
    while i < len(toks) and (re.match(r"^[A-Za-z_]\w*=", toks[i]) or toks[i] in ("env", "command")):
        if "=" in toks[i]:
            k, v = toks[i].split("=", 1); env[k] = v
        i += 1
    rest = toks[i:]
    if len(rest) < 3 or os.path.basename(rest[0]) not in ORCA and rest[0] not in ORCA or rest[1] != "bot":
        return None
    args = rest[2:]
    return (env, args) if any(tuple(args[:len(s)]) == s for s in SUBS) else None


def visuals(args):
    """전달하는 시안 후보: 아티팩트 링크(변경 문서 줄 제외)·그림 첨부(스크린샷·녹화 제외)"""
    texts, files = [], []
    for i, t in enumerate(args):
        val = args[i + 1] if i + 1 < len(args) else ""
        if t in ("--text", "--note", "--reason", "--url", "--link"):
            texts.append(val)
        elif t.startswith("--text="):
            texts.append(t.split("=", 1)[1])
        elif t == "--text-file" and val and val != "-":
            try:
                texts.append(open(val, encoding="utf-8").read())
            except OSError:
                pass
        elif t == "--file" and val:
            files.append(val)
        elif LINK.search(t):
            texts.append(t)
    links = [m for x in texts for ln in x.splitlines() if not DOC_LINE.search(ln) for m in LINK.findall(ln)]
    return links + [f for f in files if IMAGE.search(f) and not CAPTURE.search(f)]


def board_done():
    loader = importlib.machinery.SourceFileLoader("board_done", BOARD_DONE)
    spec = importlib.util.spec_from_loader("board_done", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def review_why(path):
    """판정 json 검사. 통과면 None"""
    if not os.path.isfile(path):
        return f"판정 파일 없음({path})"
    bd = board_done()
    bd.GATE.update(risk=[], notes=[])
    why = bd.check_review(path)
    if why:
        return why
    d = json.loads(open(path, encoding="utf-8").read())
    if REVIEWER not in str(d.get("reviewer_model") or "").lower():
        return f"검수 모델이 astra 계열 아님({d.get('reviewer_model')})"
    rs, as_ = (str(d.get(k) or "").strip() for k in ("reviewer_session", "author_session"))
    if not rs or not as_:
        return "reviewer_session·author_session 없음"
    if rs == as_:
        return f"작성 세션이 자체 검수함({rs})"
    return None


def log_skip(reason, items):
    try:
        with open(os.path.join(HUB, SKIPS), "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "reason": reason, "items": items[:5]}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def judge(cmd):
    for toks in segments(cmd):
        hit = target(toks)
        if not hit:
            continue
        env, args = hit
        items = visuals(args)
        if not items:
            continue
        skip = env.get("NOT_MOCKUP", "").strip()
        if skip:
            log_skip(skip, items)
            continue
        path = env.get("VISUAL_REVIEW", "").strip()
        why = review_why(os.path.expanduser(path)) if path else f"VISUAL_REVIEW 없음({', '.join(items[:2])})"
        if why:
            return deny(why)
    return ""


def main():
    try:
        cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    except ValueError:
        return 0
    out = judge(cmd) if "bot" in cmd else ""
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
