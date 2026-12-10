#!/usr/bin/env python3
"""변경 문서 HTML 생성: extract_facts.py 의 JSON 으로 개요·상세 양식의 사실 칸을 채움.

해설·미확인 칸은 class="todo" 로 남기고 봇이 채운다. 대화형 입력 없음.
종료 코드: 0 성공, 1 check 실패(남은 작성 칸·빈 칸), 2 사용법·입력 오류.
"""
import argparse, html, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(HERE, "..", "templates", "change")
E = html.escape

# 개요 한 장만 내는 작은 변경의 상한(명세 7)
SMALL_CS_MAX = 3
# 파일별 해설 상세 장을 만드는 파일 수
FILES_PAGE_MIN = 15
# 개요에 싣는 프리팹 계층·코드 블록 수(넘치면 상세 장으로)
OVERVIEW_TREE_MAX = 40
OVERVIEW_HUNK_MAX = 4

KW = "public|private|protected|internal|static|void|var|return|if|else|for|foreach|while|out|ref|in|new|const|readonly|string|int|bool|float|double|null|continue|break|true|false|sealed|class|struct|interface|enum|using|namespace|override|virtual|async|await|this|base"
TOK = re.compile(r'(//.*$)|("(?:\\.|[^"\\])*")|(\b\d+(?:\.\d+)?f?\b)|(\b(?:%s)\b)|(\b[A-Za-z_]\w*\b)' % KW)


def tpl(name):
    with open(os.path.join(TPL, name)) as f:
        return f.read()


def fill(s, **kv):
    for k, v in kv.items():
        s = s.replace("{{%s}}" % k, v)
    return s


def none(reason):
    """빈 칸 대신 쓰는 "없음 — 이유" (명세 6: 지어내지 않음)"""
    return f'<p class="none">없음 — {E(reason)}</p>'


def todo(text):
    return f'<p class="todo">{text}</p>'


def base(path):
    return path.rsplit("/", 1)[-1]


# ---------- 코드 비교 (split_diff.py 를 일반화) ----------
DECL_HEAD = r"\b(?:public|private|protected|internal|static|readonly|const|override|virtual|abstract|sealed|async|event|class|struct|enum|interface|record)\b[^=(;]*?\b"


def decl_target(line, emph):
    """이 줄이 선언하는 이름(한정자 뒤 첫 '=·(·;' 앞). 쓰임새는 칠하지 않음"""
    for n in emph:
        if re.search(DECL_HEAD + re.escape(n) + r"\b\s*(?:[(<=;{:]|=>|$)", line):
            return n
    return None


def hl(line, emph, retyped=frozenset()):
    target = decl_target(line, emph) if emph else None
    out, i = [], 0
    for m in TOK.finditer(line):
        out.append(E(line[i:m.start()])); x = E(m.group(0)); i = m.end()
        if m.group(1): out.append(f'<span class="cm">{x}</span>')
        elif m.group(2): out.append(f'<span class="st">{x}</span>')
        elif m.group(3): out.append(f'<span class="nu">{x}</span>')
        elif m.group(4): out.append(f'<span class="kw">{x}</span>')
        elif target and m.group(0) == target:
            out.append(f'<mark class="tc" title="타입 바뀜">{x}</mark>' if target in retyped else f"<mark>{x}</mark>"); target = None
        else: out.append(x)
    out.append(E(line[i:]))
    return "".join(out)


def pub_line(pubs):
    if not pubs:
        return '<div class="cb-n">새로 생긴 공개 이름: <span class="none">없음</span></div>'
    return '<div class="cb-n">새로 생긴 공개 이름: ' + ", ".join(name_code(m) for m in pubs) + "</div>"


