"""봇 항목에 이미 답한 질문을 다시 거는 명령 거부(12-09 항목 453: 같은 질문 세 번 재게시).
질문을 건 대화방과 답이 도착하는 대화방이 달라 모델이 답을 못 보고 다시 묻는 일을 명령 단계에서 막음.
판정 원천은 항목 이벤트(hubs/scripts/item_asked.py). CLI: stdin 원본 명령 → 이미 답했으면 hook JSON(deny) 한 줄, 아니면 빈 출력.
조회 실패·형식 밖 명령은 통과."""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "hubs", "scripts"))


def asks(cmd: str) -> list:
    """명령 속 `… bot item set <번호> … --ask <질문>` 들 [(번호, 질문)]"""
    out = []
    for part in re.split(r"(?:;|&&|\|\||\n)", cmd):
        try:
            toks = shlex.split(part)
        except ValueError:
            continue
        for i in range(len(toks) - 3):
            if toks[i + 1:i + 3] == ["item", "set"] and toks[i] == "bot" and i + 3 < len(toks):
                rest = toks[i + 3:]
                num = rest[0]
                q = next((rest[j + 1] for j, t in enumerate(rest[:-1]) if t == "--ask"), "")
                if num.isdigit() and q:
                    out.append((num, q))
    return out


def main() -> int:
    try:
        import item_asked
    except ImportError:
        return 0
    for num, q in asks(sys.stdin.read()):
        try:
            ans = item_asked.answer_of(item_asked.events_of(num), q)
        except Exception:  # 조회 실패는 통과(작업을 막지 않음)
            continue
        if ans:
            why = (f"항목 {num} 의 같은 질문에 오너가 이미 답함: \"{ans[:120]}\". 다시 걸지 말고 그 답대로 진행. "
                   f"상황이 바뀌어 새로 물어야 하면 질문 문장을 바꿔 무엇이 달라졌는지 드러나게 함")
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": why}}, ensure_ascii=False))
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
