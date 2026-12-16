#!/usr/bin/env python3
"""PUML → Claude Docs 위젯(batch 멤버 JSON). 원본 .puml 은 그대로 두고 plantuml -tsvg 결과를 위젯 규칙(topic.diagram)으로 옮긴다.

사용: puml_widget.py 도식.puml --title "읽고 남을 결론 한 줄" --caption "무엇의 그림"
        [--file-id 탭파일ID --body-id 본문ID (--after 블록ID | --replace 블록ID --text "## 절 제목")] [--name 이름]
출력: {"batch":[위젯 create, 본문 embed insert]} — Claude Docs batch( container = C, batch = … ) 에 그대로 넘김.
ID 를 안 주면 자리표시(<file-id> 등)로 두고 종료 코드 0. 넓어서 글자가 10.5 미만이 되면 종료 코드 1(세로 배치·쪼개기).
표식: embed caption 끝 '· PUML', 위젯 바깥 그룹 data-claude-anchor='puml-이름' — docs_skeleton.py check 가 이것만 도식으로 센다."""
import argparse
import colorsys
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

MARK = "· PUML"
WIDTH = 760
PAD = 24
FONT_MIN = 10.5
TITLE_H = 44
UP = 1.3
SVG = "{http://www.w3.org/2000/svg}"
INK = "var(--cds-text-primary)"
EDGE = "var(--cds-chart-axis)"
TINT = "var(--cds-chart-reference-tint)"
TONE = {"critical": "var(--cds-chart-status-critical)", "warning": "var(--cds-chart-status-warning)",
        "good": "var(--cds-chart-status-good)", "accent": "var(--cds-chart-categorical-1)"}