def code_block(path, h, emph, pubs=(), retyped=frozenset()):
    texts = [r[s][1] for r in h["rows"] for s in ("old", "new") if r[s] and r[s][1].strip()]
    ind = min((len(t) - len(t.lstrip(" ")) for t in texts), default=0)
    trs = []
    if all(r["old"] is None for r in h["rows"]):
        # 새 파일: 왼쪽이 비므로 한 열로
        trs = "".join(f'<tr><td class="n">{r["new"][0]}</td><td class="c">{hl(r["new"][1][ind:], set())}</td></tr>' for r in h["rows"])
        loc = f'<code class="m">{E(h["func"])}</code>' if h.get("func") else ""
        return (f'<div class="cb"><div class="cb-h"><code class="f">{E(base(path))}</code>{loc}<span class="tag t-add">새 파일</span>'
                f'<span class="why"></span></div>\n{pub_line(pubs)}<div class="cb-s" tabindex="0"><table class="sd one"><colgroup><col style="width:3.6em"><col></colgroup><thead><tr>'
                f'<th colspan="2">새 파일 전체</th></tr></thead><tbody>{trs}</tbody></table></div></div>')
    for r in h["rows"]:
        c = "" if r["kind"] == "ctx" else None

        def cell(x, cls):
            if x is None:
                return '<td class="n e"></td><td class="c e"></td>'
            k = cls if c is None else ""
            return f'<td class="n {k}">{x[0]}</td><td class="c {k}">{hl(x[1][ind:], emph if c is None else set(), retyped)}</td>'
        trs.append("<tr>" + cell(r["old"], "d") + cell(r["new"], "a") + "</tr>")
    loc = f'<code class="m">{E(h["func"])}</code>' if h.get("func") else ""
    return (f'<div class="cb"><div class="cb-h"><code class="f">{E(base(path))}</code>{loc}'
            f'<span class="why"></span></div>\n<div class="cb-s" tabindex="0"><table class="sd"><colgroup><col style="width:3.6em"><col><col style="width:3.6em"><col></colgroup><thead><tr>'
            f'<th colspan="2">변경 전</th><th colspan="2">변경 후</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div></div>')


KIND_CODE = {"type": ("c", "타입"), "ctor": ("c", "생성자"), "method": ("m", "메서드"), "field": ("v", "필드"), "serialized": ("v", "직렬화 필드"), "property": ("v", "속성")}


def name_code(m):
    cls, label = KIND_CODE.get(m["kind"], ("v", m["kind"]))
    return (f'<code class="{cls}" title="{label}">{E(m["name"])}</code>' + (" <small>직렬화</small>" if m["kind"] == "serialized" else "")
            + (" <small>생성자</small>" if m["kind"] == "ctor" else ""))


def emph_names(c):
    """그 파일의 바뀐 줄에서 선언된 이름(타입·메서드·필드). 지역 변수·호출은 없음"""
    return {m["name"] for m in c["members_added"] + c["members_removed"] + c.get("members_retyped", [])}


def code_section(f, limit=None, link=None):
    if not f["cs_diff"]:
        return none("이번 변경에 C# 파일이 없다")
    blocks = [(c, h) for c in f["cs_diff"] for h in c["hunks"]]
    shown = blocks if limit is None else blocks[:limit]
    head = ('<p>C# 변경을 왼쪽 변경 전, 오른쪽 변경 후로 나란히 놓았다. 빨간 줄은 지워진 줄, 초록 줄은 더해진 줄, 색 없는 줄은 그대로인 앞뒤 줄이다. '
            '줄 번호는 실제 파일의 줄이다. 노랗게 칠한 이름은 바뀐 줄에서 선언이 새로 생기거나 없어진 타입·메서드·필드다. 새 파일은 칠하지 않고 위에 새로 생긴 공개 이름을 적었다.</p>\n'
            '<p><small>프리팹(.prefab)은 줄 비교 대신 아래 프리팹 칸에 계층과 바뀐 값으로 풀었다. 좁은 화면에서는 표를 옆으로 밀어 본다.</small></p>')
    more = ""
    if len(shown) < len(blocks):
        more = f'<p class="back">전체 {len(blocks)}개 중 {len(shown)}개. 나머지는 <a href="{link}">코드 구조 상세</a>.</p>'
    files = "".join(f'<li><code class="f">{E(c["path"])}</code> {status_tag(c["status"])} 덩어리 {len(c["hunks"])}개</li>' for c in f["cs_diff"])
    return (head + f'\n<ul class="plain">{files}</ul>\n<div class="codes">\n'
            + "\n".join(code_block(c["path"], h, emph_names(c), [m for m in c["members_added"] if m["public"]], {m["name"] for m in c.get("members_retyped", [])}) for c, h in shown) + "\n</div>" + more)


