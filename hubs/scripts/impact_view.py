"""code_impact 결과 → 문서 조각(HTML): 흐름 도식(이전/이후), 코드 영향 그래프(누르면 참조 줄), 핵심 변경 before/after.
doc-kit 장치를 따름: 도식은 인라인 SVG, before/after 는 data-check=ba 블록(.before/.after 코드 + data-check=why), 외부 요청 없음."""
import html
import json
import re

EDGE_COLOR = {"di": "#8250df", "event": "#bf3989", "inherit": "#1a7f37", "call": "#0969da", "ref": "#8c959f", "guid": "#bc4c00"}
EDGE_NAME = {"di": "DI 등록", "event": "이벤트·구독", "inherit": "상속·구현", "call": "호출", "ref": "타입 참조", "guid": "직렬화(프리팹·씬)"}
# 흐름 층: 경로·이름으로 가늠. 위에서부터 처음 맞는 층. 자동 추출이 틀리면 기능 폴더의 flow.puml·flow.md 가 우선
LAYERS = (("진입점", re.compile(r"Command|Cheat|Input|Button|Entry|Bootstrap|Scope", re.I)),
          ("화면", re.compile(r"View|Dialog|Screen|Slot|Reveal|Window|Popup|\.prefab$|\.unity$", re.I)),
          ("Presenter·조정", re.compile(r"Presenter|Controller|Notifier|Adapter|Binder|Registry|Runner|Flow", re.I)),
          ("서비스·매니저", re.compile(r"Manager|Service|Session|System", re.I)),
          ("도메인·포트", re.compile(r"/Port/|^I[A-Z]|Mode$|Rule|Definition|Effect", re.I)),
          ("데이터·에셋", re.compile(r"Data|Store|Section|Save|Catalog|\.asset$|\.ya?ml$|\.json$", re.I)))
OTHER_LAYER = "기타"


def esc(v) -> str:
    return html.escape(str(v or ""))


def layer(n: dict) -> str:
    key = f"{n.get('label', '')} {n.get('file', '')}"
    return next((name for name, rx in LAYERS if rx.search(key)), OTHER_LAYER)


def flow_nodes(res: dict, limit: int = 14) -> list:
    """흐름에 올릴 노드: 직접 바뀐 것 + 호출·이벤트·DI 로 엮인 1단계. 연결 많은 순으로 자름"""
    strong = [e for e in res["edges"] if e["kind"] in ("call", "event", "di", "inherit", "guid")]
    deg = {}
    for e in strong:
        deg[e["from"]] = deg.get(e["from"], 0) + 1
        deg[e["to"]] = deg.get(e["to"], 0) + 1
    picked = [n for n in res["nodes"] if n["level"] == 0 and n.get("kind") != "data"]
    picked += sorted((n for n in res["nodes"] if n["level"] == 1 and n["id"] in deg), key=lambda n: -deg[n["id"]])[:max(0, limit - len(picked))]
    return picked[:limit]


def flow_svg(res: dict, nodes: list, after: bool) -> str:
    """층별 열 배치 데이터 흐름. after=False 면 이번에 추가된 노드·그 연결을 뺀 이전 판"""
    added = set(res.get("added", []))
    keep = [n for n in nodes if after or n.get("file") not in added]
    ids = {n["id"] for n in keep}
    cols = [name for name, _ in LAYERS] + [OTHER_LAYER]
    by = {c: [n for n in keep if layer(n) == c] for c in cols}
    cols = [c for c in cols if by[c]]
    w, h, gx, gy, top = 150, 34, 60, 14, 34
    pos = {}
    for ci, c in enumerate(cols):
        for ri, n in enumerate(by[c]):
            pos[n["id"]] = (ci * (w + gx) + 6, top + ri * (h + gy))
    width = max(1, len(cols)) * (w + gx)
    height = top + max([len(v) for v in by.values()] + [1]) * (h + gy) + 10
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" class="flow" role="img" aria-label="실행 흐름 {"이후" if after else "이전"}">',
         '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0L10,5L0,10z" fill="#8c959f"/></marker></defs>']
    for ci, c in enumerate(cols):
        s.append(f'<text x="{ci * (w + gx) + 6 + w / 2}" y="18" text-anchor="middle" font-size="13" font-weight="600">{esc(c)}</text>')
    for e in res["edges"]:
        if e["from"] in ids and e["to"] in ids and e["kind"] != "ref":
            (x1, y1), (x2, y2) = pos[e["from"]], pos[e["to"]]
            a, b = (x1 + w, y1 + h / 2), (x2, y2 + h / 2)
            if x1 >= x2:
                a, b = (x1, y1 + h / 2), (x2 + w, y2 + h / 2)
            s.append(f'<line x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}" stroke="{EDGE_COLOR[e["kind"]]}" stroke-width="1.5" marker-end="url(#arr)" opacity=".75"/>')
    for n in keep:
        x, y = pos[n["id"]]
        cls = "new" if after and n.get("file") in added else "chg" if n["level"] == 0 else "same"
        s.append(f'<rect class="{cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="8"/>'
                 f'<text x="{x + w / 2}" y="{y + 21}" text-anchor="middle" font-size="12">{esc(n["label"][:20])}</text>')
    return "".join(s) + "</svg>"


