"""code_impact 결과 → 문서 조각(HTML): 흐름 activity 도식(이전/이후), 코드 영향 component 도식, 핵심 변경 before/after.
doc-kit 장치를 따름: 도식은 PlantUML 을 로컬 렌더한 인라인 SVG(실패하면 원문 코드), before/after 는 data-check=ba 블록(.before/.after 코드 + data-check=why), 외부 요청 없음."""
import html
import os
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
    deg = degree(res, ("call", "event", "di", "inherit", "guid"))
    picked = [n for n in res["nodes"] if n["level"] == 0 and n.get("kind") != "data"]
    picked += sorted((n for n in res["nodes"] if n["level"] == 1 and n["id"] in deg), key=lambda n: -deg[n["id"]])[:max(0, limit - len(picked))]
    return picked[:limit]


def degree(res: dict, kinds=None) -> dict:
    deg = {}
    for e in res["edges"]:
        if kinds is None or e["kind"] in kinds:
            deg[e["from"]] = deg.get(e["from"], 0) + 1
            deg[e["to"]] = deg.get(e["to"], 0) + 1
    return deg


# ---------- PlantUML: doc-kit 방식(로컬 plantuml 로 SVG 를 미리 렌더해 인라인, 실패하면 원문 코드 블록). 외부 서버 안 씀 ----------
COLOR_CHANGED, COLOR_NEW, COLOR_IMPACT, COLOR_FOLD = "#FFD966", "#B6E3B6", "#DDEBF7", "#EEEEEE"


def puml_label(text: str) -> str:
    return str(text or "").replace('"', "'").replace("\n", " ")[:60]


def alias(nid: str, seen: dict) -> str:
    if nid not in seen:
        seen[nid] = f"n{len(seen)}"
    return seen[nid]


def render_puml(src: str, run=None) -> str:
    """plantuml -tsvg -pipe 로 SVG 글. 렌더 실패면 ''"""
    import subprocess
    try:
        r = (run or subprocess.run)(["plantuml", "-tsvg", "-pipe", "-charset", "UTF-8"], input=src, capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.SubprocessError):
        return ""
    out = r.stdout or ""
    if r.returncode != 0 or "<svg" not in out:
        return ""
    return re.sub(r"<\?xml[^>]*\?>", "", out[out.index("<svg"):])


def diagram(src: str, run=None) -> str:
    """도식 칸 HTML. 렌더되면 인라인 SVG, 아니면 원문 PUML 코드 블록"""
    svg = render_puml(src, run)
    if svg:
        return f'<div class="diagram" data-check="diagram">{svg}</div>'
    return f'<p class="meta">도식 렌더 실패. 원문 PlantUML 을 그대로 둔다.</p><pre><code>{esc(src)}</code></pre>'


def flow_puml(res: dict, nodes: list, after: bool) -> str:
    """activity 도식: 층 순서(진입점 → 화면 → 조정 → 서비스 → 도메인 → 데이터)로 단계. 이후 판은 추가 초록·바뀜 노랑"""
    added = set(res.get("added", []))
    keep = [n for n in nodes if after or n.get("file") not in added]
    lines = ["@startuml", "skinparam shadowing false", "skinparam backgroundColor white", "skinparam defaultFontSize 12", f"title {'이후' if after else '이전'}", "start"]
    for name in [x for x, _ in LAYERS] + [OTHER_LAYER]:
        group = [n for n in keep if layer(n) == name]
        if not group:
            continue
        lines.append(f'partition "{name}" {{')
        for n in group:
            color = COLOR_NEW if after and n.get("file") in added else COLOR_CHANGED if n["level"] == 0 and after else ""
            lines.append(f':{puml_label(n["label"])};' + (f" <<{color}>>" if color else ""))
        lines.append("}")
    lines += ["stop", "@enduml"]
    return "\n".join(lines)