def status_tag(s):
    return {"A": '<span class="tag t-add">신규</span>', "D": '<span class="tag t-del">삭제</span>',
            "R": '<span class="tag t-note">이동</span>'}.get(s, '<span class="tag t-note">변경</span>')


# ---------- 클래스 ----------
def class_section(f):
    t = f["types"]
    if not (t["new"] or t["changed"] or t["same_name"]):
        return none("바뀐 C# 파일에 타입 선언이 없다")
    rows = []
    for d in t["new"]:
        bs = ", ".join(f'<code class="c">{E(b)}</code> <small>{E(o)}</small>' for b, o in zip(d["bases"], d.get("base_origin", []))) or '<span class="none">없음</span>'
        rows.append(f'<tr><td class="k"><span class="tag t-add">신규</span></td><td data-l="이름">{E(d["kind"])} <code class="c">{E(d["name"] + d["generic"])}</code></td>'
                    f'<td data-l="상속">{bs}</td><td data-l="파일"><code class="f">{E(base(d["file"]))}</code></td></tr>')
    for d in t["changed"]:
        rows.append(f'<tr><td class="k"><span class="tag t-note">변경</span></td><td data-l="이름">{E(d["kind"])} <code class="c">{E(d["name"])}</code></td>'
                    f'<td data-l="상속">{", ".join(E(b) for b in d["bases"]) or "—"}</td><td data-l="파일"><code class="f">{E(base(d["file"]))}</code></td></tr>')
    for d in t["same_name"]:
        rows.append(f'<tr><td class="k"><span class="tag t-warn">동명</span></td><td data-l="이름">{E(d["kind"])} <code class="c">{E(d["name"])}</code></td>'
                    f'<td data-l="상속">기준에 이미 선언: <code class="f">{E(base(d["declared_in"]))}</code></td><td data-l="파일"><code class="f">{E(base(d["file"]))}</code></td></tr>')
    bc = "".join(f'<li><code class="c">{E(b["name"])}</code> 상속·구현: {E(", ".join(b["before"]) or "없음")} → {E(", ".join(b["after"]) or "없음")}</li>' for b in t["base_changes"])
    def names(ms, cap):
        if not ms:
            return "없음"
        return ", ".join(name_code(m) for m in ms[:cap]) + (f" 외 {len(ms) - cap}개" if len(ms) > cap else "")
    mem = "".join(
        f'<li><code class="f">{E(base(c["path"]))}</code> 추가 {names(c["members_added"], 14)}. 제거 {names(c["members_removed"], 10)}'
        + "".join(f'. <span class="tag t-warn">타입 바뀜</span> {name_code(m)} <code>{E(m["before"])}</code> → <code>{E(m["after"])}</code>' for m in c.get("members_retyped", []))
        + "</li>"
        for c in f["cs_diff"] if c["members_added"] or c["members_removed"] or c.get("members_retyped"))
    retyped = [(c, m) for c in f["cs_diff"] for m in c.get("members_retyped", [])]
    rt = "".join(f'<li><code class="f">{E(base(c["path"]))}</code> {name_code(m)}: <code>{E(m["before"])}</code> → <code>{E(m["after"])}</code></li>' for c, m in retyped)
    return (f'<p>새 타입 {len(t["new"])}개, 손댄 기존 타입 {len(t["changed"])}개. "변경" 은 그 타입의 선언 범위 안에 바뀐 줄이 있다는 뜻이다.</p>\n'
            '<div class="wrap" tabindex="0"><table class="cards"><thead><tr><th>구분</th><th>타입</th><th>상속·구현</th><th>파일</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table></div>"
            + (f'\n<h3 style="margin-top:14px">타입이 바뀐 필드 <span class="tag t-warn">먼저 볼 것</span></h3><p><small>직렬화 필드의 타입이 바뀌면 프리팹에 저장된 참조가 끊길 수 있다.</small></p><ul class="plain">{rt}</ul>' if rt else "")
            + (f'\n<h3 style="margin-top:14px">상속이 바뀐 타입</h3><ul class="plain">{bc}</ul>' if bc else "")
            + (f'\n<h3 style="margin-top:14px">선언이 늘거나 준 이름 <small>바뀐 줄 중 한정자(public·private 등)가 붙은 선언만 셈. 색: 타입·생성자 파랑, 메서드 보라, 필드·속성 청록</small></h3><ul class="plain">{mem}</ul>' if mem else ""))