def flow_section(res: dict, flow_input: dict) -> str:
    """흐름 도식 칸. 코디네이터가 적은 flow.puml(렌더)·flow.md 가 있으면 그것, 없으면 자동 추출 이전/이후"""
    if flow_input.get("svg"):
        return f'<div class="diagram" data-check="diagram">{flow_input["svg"]}</div><p class="meta">코디네이터가 적은 흐름(flow.puml)</p>'
    if flow_input.get("text"):
        return f'<pre class="flowtext">{esc(flow_input["text"])}</pre><p class="meta">코디네이터가 적은 흐름(flow.md)</p>'
    if not res or not res.get("nodes"):
        return "<p>흐름을 뽑을 코드 변경이 없다. 기능 폴더에 flow.md 나 flow.puml 을 두면 그걸 보여 준다.</p>"
    nodes = flow_nodes(res)
    return ('<div class="pair"><div><div class="label">이전</div><div class="diagram" data-check="diagram">' + flow_svg(res, nodes, False) + '</div></div>'
            '<div><div class="label">이후</div><div class="diagram" data-check="diagram">' + flow_svg(res, nodes, True) + '</div></div></div>'
            '<p class="meta">왼쪽에서 오른쪽으로 진입점 → 화면 → 조정 → 서비스 → 도메인 → 데이터. 초록 = 이번에 추가, 노랑 = 이번에 바뀜. '
            '경로·이름으로 층을 가늠한 자동 추출이라 틀릴 수 있다. 기능 폴더에 flow.puml 이나 flow.md 를 두면 그걸 우선한다.</p>')