def ref_table(nodes: list, key: str = "refs", limit: int = 6) -> str:
    """도식 아래 파일:줄 상세 표(접힘)"""
    rows = [n for n in nodes if n.get(key)]
    if not rows:
        return ""
    body = "".join(f"<tr><td>{esc(n['label'])}</td><td><code>{esc(n.get('file'))}</code></td><td><pre>{esc(chr(10).join(n[key][:limit]))}</pre></td></tr>" for n in rows)
    return ("<details class=\"refs\"><summary>파일:줄 상세 — " + str(len(rows)) + "개</summary><table><tr><th>이름</th><th>파일</th><th>참조 줄(파일:줄)</th></tr>"
            + body + "</table></details>")


def flow_section(res: dict, flow_input: dict, run=None, keep=None) -> str:
    """흐름 도식 칸. 코디네이터가 적은 flow.puml(렌더)·flow.md 가 있으면 그것, 없으면 자동 추출 이전/이후 activity 도식"""
    if flow_input.get("puml"):
        return diagram(flow_input["puml"], run) + '<p class="meta">코디네이터가 적은 흐름(flow.puml)</p>'
    if flow_input.get("text"):
        return f'<pre class="flowtext">{esc(flow_input["text"])}</pre><p class="meta">코디네이터가 적은 흐름(flow.md)</p>'
    if not res or not res.get("nodes"):
        return "<p>흐름을 뽑을 코드 변경이 없다. 기능 폴더에 flow.md 나 flow.puml 을 두면 그걸 보여 준다.</p>"
    nodes = flow_nodes(res)
    before, after = flow_puml(res, nodes, False), flow_puml(res, nodes, True)
    if keep:
        keep("flow-before.puml", before)
        keep("flow-after.puml", after)
    return ('<div class="pair"><div>' + diagram(before, run) + '</div><div>' + diagram(after, run) + '</div></div>'
            '<p class="meta">진입점 → 화면 → 조정 → 서비스 → 도메인 → 데이터 순. 초록 = 이번에 추가, 노랑 = 이번에 바뀜. '
            '경로·이름으로 층을 가늠한 자동 추출이라 틀릴 수 있다. 기능 폴더에 flow.puml 이나 flow.md 를 두면 그걸 우선한다.</p>' + ref_table(nodes, "uses"))


# 도식 가독성 규칙(12-02 리서치): 도식당 요소 10~15개 안(C4 권고), 같은 두 노드 사이 선은 하나(edge compression),
# 많이 쓰이는 노드는 묶음 노드 하나로, 추이 축약, 선 라벨 대신 선 모양·색(ortho 는 라벨 위치 버그라 polyline)
KIND_RANK = ("inherit", "di", "event", "guid", "call", "ref")  # 두 노드 사이 선이 여럿이면 앞쪽 종류 하나만 그림
ARROW = {"inherit": "-[#1a7f37,bold]-|>", "di": "-[#8250df,bold]->", "event": "-[#bf3989,dashed]->", "guid": "-[#bc4c00,dashed]->",
         "call": "-[#0969da]->", "ref": "-[#8c959f,dotted]->"}
PUML_HEAD = ["skinparam componentStyle rectangle", "skinparam shadowing false", "skinparam defaultFontSize 12", "skinparam backgroundColor white",
             "skinparam linetype polyline", "left to right direction", "skinparam nodesep 12", "skinparam ranksep 50"]
PER_DIAGRAM = 12  # 도식 하나에 그리는 노드 상한
HUB_MIN = 5       # 쓰는 곳이 이 수를 넘으면 묶음 노드 하나로


def test_border(n: dict, changed: bool) -> str:
    """시험 표시 테두리: 시험 있음 초록 굵게, 시험 없는 영향 노드 빨강. 시험 없는 바뀐 파일은 기본 테두리"""
    if n["tested"]:
        return ";line:green;line.bold"
    return "" if changed else ";line:red;line.bold"


def merged_edges(edges) -> dict:
    """(쓰는 쪽, 쓰이는 쪽) → 대표 종류. 같은 두 노드 사이 여러 선을 하나로"""
    best = {}
    for e in edges:
        k = (e["from"], e["to"])
        if k not in best or KIND_RANK.index(e["kind"]) < KIND_RANK.index(best[k]):
            best[k] = e["kind"]
    return best