def reuse_section(f):
    rows = []
    for p in f["prefabs"]:
        for v in p.get("variant_chain", []):
            rows.append(("재사용", f'<code class="f">{E(base(v["path"]))}</code>', f'<code class="f">{E(base(p["path"]))}</code> 의 바리언트 원본', "프리팹 m_SourcePrefab"))
    for r in f["types"]["reused"][:20]:
        where = "새 파일 " + ", ".join(f'<code class="f">{E(u)}</code>' for u in r["used_by"])
        decl = ", ".join(f'<code class="f">{E(x)}</code>' for x in r["files"][:3]) + (f" 외 {len(r['files']) - 3}곳" if len(r["files"]) > 3 else "")
        if r["certain"]:
            rows.append(("재사용", f'{E(r["kind"])} <code class="c">{E(r["name"])}</code>', where, "선언 " + decl))
        else:
            rows.append(("추정", f'<code class="c">{E(r["name"])}</code>', where, f"이름 일치, 선언 후보 {len(r['files'])}곳: " + decl))
    for d in f["types"]["new"]:
        rows.append(("신규", f'{E(d["kind"])} <code class="c">{E(d["name"])}</code>', f'<code class="f">{E(base(d["file"]))}</code>', "diff"))
    for p in f["prefabs"]:
        for n in p.get("added_nodes", []):
            rows.append(("신규", f'노드 <code class="n">{E(n)}</code>', f'<code class="f">{E(base(p["path"]))}</code>', "프리팹 diff"))
    if not rows:
        return none("새 파일·새 타입·바리언트가 없어 재사용 관계를 뽑을 것이 없다") + todo("코드에서 재사용한 기존 클래스가 있으면 적는다(해설).")
    tag = {"재사용": "t-fact", "신규": "t-add", "추정": "t-warn"}
    body = "".join(f'<tr><td class="k"><span class="tag {tag[a]}">{a}</span></td><td data-l="이름">{b}</td><td data-l="어디">{c}</td><td data-l="출처">{d}</td></tr>' for a, b, c, d in rows)
    return ('<p><span class="tag t-fact">사실</span> 아래 표는 도구가 뽑았다. 새 파일이 참조하는 기존 타입은 저장소 안 선언 파일이 하나일 때만 재사용(사실)으로 두고 선언 파일을 적었다. 같은 이름이 여러 곳에 선언되면 <span class="tag t-warn">추정</span> 이다.</p>\n'
            '<div class="wrap" tabindex="0"><table class="cards"><thead><tr><th>구분</th><th>이름</th><th>어디에 썼나</th><th>출처</th></tr></thead><tbody>'
            + body + "</tbody></table></div>")


# ---------- 프리팹 ----------
TREE_LINE = re.compile(r"^(.*?)(?:  \[(.*)\])?$")


def tree_html(p, limit):
    added = {n.rsplit("/", 1)[-1] for n in p.get("added_nodes", [])}
    new_scripts = {s["script"] for s in p["scripts"]["added"]}
    rows = p["tree"][:limit]
    out, depth = [], -1
    for r in rows:
        d = r["depth"]
        if d > depth:
            out.append("<ul class=\"tree\">" if depth < 0 else "<ul>")
            out.extend([""] * 0)
        else:
            out.append("</li>")
            for _ in range(depth - d):
                out.append("</ul></li>")
        depth = d
        m = TREE_LINE.match(r["text"])
        name, comps = m.group(1), m.group(2)
        nm = name.split(" (")[0].split("  ")[0].lstrip("◆↳ ")
        cls = ' class="new"' if nm in added else ""
        cs = "".join(f'<span class="c{" new" if c.strip() in new_scripts and cls else ""}">{E(c.strip().replace("식별자:", ""))}</span>' for c in (comps or "").split(",") if c.strip())
        rest = name[len(name.split("  ")[0]):]
        out.append(f'<li{cls}><span class="n">{E(name.split("  ")[0])}</span>' + (f' <span class="from">{E(rest.strip())}</span>' if rest.strip() else "") + cs)
    if depth >= 0:
        out.append("</li>")
        for _ in range(depth):
            out.append("</ul></li>")
        out.append("</ul>")
    return "\n".join(out)