def rgb(c):
    c = (c or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return None
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def tone(c):
    """색 → 의미 이름(색상각 기준). 무채색은 None"""
    v = rgb(c)
    if not v or max(v) - min(v) < 12:
        return None
    h = colorsys.rgb_to_hsv(*(x / 255 for x in v))[0] * 360
    if h < 20 or h >= 330:
        return "critical"
    if 45 <= h < 70 and min(v) > 150:
        return "note"
    if h < 70:
        return "warning"
    if h < 170:
        return "good"
    return "accent"


def style(el):
    out = {}
    for part in (el.get("style") or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def num(v, d=0.0):
    try:
        return float(str(v).replace("px", ""))
    except (TypeError, ValueError):
        return d


def fmt(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


def esc(t):
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("{", "&#123;").replace("}", "&#125;").replace('"', "&quot;").replace("'", "&#39;"))


def slug(t, used):
    base = re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-").lower()[:40]
    base = base or "t-" + hashlib.sha1(t.encode()).hexdigest()[:6]
    k, n = base, 2
    while k in used:
        k, n = f"{base}-{n}", n + 1
    used.add(k)
    return k


class Conv:
    def __init__(self, scale):
        self.s = scale
        self.ids = set()
        self.small = []

    def paint(self, el, kind):
        st = style(el)
        fill, stroke = el.get("fill"), st.get("stroke") or el.get("stroke")
        ft, sk = tone(fill), tone(stroke)
        a = {}
        if kind == "head":
            color = TONE.get(sk or ft) or EDGE
            if (fill or "").lower() in ("none", "#ffffff", "#fff", "white"):
                a.update(fill="none", stroke=color, strokeWidth=fmt(1.25 / self.s))
            else:
                a["fill"] = color
            return a
        if kind == "line":
            a["fill"] = "none"
        elif ft == "note":
            a["fill"] = TINT
        elif ft in TONE:
            a["fill"], a["fillOpacity"] = TONE[ft], "0.12"
        elif rgb(fill) and max(rgb(fill)) < 80:
            a["fill"] = INK
        else:
            a["fill"] = "none"
        if stroke and stroke != "none":
            t = sk if sk in TONE else (ft if ft in TONE else None)
            a["stroke"] = TONE.get(t) or EDGE
            a["strokeWidth"] = fmt((2 if t else 1.25) / self.s)
            dash = st.get("stroke-dasharray") or el.get("stroke-dasharray")
            if dash:
                a["strokeDasharray"] = dash.replace(",", " ")
        return a

    def attrs(self, d):
        return "".join(f" {k}='{v}'" for k, v in d.items())

    def shape(self, el):
        tag = el.tag.replace(SVG, "")
        st = style(el)
        clear = num(el.get("fill-opacity") or st.get("fill-opacity"), 1) == 0
        if clear and (st.get("stroke") or el.get("stroke") or "none") == "none":
            return ""
        if tag == "rect":
            g = {k: el.get(k) for k in ("x", "y", "width", "height", "rx") if el.get(k)}
            return f"<rect{self.attrs(g)}{self.attrs(self.paint(el, 'box'))}/>"
        if tag in ("path", "line", "polyline"):
            g = {k: el.get(k) for k in ("d", "x1", "y1", "x2", "y2", "points") if el.get(k)}
            closed = tag == "path" and (el.get("fill") or "none") != "none"
            return f"<{tag}{self.attrs(g)}{self.attrs(self.paint(el, 'box' if closed else 'line'))}/>"
        if tag == "polygon":
            head = len((el.get("points") or "").split(",")) <= 12
            return f"<polygon points='{el.get('points')}'{self.attrs(self.paint(el, 'head' if head else 'box'))}/>"
        if tag == "ellipse":
            g = {k: el.get(k) for k in ("cx", "cy", "rx", "ry")}
            return f"<ellipse{self.attrs(g)}{self.attrs(self.paint(el, 'box'))}/>"
        if tag == "circle":
            g = {k: el.get(k) for k in ("cx", "cy", "r")}
            return f"<circle{self.attrs(g)}{self.attrs(self.paint(el, 'head'))}/>"
        if tag == "text":
            words = "".join(el.itertext()).strip()
            if not words:
                return ""
            fs = num(el.get("font-size"), 14)
            if fs * self.s < FONT_MIN:
                self.small.append(words)
            t = tone(el.get("fill"))
            a = {"data-claude-text-id": slug(words, self.ids), "x": el.get("x"), "y": el.get("y"),
                 "fontSize": fmt(fs), "fill": TONE["critical"] if t == "critical" or "⚠" in words else INK}
            if el.get("font-weight") in ("700", "bold"):
                a["fontWeight"] = "600"
            if el.get("textLength"):
                a["textLength"], a["lengthAdjust"] = el.get("textLength"), "spacingAndGlyphs"
            return f"<text{self.attrs(a)}>{esc(words)}</text>"
        return ""

    def walk(self, el, depth=0):
        out = []
        for ch in el:
            tag = ch.tag.replace(SVG, "")
            if tag in ("g", "a"):
                if "title" in (ch.get("class") or "").split():
                    continue
                inner = self.walk(ch, depth + 1)
                if not inner:
                    continue
                name = ch.get("data-qualified-name") or ch.get("id")
                if ch.get("class") in ("entity", "cluster", "participant") and name:
                    out.append(f"<g data-claude-anchor='{slug('e-' + name, self.ids)}'>{inner}</g>")
                else:
                    out.append(inner)
            elif tag in ("defs", "style", "use", "foreignObject", "title", "desc", "filter", "image"):
                continue
            else:
                out.append(self.shape(ch))
        return "".join(out)


def render(puml):
    r = subprocess.run(["plantuml", "-tsvg", "-pipe", "-charset", "UTF-8"], input=open(puml, "rb").read(),
                       capture_output=True, timeout=120, cwd=os.path.dirname(os.path.abspath(puml)))
    if r.returncode != 0 or b"<svg" not in r.stdout:
        sys.exit(f"plantuml 실패: {r.stderr.decode(errors='replace').strip()[:300]} — .puml 문법 확인")
    return r.stdout.decode("utf-8")


def module(svg, title, name):
    root = ET.fromstring(svg)
    vb = [num(v) for v in (root.get("viewBox") or "0 0 0 0").split()]
    w, h = vb[2] or num(root.get("width")), vb[3] or num(root.get("height"))
    s = min(UP, (WIDTH - 2 * PAD) / w) if w else 1.0
    c = Conv(s)
    c.ids.add("title")
    body = c.walk(root)
    x0 = (WIDTH - w * s) / 2
    H = int(TITLE_H + h * s + PAD)
    code = (f"export default () => <svg viewBox='0 0 {WIDTH} {H}' role='img' aria-label='{esc(title)}' fontSize='13'>"
            f"<text data-claude-text-id='title' x='{PAD}' y='30' fontSize='15' fontWeight='600' fill='{INK}'>{esc(title)}</text>"
            f"<g data-claude-anchor='puml-{name}' transform='translate({fmt(x0)} {TITLE_H}) scale({fmt(s)})'>{body}</g></svg>;")
    return code, c.small, s


def members(code, caption, file_id, body_id, after, replace=None, text="", guard=None):
    cap = caption if caption.endswith(MARK) else f"{caption} {MARK}"
    content = f"{text}\n\n<?claude block dia?>" if text else "<?claude block dia?>"
    src = {"as": "markdown", "blocks": {"dia": {"type": "embed", "ref": "node/$lid:w", "caption": cap}},
           "from": {"kind": "inline", "content": content}}
    op = ({"op": "replace", "target": {"kind": "blocks", "ids": [replace]}, "with": src, **(guard or {})} if replace else
          {"op": "insert", "target": {"kind": "blocks", "ids": [after]}, "side": "after", "source": src})
    return [
        {"$lid": "w", "verb": "create", "object": "node", "engine": "widget",
         "payload": {"parent": {"object": "file", "id": file_id}, "code": code}},
        {"verb": "update", "ref": {"object": "node", "id": body_id}, "engine": "prose", "payload": {"ops": [op]}},
    ]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("puml")
    p.add_argument("--title", required=True)
    p.add_argument("--caption", required=True)
    p.add_argument("--name")
    p.add_argument("--file-id", default="<file-id>")
    p.add_argument("--body-id", default="<body-id>")
    p.add_argument("--after", default="<block-id>")
    p.add_argument("--replace", help="이 블록(예: pending 절)을 --text + 도식으로 바꿈. 없으면 --after 뒤에 넣음")
    p.add_argument("--if-hash", help="--replace 대상이 pending 이 아니면 read 의 h 값")
    p.add_argument("--if-rev", type=int, help="--replace 대상이 pending 이 아니면 그 read 의 rev")
    p.add_argument("--text", default="", help="도식 앞 markdown(절 제목·읽는 법 한 줄)")
    p.add_argument("--svg", help="plantuml 대신 이 SVG 사용(시험용)")
    a = p.parse_args(argv)
    name = a.name or re.sub(r"[^A-Za-z0-9]+", "-", os.path.splitext(os.path.basename(a.puml))[0]).strip("-").lower() or "diagram"
    svg = open(a.svg, encoding="utf-8").read() if a.svg else render(a.puml)
    code, small, s = module(svg, a.title, name)
    if small:
        print(f"글자 {len(small)}개가 {FONT_MIN} 미만(축소 {fmt(s)}배): {', '.join(small[:3])} — "
              "left to right direction 을 빼 세로로 놓거나 도식을 둘로 쪼갤 것", file=sys.stderr)
        return 1
    print(json.dumps({"batch": members(code, a.caption, a.file_id, a.body_id, a.after, a.replace, a.text,
                                         {"ifHash": a.if_hash, "ifRev": a.if_rev} if a.if_hash else None)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
