"""code_impact 결과 → 문서 조각(HTML): 흐름 activity 도식(이전/이후), 코드 영향 component 도식, 핵심 변경 before/after.
doc-kit 장치를 따름: 도식은 PlantUML 을 로컬 렌더한 인라인 SVG(실패하면 원문 코드), before/after 는 data-check=ba 블록(.before/.after 코드 + data-check=why), 외부 요청 없음."""
import html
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


def folder(path: str) -> str:
    return "/".join(str(path or "").split("/")[-3:-1]) or "(루트)"


def impact_pick(res: dict, limit: int) -> "tuple[list, dict]":
    """그릴 노드와 접힌 폴더. 노드가 limit 를 넘으면 직접 바뀐 것 + 연결 많은 1단계만 그리고 나머지는 폴더 단위로 접음"""
    deg = degree(res)
    nodes = sorted(res["nodes"], key=lambda n: (n["level"], -deg.get(n["id"], 0), n["id"]))
    if len(nodes) <= limit:
        return nodes, {}
    shown = nodes[:limit]
    folded = {}
    for n in nodes[limit:]:
        folded.setdefault((n.get("asm", ""), "그 밖"), []).append(n)  # 어셈블리마다 상자 1개. 폴더마다 접으면 상자가 20개 넘게 늘어남
    return shown, folded


def impact_puml(res: dict, limit: int = 25) -> str:
    """코드 영향 component 도식: 어셈블리 package 로 묶음. 직접 바뀜 진한 색·1단계 연한 색, 선 라벨은 연결 종류, 시험 있으면 <<시험>>"""
    shown, folded = impact_pick(res, limit)
    ids, seen = {n["id"] for n in shown}, {}
    lines = ["@startuml", "skinparam componentStyle rectangle", "skinparam shadowing false", "skinparam defaultFontSize 12",
             "skinparam packageStyle rectangle", "skinparam backgroundColor white", "skinparam ranksep 40", "skinparam nodesep 20"]
    by_asm = {}
    for n in shown:
        by_asm.setdefault(n.get("asm") or "기타", []).append(n)
    for (asm, fold), group in folded.items():
        by_asm.setdefault(asm or "기타", [])
    fold_alias = {}
    for asm, group in by_asm.items():
        lines.append(f'package "{puml_label(asm)}" {{')
        for n in group:
            color = COLOR_CHANGED if n["level"] == 0 else COLOR_IMPACT
            tag = " <<시험>>" if n["tested"] else ""
            lines.append(f'  [{puml_label(n["label"])}] as {alias(n["id"], seen)}{tag} {color}')
        for (fasm, fold), rest in folded.items():
            if (fasm or "기타") == asm:
                a = fold_alias.setdefault((fasm, fold), f"f{len(fold_alias)}")
                lines.append(f'  [그 밖 {len(rest)}개 접음] as {a} {COLOR_FOLD}')
        lines.append("}")
    drawn = set()
    for e in res["edges"]:
        src, dst = e["from"], e["to"]
        if src not in ids:
            n = next((x for x in res["nodes"] if x["id"] == src), {})
            key = (n.get("asm", ""), "그 밖")
            if key not in fold_alias or dst not in ids:
                continue
            a = fold_alias[key]
        elif dst in ids:
            a = alias(src, seen)
        else:
            continue
        k = (a, alias(dst, seen), e["kind"])
        if k in drawn:
            continue
        drawn.add(k)
        lines.append(f'{a} --> {alias(dst, seen)} : {EDGE_NAME[e["kind"]]}')
    lines += ["legend right", f"  <back:{COLOR_CHANGED}> 직접 바뀜 </back>  <back:{COLOR_IMPACT}> 1단계 영향(쓰는 쪽) </back>  <back:{COLOR_FOLD}> 접은 폴더 </back>",
              "  <<시험>> = EditMode 시험이 이 타입을 참조함", "endlegend", "@enduml"]
    return "\n".join(lines)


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


def impact_section(res: dict, limit: int = 25, run=None, keep=None) -> str:
    """코드 영향 component 도식 + 아래 파일:줄 상세 표 + 접은 노드 표"""
    if not res or not res.get("nodes"):
        return "<p>코드 영향 분석 결과 없음</p>"
    src = impact_puml(res, limit)
    if keep:
        keep("impact.puml", src)
    shown, folded = impact_pick(res, limit)
    kinds = {}
    for e in res["edges"]:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    count = ", ".join(f"{EDGE_NAME[k]} {v}" for k, v in kinds.items())
    rest = [n for v in folded.values() for n in v]
    more = ""
    if rest:
        more = ("<details><summary>접은 노드 " + str(len(rest)) + "개</summary><table><tr><th>단계</th><th>이름</th><th>어셈블리</th><th>시험</th><th>파일</th></tr>"
                + "".join(f"<tr><td>{n['level']}</td><td>{esc(n['label'])}</td><td>{esc(n.get('asm'))}</td><td>{'있음' if n['tested'] else '없음'}</td><td><code>{esc(n.get('file'))}</code></td></tr>" for n in rest)
                + "</table></details>")
    return (f'<p class="meta">바뀐 파일 {len(res["files"])}개 · 노드 {len(res["nodes"])}개(그린 것 {len(shown)}개) · 연결 {esc(count)}.</p>'
            + diagram(src, run) + ref_table(shown) + more)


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