def prefab_one(p, tree_limit, link=None):
    if p["status"] == "삭제":
        return f'<h3><code class="f">{E(base(p["path"]))}</code> <span class="tag t-del">삭제</span></h3>'
    chain = "".join(f'<span>바리언트 ⟵</span><span class="box"><code class="f">{E(base(v["path"]))}</code></span>' for v in p["variant_chain"])
    st = p["stats"]
    sub = (f'덮어쓴 값 {p["variant_chain"][0]["overrides"]}개 · ' if p["variant_chain"] else "바리언트 아님(원본 프리팹) · ") + \
          f'중첩 프리팹 {len(p["nested"])}개 · 붙은 스크립트 {p["scripts"]["count"]}개(이번에 +{len(p["scripts"]["added"])} −{len(p["scripts"]["removed"])})'
    out = [f'<h3><code class="f">{E(p["path"])}</code> {status_tag({"신규": "A", "이동": "R"}.get(p["status"], "M"))}</h3>',
           f'<div class="chain"><span class="box"><code class="f">{E(base(p["path"]))}</code></span>{chain}<small>{sub}</small></div>']
    if p["nested"]:
        out.append("<p>중첩 프리팹: " + ", ".join(f'<code class="f">{E(n)}</code>' for n in p["nested"]) + "</p>")
    out.append(f'<h4>계층 <small>초록이 이번에 추가된 노드. GameObject {st["go"]}개' + (f', 앞 {min(tree_limit, len(p["tree"]))}줄 / 전체 {p["tree_total"]}줄' if p["tree_total"] > min(tree_limit, len(p["tree"])) else "") + "</small></h4>")
    out.append(tree_html(p, tree_limit))
    if link and p["tree_total"] > tree_limit:
        out.append(f'<p class="back">전체 계층은 <a href="{link}">프리팹 상세</a>.</p>')
    if p["changed"]:
        rows = "".join(f'<tr><td class="k"><code class="n">{E(c["node"])}</code></td><td data-l="컴포넌트"><code class="c">{E(c["component"].replace("식별자:", ""))}</code></td>'
                       f'<td data-l="줄">{c["lines"]}</td><td data-l="바뀐 키">' + (", ".join(f'<code class="v">{E(k)}</code>' for k in c["keys"]) or '<span class="none">값 줄만(키 없음)</span>') + "</td></tr>"
                       for c in p["changed"])
        out.append('<h4>이번에 값이 바뀐 컴포넌트</h4><div class="wrap" tabindex="0"><table class="cards"><thead><tr><th>노드</th><th>컴포넌트</th><th>바뀐 줄</th><th>바뀐 키</th></tr></thead><tbody>' + rows + "</tbody></table></div>")
    elif p["status"] != "신규":
        out.append(none("값이 바뀐 기존 컴포넌트가 없다"))
    sa = p["scripts"]["added"]
    if sa:
        rows = "".join(f'<tr><td class="k"><code class="c">{E(s["script"].replace("식별자:", ""))}</code></td><td data-l="노드"><code class="n">{E(s["node"] or "?")}</code></td></tr>' for s in sa)
        out.append('<h4>이번에 붙인 스크립트</h4><div class="wrap" tabindex="0"><table class="cards"><thead><tr><th>스크립트</th><th>노드</th></tr></thead><tbody>' + rows + "</tbody></table></div>")
    if p["scripts"]["removed"]:
        out.append(f'<p><small>떨어진 스크립트 {len(p["scripts"]["removed"])}개(노드 fileID 기준): '
                   + ", ".join(E(s["script"].replace("식별자:", "")) for s in p["scripts"]["removed"][:8]) + "</small></p>")
    if p["unresolved_guids"]:
        out.append(f'<p><span class="tag t-warn">미확인</span> 이름을 못 찾은 스크립트 guid: {E(", ".join(p["unresolved_guids"]))} (패키지 스크립트면 --pkg 로 다시 뽑는다)</p>')
    return "\n".join(out)


