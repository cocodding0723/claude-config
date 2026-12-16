"""Claude Docs 쓰기(batch·create·update) 훅.
pre: 내용에 PUML 코드 블록(plantuml 펜스·@startuml 줄)이 있으면 거부, puml_widget.py 안내(12-16 항목 792, 코드 글자로 게시된 사고).
post: 고친 문서의 마지막 수정 시각을 doc_record 에 남김 — ready 관문이 검사 기록보다 새 수정이면 재검사를 요구.
읽기·실행 실패는 통과(문서 작업 전체를 막지 않음)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPTS = os.environ.get("DOC_KIT_SCRIPTS") or os.path.normpath(os.path.join(HERE, "..", "..", "..", "skills", "doc-kit", "scripts"))
WRITES = ("Claude_Docs__batch", "Claude_Docs__create", "Claude_Docs__update")


def strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from strings(x)


def pre(d, skel):
    hit = [s for s in strings(d.get("tool_input")) if skel.PUML_CODE_RE.search(s)]
    if not hit:
        return
    why = ("PUML 을 코드 블록 글자로 넣지 않는다 — "
           f"`python3 {os.path.join(SCRIPTS, 'puml_widget.py')} 도식.puml --title 결론 --caption 무엇 --file-id … --body-id … --after 블록ID` "
           "출력(batch)을 그대로 넘겨 그림 위젯으로 넣을 것")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": why}}, ensure_ascii=False))


def comment_only(ti):
    """댓글(utterance)만 다루는 호출 — 본문이 안 바뀌므로 수정으로 안 셈"""
    objs = [ti.get("object") or (ti.get("ref") or {}).get("object")]
    if isinstance(ti.get("batch"), list) and ti["batch"]:
        objs = [m.get("object") or (m.get("ref") or {}).get("object") for m in ti["batch"] if isinstance(m, dict)]
    return bool(objs) and all(o == "utterance" for o in objs)


def post(d, rec):
    ti = d.get("tool_input") or {}
    if comment_only(ti):
        return
    ids = [str((ti.get("container") or {}).get("id") or "")]
    text = " ".join(strings(d.get("tool_response"))) + " " + json.dumps(d.get("tool_response") or "", ensure_ascii=False) + " " + " ".join(ids)
    ks = rec.keys(text) + [i for i in ids if len(i) == 36 and i.count("-") == 4]
    rec.mark_write(sorted(set(ks)), rec.rev(text))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return
    if not str(d.get("tool_name") or "").endswith(WRITES):
        return
    sys.path.insert(0, SCRIPTS)
    try:
        import doc_record
        import docs_skeleton
    except ImportError:
        return
    if mode == "post":
        post(d, doc_record)
    else:
        pre(d, docs_skeleton)


if __name__ == "__main__":
    main()