def impact_section(res: dict, limit: int = 24) -> str:
    """코드 영향 그래프(열 = 직접 바뀜 / 1단계 / 2단계, 어셈블리별 정렬). 노드를 누르면 아래 칸에 파일·참조 줄"""
    if not res or not res.get("nodes"):
        return "<p>코드 영향 분석 결과 없음</p>"
    levels = sorted({n["level"] for n in res["nodes"]})
    cols = {lv: sorted((n for n in res["nodes"] if n["level"] == lv), key=lambda n: (n.get("asm", ""), -len(n["refs"]), n["id"])) for lv in levels}
    shown = {lv: v[:limit] for lv, v in cols.items()}
    rest = [n for lv, v in cols.items() for n in v[limit:]]
    w, h, gx, gy, top = 210, 26, 120, 6, 30
    pos = {}
    for ci, lv in enumerate(levels):
        for ri, n in enumerate(shown[lv]):
            pos[n["id"]] = (ci * (w + gx) + 6, top + ri * (h + gy))
    width = len(levels) * (w + gx)
    height = top + max(len(v) for v in shown.values()) * (h + gy) + 10
    title = {0: "직접 바뀜", 1: "1단계 영향(쓰는 쪽)", 2: "2단계 영향"}
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" class="impact" role="img" aria-label="코드 영향 도식">']
    for ci, lv in enumerate(levels):
        s.append(f'<text x="{ci * (w + gx) + 6}" y="18" font-size="13" font-weight="600">{esc(title.get(lv, f"{lv}단계"))} — {len(cols[lv])}개</text>')
    for e in res["edges"]:
        if e["from"] in pos and e["to"] in pos:
            (x1, y1), (x2, y2) = pos[e["from"]], pos[e["to"]]
            if x1 == x2:
                continue
            a, b = (x1, y1 + h / 2), (x2 + w, y2 + h / 2)
            if x1 < x2:
                a, b = (x1 + w, y1 + h / 2), (x2, y2 + h / 2)
            s.append(f'<line data-e="{esc(e["from"])}|{esc(e["to"])}" x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}" stroke="{EDGE_COLOR[e["kind"]]}" stroke-width="1.2" opacity=".55"/>')
    for n in (n for v in shown.values() for n in v):
        x, y = pos[n["id"]]
        cls = "lv0" if n["level"] == 0 else "lv1"
        badge = "✔시험" if n["tested"] else "시험 없음"
        s.append(f'<g class="node" data-id="{esc(n["id"])}" tabindex="0"><rect class="{cls}{" untested" if not n["tested"] else ""}" x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/>'
                 f'<text x="{x + 8}" y="{y + 17}" font-size="12">{esc(n["label"][:22])}</text>'
                 f'<text x="{x + w - 6}" y="{y + 17}" font-size="10" text-anchor="end" class="badge">{badge}</text></g>')
    s.append("</svg>")
    legend = " ".join(f'<span class="lg" style="border-color:{c}">{esc(EDGE_NAME[k])}</span>' for k, c in EDGE_COLOR.items())
    data = {n["id"]: {"label": n["label"], "file": n.get("file", ""), "asm": n.get("asm", ""), "refs": n["refs"][:25], "uses": n.get("uses", [])[:15],
                      "tested": n["tested"], "level": n["level"]} for n in res["nodes"]}
    more = ""
    if rest:
        more = ("<details><summary>더 보기 — 도식에서 뺀 " + str(len(rest)) + "개</summary><table><tr><th>단계</th><th>이름</th><th>어셈블리</th><th>시험</th><th>파일</th></tr>"
                + "".join(f"<tr><td>{n['level']}</td><td>{esc(n['label'])}</td><td>{esc(n.get('asm'))}</td><td>{'있음' if n['tested'] else '없음'}</td><td><code>{esc(n.get('file'))}</code></td></tr>" for n in rest)
                + "</table></details>")
    kinds = {}
    for e in res["edges"]:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    count = ", ".join(f"{EDGE_NAME[k]} {v}" for k, v in kinds.items())
    script = ("<script>(function(){var D=" + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + ";"
              "var box=document.getElementById('impact-detail');function esc(t){return String(t).replace(/[&<>]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}"
              "function show(id){var n=D[id];if(!n)return;document.querySelectorAll('.impact line').forEach(function(l){var p=l.dataset.e.split('|');l.style.opacity=(p[0]==id||p[1]==id)?1:.12});"
              "box.innerHTML='<b>'+esc(n.label)+'</b> <small>'+esc(n.asm)+' · '+(n.tested?'EditMode 시험 있음':'시험 없음')+'</small><br><code>'+esc(n.file)+'</code>'"
              "+(n.refs.length?'<div>쓰는 곳 '+n.refs.length+'</div><pre>'+n.refs.map(esc).join('\\n')+'</pre>':'')"
              "+(n.uses.length?'<div>이 노드가 바뀐 코드를 쓰는 줄</div><pre>'+n.uses.map(esc).join('\\n')+'</pre>':'');}"
              "document.querySelectorAll('.impact .node').forEach(function(g){g.addEventListener('click',function(){show(g.dataset.id)});"
              "g.addEventListener('keydown',function(e){if(e.key==='Enter')show(g.dataset.id)})});})();</script>")
    return (f'<p class="meta">바뀐 파일 {len(res["files"])}개 · 노드 {len(res["nodes"])}개 · 연결 {esc(count)}. 진한 테두리 = 직접 바뀜. 노드를 누르면 파일 경로와 참조 줄(파일:줄)이 아래에 나온다.</p>'
            f'<p class="legend">{legend}</p><div class="diagram scroll" data-check="diagram">{"".join(s)}</div>'
            '<div id="impact-detail" class="detail">노드를 누르면 여기에 참조 줄이 나온다.</div>' + more + script)