def prefab_section(f, tree_limit, link=None):
    if not f["prefabs"]:
        return none("이번 변경에 프리팹(.prefab) 파일이 없다")
    return "\n".join(prefab_one(p, tree_limit, link) for p in f["prefabs"])


# ---------- 조립 ----------
def stats(f):
    t = f["types"]
    nodes = sum(len(p.get("added_nodes", [])) for p in f["prefabs"])
    cells = [(len(f["files"]), f'바뀐 파일 (+{f["lines"]["added"]} −{f["lines"]["removed"]})'),
             (len(f["prefabs"]), "프리팹" + (" (바리언트 " + str(sum(1 for p in f["prefabs"] if p.get("variant_of"))) + ")" if f["prefabs"] else "")),
             (f'{len(t["new"])} / {len(t["changed"])}', "새 타입 / 손댄 기존 타입"),
             (nodes, "새 프리팹 노드")]
    return "".join(f'<div class="stat"><b>{E(str(v))}</b><span>{E(k)} <span class="tag t-fact">사실</span></span></div>' for v, k in cells) + \
        '<div class="stat"><b class="todo">?</b><span>위험 <span class="tag t-note">해설</span></span></div>'


def meta(f, label):
    t = f["target"]
    what = f'PR #{t["pr"]}' if t["pr"] else (t["range"] or "커밋")
    return (f'<span>{E(what)}</span><span>기준 <code>{E(t["base"])}</code> → <code>{E(t["head"])}</code></span>'
            f'<span>사실 추출 {f["timing"]["전체"]}초</span><span>{E(label)}</span>')


def plan(f):
    """만들 상세 장 목록. 작은 변경이면 빈 목록(개요 한 장)"""
    cs = len(f["cs_diff"])
    if not f["prefabs"] and not f["types"]["new"] and cs <= SMALL_CS_MAX:
        return []
    pages = [("code", "코드 구조"), ("proof", "동작·증거"), ("risk", "결정·위험")]
    if f["prefabs"]:
        pages.insert(1, ("prefab", "프리팹·씬"))
    if len(f["files"]) >= FILES_PAGE_MIN:
        pages.append(("files", "파일별 해설"))
    return pages


def detail_body(key, f):
    if key == "code":
        return (f'<section id="class"><h2>클래스 변경 <span class="tag t-fact">사실</span></h2>{class_section(f)}</section>\n'
                f'<section><h2>구조 도식 <span class="tag t-note">해설</span></h2>{todo("과거 → 현재 클래스 도식(인라인 SVG). 바뀐 곳에 색.")}</section>\n'
                f'<section id="code"><h2>코드 변경 비교 <span class="tag t-fact">사실</span></h2>{code_section(f)}</section>')
    if key == "prefab":
        return f'<section id="prefab"><h2>프리팹 <span class="tag t-fact">사실</span></h2>{prefab_section(f, 10 ** 6)}</section>'
    if key == "proof":
        return ('<section><h2>시나리오별 전·후 <span class="tag t-note">해설</span></h2>'
                + todo("검증 단계 녹화를 아티팩트 자산으로 올려 &lt;video&gt; 로 넣는다. 없으면 \"녹화 없음 — 이유\".") + "</section>\n"
                '<section><h2>검증 결과 <span class="tag t-fact">사실</span></h2>' + todo("<code>명령 — 결과</code> 표. 출처(커밋·시각)를 붙인다.") + "</section>")
    if key == "risk":
        return ('<section><h2>정한 것과 버린 대안 <span class="tag t-note">해설</span></h2>' + todo("판단마다 고른 것·버린 것·이유. 없으면 \"없음 — 이유\".") + "</section>\n"
                '<section><h2>확인 못 한 것과 위험 <span class="tag t-warn">미확인</span></h2>' + todo("없으면 \"없음 — 이유\".") + "</section>\n"
                '<section><h2>출시 전 바꿀 것 <span class="tag t-note">해설</span></h2>' + todo("임시 값·디버그 스위치. 없으면 \"없음 — 이유\".") + "</section>")
    if key == "files":
        rows = "".join(f'<tr><td class="k">{status_tag(x["status"])}</td><td data-l="파일"><code class="f">{E(x["path"])}</code></td><td data-l="해설" class="todo">한 줄</td></tr>' for x in f["files"])
        return ('<section><h2>파일별 해설</h2><p>의존 순서로 묶어 다시 정렬한다. 파일 목록은 <span class="tag t-fact">사실</span>, 해설 칸은 봇이 쓴다.</p>'
                '<div class="wrap" tabindex="0"><table class="cards"><thead><tr><th>상태</th><th>파일</th><th>해설</th></tr></thead><tbody>' + rows + "</tbody></table></div></section>")
    raise KeyError(key)


