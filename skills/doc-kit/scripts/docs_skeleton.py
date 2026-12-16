#!/usr/bin/env python3
"""doc-kit 종류별 Claude Docs 골격 생성·검사.

사용:
  docs_skeleton.py new --kind report|change|record|decide --title 제목 [--date YYYY-MM-DD]
      → mcp__claude_ai_Claude_Docs__batch 인자(JSON) 출력. 그대로 batch 에 넘긴다.
  docs_skeleton.py check --kind 종류 [--doc 주소] [파일|-]
      → read 결과(XML·markdown)에서 필수 절·남은 pending·3줄 요약·PUML 코드 블록·(change) 화면 전·후 캡처를 검사. 실패면 종료 코드 1.
        read 응답 JSON 의 frame(또는 --doc)으로 문서를 알면 결과를 doc_record 에 남김(ready 관문이 봄).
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
import doc_record  # noqa: E402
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
PUML_CODE_RE = re.compile(r"language=['\"](?:plantuml|puml)['\"]|(?:^|CDATA\[|>)[ \t]*@startuml|```[ \t]*(?:plantuml|puml)\b", re.I | re.M)
SHOT_RE = re.compile(r"<(?:image|img)\b[^>]*>|!\[[^\]]*\]\(blob/[^)]*\)|<embed\b[^>]*>", re.S)
VIDEO_RE = re.compile(r"\[([^\]]*)\]\([^)\s]+\.(?:mp4|mov|webm|gif)\)|<video\b[^>]*>(?:\s*<[^>]+>)*\s*([^<]{0,80})|<[^>]*=['\"][^'\"]+\.(?:mp4|mov|webm|gif)['\"][^>]*>([^<]{0,80})", re.I)
BEFORE_RE = re.compile(r"이전|(?<![가-힣])전(?![가-힣])|before", re.I)
AFTER_RE = re.compile(r"이후|(?<![가-힣])후(?![가-힣])|after", re.I)
RECORDING_RE = re.compile(r"녹화(?![ \t]*없음)")
NO_SCREEN_RE = re.compile(r"화면 변경 없음:[ \t]*(\S.{4,})")


def diagrams(text):
    """PUML 표식(caption 끝 '· PUML')이 있는 embed 수. mermaid·손 SVG·로컬 경로 안내는 세지 않음"""
    return sum(1 for m in EMBED_RE.finditer(text) if m.group(2).strip().endswith(PUML_MARK))


def flat(text):
    return TAG_RE.sub("", re.sub(r"</(paragraph|listItem|cell|p|li|td|th|div|h[1-6])>", "\n", text))


def shots(text):
    """화면 캡처·녹화의 설명 글자 목록. PUML 도식 embed 는 제외"""
    out = []
    for m in SHOT_RE.finditer(text):
        tag = m.group(0)
        if PUML_MARK in tag:
            continue
        if tag.startswith("![") :
            out.append(tag[2:tag.index("]")])
            continue
        if re.search(r"src=['\"](?:[^'\"]+\.svg|data:image/svg)", tag, re.I):
            continue
        if tag.startswith("<embed") and not re.search(r"blob/|image|video", tag):
            continue
        out.append(" ".join(v for _, v in re.findall(r"(?:alt|caption|title|name)=(['\"])(.*?)\1", tag)))
    out += [m.group(0) + " " + (m.group(1) or m.group(2) or m.group(3) or "") for m in VIDEO_RE.finditer(text)]
    return out


def screen_fails(text):
    if NO_SCREEN_RE.search(flat(text)):
        return []
    got = shots(text)
    miss = [n for n, rx in (("전", BEFORE_RE), ("후", AFTER_RE)) if not any(rx.search(c) for c in got)]
    if not miss:
        return []
    return [f"화면 캡처 {'·'.join(miss)} 없음 — 이미지(그림 위젯 아님)나 녹화 링크를 넣고 설명에 '이전'·'이후'(녹화 하나면 '전·후'). "
            "화면을 바꾸지 않는 PR 이면 본문에 '화면 변경 없음: 사유' 한 줄"]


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


def frame(raw):
    """read 응답 JSON 의 frame(문서 주소·slug). 본문 속 다른 문서 링크는 보지 않음"""
    try:
        data = json.loads(raw)
    except ValueError:
        return ""
    return json.dumps(data.get("frame") or {}) if isinstance(data, dict) else ""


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
    if PUML_CODE_RE.search(text):
        fails.append("PUML 이 코드 블록 글자로 들어 있음 — puml_widget.py 도식.puml --title … --caption … 출력으로 그림 위젯을 넣고 코드 블록은 지운다")
    if kind == "change":
        fails += screen_fails(text)
    if kind in PLAIN_KINDS and RECORDING_RE.search(flat(text)) and not VIDEO_RE.search(text):
        fails.append("녹화를 말하지만 영상이 없음 — 녹화 파일(mp4·mov·webm·gif)을 올려 링크하거나 '녹화 없음 — 이유'로")
    if got < need and not NO_DIAGRAM_RE.search(flat(text)):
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
    c.add_argument("--doc", action="append", help="문서 주소(read 결과에 frame 이 없을 때). 검사 결과를 ready 관문용으로 기록")
    sub.add_parser("kinds")
    a = p.parse_args(argv)
    spec = load()
    if a.cmd == "kinds":
        print(json.dumps({k: [s["head"] for s in v["sections"]] for k, v in spec.items()}, ensure_ascii=False))
        return 0
    if a.cmd == "new":
        print(json.dumps(new(spec, a.kind, a.title, a.date), ensure_ascii=False))
        return 0
    raw = sys.stdin.read() if a.path == "-" else open(a.path, encoding="utf-8").read()
    text = unwrap(raw)
    fails = check(spec, a.kind, text)
    if a.kind in PLAIN_KINDS:
        heads = headings(text)
        fails += plain_lang.fails(text, heads, summary_lines(text, heads))
    ks = doc_record.keys(frame(raw) + " ".join(a.doc or []))
    if doc_record.has_slug(ks):
        doc_record.save(ks, fails, a.kind, doc_record.doc_rev(text))
    else:
        print("WARN  문서 slug 를 몰라 검사 기록을 남기지 않음 — Ready 관문용이면 read 응답 JSON 을 그대로 넘기거나 --doc <주소> --doc <slug>")
    for f in fails:
        print("FAIL  " + f)
    print(f"{'OK' if not fails else 'FAIL'}  {spec[a.kind]['name']} 검사 — 실패 {len(fails)}건")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
