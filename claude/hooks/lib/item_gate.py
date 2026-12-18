"""오너 질문·항목 글 검사(12-16 항목 776). item-ask-guard.sh 가 부름. stdin: 원본 명령 → 거부면 hook JSON 한 줄.
막는 곳: `bot item set N --status needs-you|--ask`(검토 자료 없음·화면 질문인데 전·후 그림 없음), 항목 글 속 로컬 경로.
막지 않는 곳: 다른 명령·항목 조회 실패(야간 진행을 막지 않음)."""
import json
import os
import shlex
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "hubs", "scripts"))
import owner_gate  # noqa: E402

TEXT_FLAGS = {"--text", "--comment", "--description", "--ask", "--option", "--done-means", "--title", "--note", "--reason"}


def items(cmd):
    """명령 속 `bot item <하위> <번호> …` 들 [(하위, 번호, {플래그: [값]})]"""
    out = []
    for part in re.split(r"(?:;|&&|\|\||\n)", cmd):
        try:
            toks = shlex.split(part)
        except ValueError:
            continue
        for i in range(len(toks) - 2):
            if toks[i] == "bot" and toks[i + 1] == "item":
                sub, rest = toks[i + 2], toks[i + 3:]
                num = rest[0] if rest and rest[0].isdigit() else ""
                flags = {}
                for j, t in enumerate(rest[:-1]):
                    if t.startswith("--"):
                        flags.setdefault(t, []).append(rest[j + 1])
                out.append((sub, num, flags))
    return out


def why(cmd, events_of):
    for sub, num, flags in items(cmd):
        texts = [v for f, vs in flags.items() if f in TEXT_FLAGS for v in vs]
        paths = [p for t in texts for p in owner_gate.local_paths(t)]
        if paths:
            return (f"항목 글에 로컬 경로({paths[0]})가 있음 — 오너 휴대폰에서 열리지 않음. 그림·녹화·HTML 은 --file 로 붙이고, "
                    "문서는 claude.ai 문서 링크로 바꿔 다시 실행")
        asking = sub == "set" and num and ("--ask" in flags or "needs-you" in flags.get("--status", []))
        # 허용 범위(12-18 오너): 같은 명령의 --file 첨부도 검토 자료로 인정
        if not asking or "--file" in flags:
            continue
        try:
            events = events_of(num)
        except Exception:  # noqa: BLE001  조회 실패는 통과(작업을 막지 않음)
            continue
        own = " ".join(flags.get("--comment", []))  # 같은 명령의 --comment 에 보고 링크를 실으면 그것도 인정
        if own and owner_gate.REPORT.search(own):
            events = events + [{"kind": "commented", "actor": {"kind": "bot"}, "at": 1 << 62, "data": {"text": own}}]
        w = owner_gate.ask_why(events, " ".join(flags.get("--ask", [])) + " " + own)
        if w:
            return f"항목 {num} 오너 질문 전 자료 부족: {w}"
    return ""


def main():
    try:
        import item_asked
        ev = item_asked.events_of
    except ImportError:
        return 0
    w = why(sys.stdin.read(), ev)
    if w:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": w}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