def render(f, out, since):
    css = tpl("style.css")
    t = f["target"]
    name = f'PR {t["pr"]}' if t["pr"] else t["head"]
    h1 = E(t["title"])
    search = f'{name} 변경 문서. {t["title"]}. 과거·현재 구조, 클래스 변경, 코드 전·후 비교, 프리팹 계층과 바뀐 값, 검증과 미확인 항목.'
    pages = plan(f)
    os.makedirs(out, exist_ok=True)
    det = ""
    if pages:
        det = ('  <section class="details"><h2>상세 장</h2><p>큰 변경이라 개요 아래 한 단계만 나눴다.</p><ul class="plain">'
               + "".join(f'<li><a href="{k}.html">{E(v)}</a></li>' for k, v in pages) + "</ul></section>")
    sincehtml = ""
    if since:
        with open(since) as fp:
            sincehtml = f'  <section class="since"><h2>지난번 이후 바뀐 것</h2>{fp.read()}</section>'
    links = {k: f"{k}.html" for k, _ in pages}
    over = fill(tpl("overview.html"), CSS=css, TITLE=E(f"{name} 변경 문서"), SEARCH=E(search), KIND="설명", H1=h1,
                META=meta(f, "개요"), SINCE=sincehtml, DETAILS=det, STATS=stats(f), CLASS=class_section(f),
                CODE=code_section(f, OVERVIEW_HUNK_MAX if "code" in links else None, links.get("code")),
                REUSE=reuse_section(f), PROOF_ATTR=' data-needs-video="1"' if any(x["path"].endswith(VIDEO_EXT) for x in f["files"]) else "", PREFAB=prefab_section(f, OVERVIEW_TREE_MAX if "prefab" in links else 10 ** 6, links.get("prefab")))
    written = [os.path.join(out, "index.html")]
    with open(written[0], "w") as fp:
        fp.write(over)
    for k, v in pages:
        page = fill(tpl("detail.html"), CSS=css, TITLE=E(f"{name} {v}"), SEARCH=E(f"{name} 변경 문서 상세: {v}. {t['title']}"),
                    KIND="설명", H1=E(f"{v} — {t['title']}"), META=meta(f, f"상세: {v}"), BODY=detail_body(k, f))
        p = os.path.join(out, f"{k}.html")
        with open(p, "w") as fp:
            fp.write(page)
        written.append(p)
    return written


def design(out, title, since):
    sincehtml = ""
    if since:
        with open(since) as fp:
            sincehtml = f'  <section class="since"><h2>지난번 이후 바뀐 것</h2>{fp.read()}</section>'
    page = fill(tpl("design.html"), CSS=tpl("style.css"), TITLE=E(title), SEARCH=E(f"{title}. 구현 전 설계·구조 확인 한 장."),
                H1=E(title), META="<span>설계·구조 확인</span>", SINCE=sincehtml)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as fp:
        fp.write(page)
    return [out]


# 녹화가 있어야 하는 변경: 프리팹·씬·셰이더·UI
VIDEO_EXT = (".prefab", ".unity", ".shader", ".shadergraph", ".uxml", ".uss")


