#!/usr/bin/env python3
"""doc-kit 종류별 Claude Docs 골격 생성·검사.

사용:
  docs_skeleton.py new --kind report|change|record|decide --title 제목 [--date YYYY-MM-DD]
      → mcp__claude_ai_Claude_Docs__batch 인자(JSON) 출력. 그대로 batch 에 넘긴다.
  docs_skeleton.py check --kind 종류 [파일|-]
      → read 결과(XML·markdown)에서 필수 절·남은 pending·3줄 요약을 검사. 실패면 종료 코드 1.
  docs_skeleton.py kinds  → 종류·절 목록 JSON.
절 구성 정본: templates/docs/skeletons.json (references·HTML 템플릿과 같은 순서)."""
import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plain_lang  # noqa: E402
SPEC = os.path.join(HERE, "..", "templates", "docs", "skeletons.json")
SUMMARY = "3줄 요약"
PLAIN_KINDS = ("report", "change")  # 오너에게 가는 문서(12-16 항목 776)


def load():
    with open(SPEC, encoding="utf-8") as f:
        return json.load(f)


def kind_of(spec, kind):
    if kind not in spec:
        sys.exit(f"종류 '{kind}' 없음. 가능: {', '.join(spec)}")
    return spec[kind]


def new(spec, kind, title, date):
    k = kind_of(spec, kind)
    blocks = {"asof": {"type": "date", "value": date}, "me": {"type": "mention", "user": "me"}}
    lines = [f"# {title}", "", "<?claude block asof?> · <?claude block me?>"]
    for i, s in enumerate(k["sections"], 1):
        blocks[f"s{i}"] = {"type": "pending", "intent": s["intent"]}
        lines += ["", f"<?claude block s{i}?>"]
    return {"container": {"kind": "project", "create": {"name": title, "doc": {
        "blocks": blocks, "markdown": "\n".join(lines)}}}, "batch": []}


HEAD_RE = re.compile(
    r"^\s*#{2,3}\s+(.+?)\s*$|<paragraph[^>]*\sheading='[23]'[^>]*>(.*?)</paragraph>", re.M | re.S)
PENDING_RE = re.compile(r"<pending\b|type=['\"]pending|<\?claude block")
TAG_RE = re.compile(r"<[^>]+>")
EMBED_RE = re.compile(r"<embed\b[^>]*\bcaption=(['\"])(.*?)\1", re.S)
PUML_MARK = "· PUML"
NO_DIAGRAM_RE = re.compile(r"도식 생략:[ \t]*(\S.{4,})")


def diagrams(text):
    """PUML 표식(caption 끝 '· PUML')이 있는 embed 수. mermaid·손 SVG·로컬 경로 안내는 세지 않음"""
    return sum(1 for m in EMBED_RE.finditer(text) if m.group(2).strip().endswith(PUML_MARK))


def headings(text):
    out = []
    for m in HEAD_RE.finditer(text):
        h = TAG_RE.sub("", m.group(1) or m.group(2) or "").strip()
        out.append((m.start(), m.end(), h))
    return out


def summary_lines(text, heads):
    for i, (_, end, h) in enumerate(heads):
        if SUMMARY in h:
            stop = heads[i + 1][0] if i + 1 < len(heads) else len(text)
            body = text[end:stop]
            for tag in ("<listItem", "<paragraph"):
                if tag in body:
                    return [p for p in body.split(tag)[1:] if TAG_RE.sub("", "<" + p).strip()]
            return [ln.strip() for ln in body.splitlines() if ln.strip()]
    return None


def unwrap(text):
    try:
        data = json.loads(text)
    except ValueError:
        return text
    return (data.get("data") or data).get("xml", text) if isinstance(data, dict) else text


def check(spec, kind, text):
    k = kind_of(spec, kind)
    heads = headings(text)
    fails = []
    for s in k["sections"]:
        if not any(s["head"] in h for _, _, h in heads):
            fails.append(f"절 없음: '{s['head']}' — {s['intent']}")
    if PENDING_RE.search(text):
        fails.append("pending 블록이 남음 — 절마다 replace 로 채운다")
    need, got = k.get("diagrams", 0), diagrams(text)
    if got < need and not NO_DIAGRAM_RE.search(TAG_RE.sub("", re.sub(r"</(paragraph|listItem|cell)>", "\n", text))):
        fails.append(f"PUML 도식 {got}개 — {k['name']}은 {need}개 이상. puml_widget.py 도식.puml --title … --caption … 출력을 batch 로 넣거나, "
                     "정말 필요 없으면 본문에 '도식 생략: 사유' 한 줄")
    lines = summary_lines(text, heads)
    if lines is not None and len(lines) < 3:
        fails.append(f"3줄 요약이 {len(lines)}줄 — 무엇·왜·할 일 3줄로")
    return fails


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("--kind", required=True)
    n.add_argument("--title", required=True)
    n.add_argument("--date", default=datetime.date.today().isoformat())
    c = sub.add_parser("check")
    c.add_argument("--kind", required=True)
    c.add_argument("path", nargs="?", default="-")
    sub.add_parser("kinds")
    a = p.parse_args(argv)
    spec = load()
    if a.cmd == "kinds":
        print(json.dumps({k: [s["head"] for s in v["sections"]] for k, v in spec.items()}, ensure_ascii=False))
        return 0
    if a.cmd == "new":
        print(json.dumps(new(spec, a.kind, a.title, a.date), ensure_ascii=False))
        return 0
    text = sys.stdin.read() if a.path == "-" else open(a.path, encoding="utf-8").read()
    text = unwrap(text)
    fails = check(spec, a.kind, text)
    if a.kind in PLAIN_KINDS:
        heads = headings(text)
        fails += plain_lang.fails(text, heads, summary_lines(text, heads))
    for f in fails:
        print("FAIL  " + f)
    print(f"{'OK' if not fails else 'FAIL'}  {spec[a.kind]['name']} 검사 — 실패 {len(fails)}건")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
