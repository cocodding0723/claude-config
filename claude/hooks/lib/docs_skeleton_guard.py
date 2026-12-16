"""PreToolUse(Claude Docs batch): 새 문서(container.create)가 docs_skeleton.py new 의 골격인지 확인, 아니면 거부.
손으로 짠 Claude 문서가 doc-kit 절 구성 없이 게시되던 사고(12-16 항목 774).
골격 판정: pending 블록 의도가 skeletons.json 한 종류의 절 의도와 순서까지 같음.
문서 종류 밖 문서(사용자가 자유 문서를 직접 요청)는 opId 를 'doc-kit-free:사유'(5자 이상)로."""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SPEC = os.environ.get("DOCS_SKELETONS") or os.path.normpath(
    os.path.join(HERE, "..", "..", "..", "skills", "doc-kit", "templates", "docs", "skeletons.json"))
SKELETON = os.path.normpath(os.path.join(os.path.dirname(SPEC), "..", "..", "scripts", "docs_skeleton.py"))
FREE = "doc-kit-free:"


def intents(blocks):
    keys = sorted((k for k in blocks if k[:1] == "s" and k[1:].isdigit()), key=lambda k: int(k[1:]))
    return [blocks[k].get("intent") for k in keys if (blocks[k] or {}).get("type") == "pending"]


def kind_of(create, spec):
    got = intents(((create.get("doc") or {}).get("blocks")) or {})
    for kind, k in spec.items():
        if got == [s["intent"] for s in k["sections"]]:
            return kind
    return None


def main():
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return
    if not str(d.get("tool_name") or "").endswith("Claude_Docs__batch"):
        return
    ti = d.get("tool_input") or {}
    create = (ti.get("container") or {}).get("create")
    if not isinstance(create, dict):
        return
    op = str(ti.get("opId") or "")
    if op.startswith(FREE) and len(op[len(FREE):].strip()) >= 5:
        return
    try:
        with open(SPEC, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError):
        return
    if kind_of(create, spec):
        return
    why = ("새 Claude 문서가 doc-kit 골격이 아님 — "
           f"`python3 {SKELETON} new --kind {'|'.join(spec)} --title 제목` 출력(container·batch)을 그대로 batch 에 넘길 것. "
           f"doc-kit 종류 밖 문서를 사용자가 직접 요청했으면 opId 를 '{FREE}사유' 로")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": why}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