def check(paths):
    """남은 작성 칸·빈 칸·뼈대 태그를 셈"""
    files = []
    for p in paths:
        files += [os.path.join(p, x) for x in sorted(os.listdir(p)) if x.endswith(".html")] if os.path.isdir(p) else [p]
    problems = []
    for p in files:
        s = re.sub(r"<!--.*?-->", "", open(p).read(), flags=re.S)
        n = len(re.findall(r'class="[^"]*\btodo\b', s))
        if n:
            problems.append({"file": p, "problem": f"작성 칸 {n}개가 남음", "fix": "해설을 쓰거나 \"없음 — 이유\" 로 바꾼다"})
        # 아티팩트는 본 페이지만 뼈대로 감쌈. 상세 장(files 로 올림)은 doctype 이 있어야 표준 모드로 그려짐
        main_page = os.path.basename(p) == "index.html" or 'content="구조안"' in s
        if main_page and re.search(r"<(?:!doctype|html|head|body)\b", s, re.I):
            problems.append({"file": p, "problem": "문서 뼈대 태그가 있음", "fix": "아티팩트가 감싸므로 doctype·html·head·body 를 지운다"})
        if not main_page and not s.lstrip().lower().startswith("<!doctype html"):
            problems.append({"file": p, "problem": "상세 장에 doctype 이 없음", "fix": "change_doc.py render 로 다시 만든다"})
        if re.search(r"<script[^>]+src=\"(?!https://(cdnjs\.cloudflare\.com|cdn\.jsdelivr\.net/npm/|unpkg\.com))", s):
            problems.append({"file": p, "problem": "허용되지 않은 외부 스크립트", "fix": "cdnjs·jsdelivr·unpkg 의 고정 버전만 쓴다"})
        for sec in re.findall(r"<section[^>]*>\s*<h2>.*?</h2>\s*</section>", s, re.S):
            problems.append({"file": p, "problem": "내용 없는 칸: " + re.sub("<[^>]+>", "", sec)[:30].strip(), "fix": "내용 또는 \"없음 — 이유\""})
    texts = {p: open(p).read() for p in files}
    needs = [p for p, s in texts.items() if "data-needs-video" in s]
    if needs and not any("<video" in s for s in texts.values()):
        problems.append({"file": needs[0], "problem": "프리팹·셰이더·UI 가 바뀐 변경인데 녹화(<video>)가 없음",
                         "fix": "검증 단계 녹화를 아티팩트 자산으로 올려 <video> 로 넣는다. 이유 한 줄로는 통과하지 않는다"})
    return files, problems


EPILOG = """예:
  change_doc.py render facts.json --out out/pr-1646            # index.html + 상세 장
  change_doc.py render facts.json --out out/pr-1646 --since changes.html
  change_doc.py design --title "상점 일일 구매 제한 설계" --out out/design.html
  change_doc.py check out/pr-1646                               # 남은 작성 칸이 있으면 종료 1

사실 칸은 facts.json 에서만 채운다. 해설·미확인 칸(class="todo")은 봇이 고친다."""


def main(argv=None):
    ap = argparse.ArgumentParser(prog="change_doc.py", description=__doc__.split("\n")[0], epilog=EPILOG,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="facts.json → 개요(index.html)와 상세 장")
    r.add_argument("facts"); r.add_argument("--out", required=True)
    r.add_argument("--since", help="\"지난번 이후 바뀐 것\" HTML 조각 파일(수정 뒤 갱신 때)")
    d = sub.add_parser("design", help="설계·구조 확인 한 장 양식")
    d.add_argument("--title", required=True); d.add_argument("--out", required=True); d.add_argument("--since")
    c = sub.add_parser("check", help="남은 작성 칸·빈 칸·뼈대 태그 검사")
    c.add_argument("paths", nargs="+")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "render":
            with open(a.facts) as fp:
                f = json.load(fp)
            print(json.dumps({"written": render(f, a.out, a.since), "pages": [k for k, _ in plan(f)]}, ensure_ascii=False))
        elif a.cmd == "design":
            print(json.dumps({"written": design(a.out, a.title, a.since)}, ensure_ascii=False))
        else:
            files, probs = check(a.paths)
            print(json.dumps({"files": files, "problems": probs}, ensure_ascii=False, indent=1))
            return 1 if probs else 0
    except (OSError, json.JSONDecodeError, KeyError) as e:
        print(f"오류: {e}. facts.json 은 extract_facts.py 출력이어야 한다.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