def reduce_transitive(pairs: dict) -> dict:
    """A→B→C 와 A→C 가 같이 있으면 A→C 를 뺌(길이 2 까지)"""
    out = dict(pairs)
    succ = {}
    for a, b in pairs:
        succ.setdefault(a, set()).add(b)
    for a, c in list(pairs):
        if any(c in succ.get(b, ()) for b in succ.get(a, ()) if b != c):
            out.pop((a, c), None)
    return out


def legend() -> list:
    return ["legend right", "  초록 굵은 선 + 삼각형 = 상속·구현 / 보라 굵은 선 = DI 등록 / 분홍 점선 = 이벤트·구독",
            "  주황 점선 = 프리팹·씬 직렬화 / 파랑 선 = 호출 / 회색 점선 = 타입 참조",
            f"  <back:{COLOR_CHANGED}> 바뀐 파일 </back> <back:{COLOR_IMPACT}> 쓰는 쪽·쓰이는 쪽 </back> <back:{COLOR_FOLD}> 묶음 </back>",
            "  <color:green>초록 테두리 + ✓</color> = EditMode 시험 있음 / <color:red>빨간 테두리</color> = 시험 없는 영향 파일",
            "endlegend"]


def file_puml(res: dict, path: str) -> "tuple[str, list]":
    """바뀐 파일 하나의 도식(깊이 1): 쓰는 쪽 → 이 파일의 타입 → 이 파일이 쓰는 바뀐 타입. 반환 (PUML, 도식에 오른 노드)"""
    by = {n["id"]: n for n in res["nodes"]}
    center = [n for n in res["nodes"] if n.get("file") == path and n["level"] == 0]
    ids = {n["id"] for n in center}
    pairs = merged_edges(res["edges"])
    users = sorted({a for a, b in pairs if b in ids and a not in ids})
    used = sorted({b for a, b in pairs if a in ids and b not in ids})
    seen, lines = {}, ["@startuml", *PUML_HEAD]
    room = PER_DIAGRAM - len(center)
    shown_used = used[:max(2, room // 3)]
    room -= len(shown_used)
    bundle = len(users) > min(HUB_MIN, room)
    shown_users = [] if bundle else users
    drawn = center + [by[x] for x in shown_users + shown_used if x in by]
    for n in drawn:
        color = COLOR_CHANGED if n["id"] in ids else COLOR_IMPACT
        lines.append(f'[{"✓ " if n["tested"] else ""}{puml_label(n["label"])}] as {alias(n["id"], seen)} {color}{test_border(n, n["id"] in ids)}')
    keep = {k: v for k, v in reduce_transitive(pairs).items() if k[0] in seen and k[1] in seen}
    if bundle:
        tested = sum(1 for u in users if by.get(u, {}).get("tested"))
        asms = sorted({by[u].get("asm", "") for u in users if u in by})
        lines.append(f'[쓰는 곳 {len(users)}개\\n시험 있음 {tested}개\\n{puml_label(", ".join(asms))[:40]}] as hub {COLOR_FOLD}')
        for c in center:
            if any(b == c["id"] for a, b in pairs if a in users):
                lines.append(f"hub {ARROW['call']} {alias(c['id'], seen)}")
    for (a, b), kind in keep.items():
        lines.append(f"{alias(a, seen)} {ARROW[kind]} {alias(b, seen)}")
    if len(used) > len(shown_used):
        lines.append(f'[쓰는 바뀐 타입 {len(used) - len(shown_used)}개 더] as more {COLOR_FOLD}')
    lines += legend() + ["@enduml"]
    return "\n".join(lines), drawn + ([by[u] for u in users if u in by] if bundle else [])


def summary_puml(res: dict) -> str:
    """어셈블리 단위 요약: 어셈블리 상자(바뀐 수·영향 수)와 어셈블리 사이 연결 수"""
    by = {n["id"]: n for n in res["nodes"]}
    count = {}
    for n in res["nodes"]:
        c = count.setdefault(n.get("asm") or "기타", [0, 0])
        c[0 if n["level"] == 0 else 1] += 1
    links = {}
    for (a, b), _ in merged_edges(res["edges"]).items():
        x, y = (by.get(a, {}).get("asm") or "기타"), (by.get(b, {}).get("asm") or "기타")
        if x != y:
            links[(x, y)] = links.get((x, y), 0) + 1
    seen, lines = {}, ["@startuml", *PUML_HEAD]
    for asm, (chg, imp) in sorted(count.items()):
        color = COLOR_CHANGED if chg else COLOR_IMPACT
        lines.append(f'[{puml_label(asm)}\\n바뀜 {chg} · 영향 {imp}] as {alias(asm, seen)} {color}')
    for (x, y), n in links.items():
        lines.append(f"{alias(x, seen)} -[#0969da]-> {alias(y, seen)} : {n}")
    lines += ["@enduml"]
    return "\n".join(lines)


def impact_section(res: dict, limit: int = 6, run=None, keep=None) -> str:
    """코드 영향: 어셈블리 요약 도식 1장 + 바뀐 C# 파일별 작은 도식(깊이 1, 접음). 각 도식 아래 파일:줄 표"""
    if not res or not res.get("nodes"):
        return "<p>코드 영향 분석 결과 없음</p>"
    files = sorted({n["file"] for n in res["nodes"] if n["level"] == 0 and str(n.get("file", "")).endswith(".cs")},
                   key=lambda f: -res["files"].get(f, 0))  # 이번 기능에서 많이 바뀐 파일 먼저
    summ = summary_puml(res)
    if keep:
        keep("impact-summary.puml", summ)
    kinds = {}
    for e in res["edges"]:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    out = [f'<p class="meta">바뀐 파일 {len(res["files"])}개 · 노드 {len(res["nodes"])}개 · 연결 '
           + esc(", ".join(f"{EDGE_NAME[k]} {v}" for k, v in kinds.items())) + '. 먼저 어셈블리 요약, 아래는 바뀐 파일마다 쓰는 쪽 → 그 파일 → 그 파일이 쓰는 바뀐 타입.</p>',
           "<h3>어셈블리 요약</h3>" + diagram(summ, run)]
    for i, f in enumerate(files[:limit]):
        src, drawn = file_puml(res, f)
        if keep:
            keep(f"impact-{i + 1}.puml", src)
        out.append(f'<details class="impact-file"{" open" if i < 2 else ""}><summary><b>{esc(os.path.basename(f))}</b> <code>{esc(f)}</code></summary>'
                   + diagram(src, run) + ref_table(drawn) + "</details>")
    rest = files[limit:]
    if rest:
        out.append("<p class=\"meta\">도식을 그리지 않은 바뀐 파일: " + ", ".join(f"<code>{esc(f)}</code>" for f in rest) + "</p>")
    return "".join(out)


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
.diagram{background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px;overflow:auto}.diagram svg{max-width:100%;height:auto}
details.refs pre{white-space:pre-wrap;font-size:12px;margin:0}details.refs{margin:6px 0}
.ba{border:1px solid var(--line);border-radius:12px;padding:10px;margin:8px 0}.ba-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px}
.ba pre{margin:0;padding:8px;border-radius:8px;overflow-x:auto;font:12.5px/1.5 ui-monospace,Menlo,monospace;background:var(--card)}
.ba span.del{background:var(--bad);display:inline-block;min-width:100%}.ba span.add{background:var(--ok);display:inline-block;min-width:100%}
.hunk-h{font-size:12.5px;color:var(--muted);margin:6px 0 2px}details.ba-wrap{margin:8px 0}figure{margin:0}figure img{max-width:100%;border:1px solid var(--line);border-radius:8px}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin:8px 0}.chip{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:13px}
.chip.done{background:var(--ok)}.chip.now{border:2px solid var(--now);font-weight:700}.chip.skip{text-decoration:line-through;color:var(--muted)}
.flowtext{background:var(--card);padding:10px;border-radius:8px;white-space:pre-wrap}
@media (max-width:760px){.pair,.ba-grid{grid-template-columns:1fr}}"""