def _side(lines) -> str:
    return "".join(f'<span class="{ {"-": "del", "+": "add"}.get(k, "ctx") }">{esc(t) or " "}</span>\n' for k, t in lines)


def ba_section(blocks: list, shots: list) -> str:
    """핵심 변경 before/after(doc-kit ba 블록). 파일마다 접기, 첫 블록만 펼침. shots: [(제목, data URI)] 화면 전/후"""
    if not blocks and not shots:
        return "<p>보여 줄 코드 변경 없음</p>"
    out = []
    for i, b in enumerate(blocks):
        body = []
        for hk in b["hunks"]:
            body.append(f'<div class="hunk-h"><code>{esc(hk["header"] or "변경 덩어리")}</code></div><div class="ba-grid">'
                        f'<div class="before"><div class="label">before</div><pre><code>{_side(hk["before"])}</code></pre></div>'
                        f'<div class="after"><div class="label">after</div><pre><code>{_side(hk["after"])}</code></pre></div></div>')
        more = f' <small>(덩어리 {b["total"]}개 중 {len(b["hunks"])}개)</small>' if b["total"] > len(b["hunks"]) else ""
        out.append(f'<details class="ba-wrap"{" open" if i == 0 else ""}><summary><b>{esc(b["label"])}</b> <code>{esc(b["file"])}</code> · {b["changed"]}줄{more}</summary>'
                   f'<section class="ba" data-check="ba">{"".join(body)}<p class="why" data-check="why"><b>왜:</b> {esc(b["why"] or "커밋 메시지 없음")}</p></section></details>')
    if shots:
        out.append('<h3>화면 전/후</h3><div class="pair">' + "".join(f'<figure><img src="{u}" alt="{esc(t)}"><figcaption>{esc(t)}</figcaption></figure>' for t, u in shots) + "</div>")
    return "".join(out)


CSS = """.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}.label{font-size:13px;color:var(--muted);margin-bottom:4px}
.diagram svg text{fill:var(--fg)}.flow rect{fill:var(--card);stroke:var(--line)}.flow rect.chg{fill:var(--warn);stroke:#d4a72c;stroke-width:2}.flow rect.new{fill:var(--ok);stroke:#1a7f37;stroke-width:2}
.scroll{max-height:640px;overflow:auto}.impact svg,.diagram.scroll svg{max-width:none}.impact rect{fill:var(--card);stroke:var(--line)}.impact rect.lv0{stroke:var(--fg);stroke-width:2.5}
.impact rect.untested{stroke-dasharray:5 3}.impact .badge{fill:var(--muted)}.impact .node{cursor:pointer}.impact .node:hover rect,.impact .node:focus rect{stroke:var(--now);stroke-width:3}
.legend .lg{display:inline-block;border-left:6px solid;padding:0 8px;margin:2px 6px 2px 0;font-size:13px}
.detail{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0;font-size:14px}.detail pre{white-space:pre-wrap;font-size:12.5px;margin:4px 0}
.ba{border:1px solid var(--line);border-radius:12px;padding:10px;margin:8px 0}.ba-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px}
.ba pre{margin:0;padding:8px;border-radius:8px;overflow-x:auto;font:12.5px/1.5 ui-monospace,Menlo,monospace;background:var(--card)}
.ba span.del{background:var(--bad);display:inline-block;min-width:100%}.ba span.add{background:var(--ok);display:inline-block;min-width:100%}
.hunk-h{font-size:12.5px;color:var(--muted);margin:6px 0 2px}details.ba-wrap{margin:8px 0}figure{margin:0}figure img{max-width:100%;border:1px solid var(--line);border-radius:8px}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin:8px 0}.chip{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:13px}
.chip.done{background:var(--ok)}.chip.now{border:2px solid var(--now);font-weight:700}.chip.skip{text-decoration:line-through;color:var(--muted)}
.flowtext{background:var(--card);padding:10px;border-radius:8px;white-space:pre-wrap}
@media (max-width:760px){.pair,.ba-grid{grid-template-columns:1fr}}"""
