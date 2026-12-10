#!/usr/bin/env python3
"""변경 문서 사실 추출: PR·커밋 범위의 프리팹·C# 사실을 git 만으로(Unity 없이) JSON 으로 뽑음.

읽기 전용(git show/diff/grep/log 만 호출). 대화형 입력 없음.
종료 코드: 0 성공, 1 대상 없음(PR 병합 커밋·범위를 못 찾음), 2 사용법 오류.
"""
import argparse, os, re, subprocess, sys, time, json

REPO = "."

T0 = time.time()
TIMES = {}


def git(*a):
    return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True, errors="replace").stdout


def lap(name, t):
    TIMES[name] = TIMES.get(name, 0) + time.time() - t


# ---------- guid 색인 ----------
def guid_index(rev):
    t = time.time()
    out = git("grep", "-E", "^guid: ", rev, "--", "*.cs.meta", "*.prefab.meta", "*.dll.meta")
    idx = {}
    for line in out.splitlines():
        m = re.match(r"^[0-9a-f]+:(.*)\.meta:guid: ([0-9a-f]{32})", line)
        if m:
            idx[m.group(2)] = m.group(1)
    lap("guid 색인", t)
    return idx


PKG_CACHE = {}


def pkg_lookup(guid, pkg):
    if guid in PKG_CACHE:
        return PKG_CACHE[guid]
    if pkg and os.path.isdir(pkg) and "_built" not in PKG_CACHE:
        t = time.time()
        r = subprocess.run(["grep", "-r", "--include=*.cs.meta", "--include=*.dll.meta", "-m1", "^guid: ", pkg],
                           capture_output=True, text=True, errors="replace").stdout.splitlines()
        for line in r:
            m = re.match(r"^(.*)\.meta:guid: ([0-9a-f]{32})", line)
            if m:
                PKG_CACHE[m.group(2)] = "pkg:" + os.path.basename(m.group(1))
        PKG_CACHE["_built"] = len(r)
        lap("패키지 캐시 색인(1회)", t)
    return PKG_CACHE.get(guid)


# ---------- Unity YAML ----------
HDR = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?\s*$", re.M)
REF = r"\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?(?:, type: \d+)?\}"


def ref(body, key):
    m = re.search(rf"^\s*{key}: {REF}", body, re.M)
    return (int(m.group(1)), m.group(2)) if m else (0, None)


class Doc:
    __slots__ = ("cls", "id", "stripped", "type", "body")


def parse(text):
    docs = {}
    ms = list(HDR.finditer(text))
    for i, m in enumerate(ms):
        d = Doc()
        d.cls, d.id, d.stripped = int(m.group(1)), int(m.group(2)), bool(m.group(3))
        d.body = text[m.end():ms[i + 1].start() if i + 1 < len(ms) else len(text)]
        tm = re.match(r"\s*(\w+):", d.body)
        d.type = tm.group(1) if tm else "?"
        docs[d.id] = d
    return docs


class Prefab:
    def __init__(self, rev, path, idx, pkg, cache):
        self.rev, self.path, self.idx, self.pkg, self.cache = rev, path, idx, pkg, cache
        t = time.time()
        self.text = git("show", f"{rev}:{path}")
        self.docs = parse(self.text)
        lap("프리팹 읽기·파싱", t)
        self.unresolved = []
        self.instances = {i: d for i, d in self.docs.items() if d.cls == 1001}
        self.variant_of = None
        for i, d in self.instances.items():
            if ref(d.body, "m_TransformParent")[0] == 0:
                self.variant_of = (ref(d.body, "m_SourcePrefab")[1], i)

    def script(self, d):
        fid, guid = ref(d.body, "m_Script")
        if not guid:
            return "MonoBehaviour(?)"
        p = self.idx.get(guid)
        if p:
            base = os.path.basename(p)
            return base[:-3] if base.endswith(".cs") else f"{base}#{fid}"
        n = pkg_lookup(guid, self.pkg)
        if n:
            return n[:-3] if n.endswith(".cs") else f"{n}#{fid}"
        m = re.search(r"m_EditorClassIdentifier: \S*?::(\S+)", d.body)
        if m:
            return "식별자:" + m.group(1).split(".")[-1]
        self.unresolved.append(guid)
        return f"?guid:{guid[:8]}"

    def comp_label(self, d):
        return self.script(d) if d.cls == 114 else d.type

    def go_name(self, d):
        m = re.search(r"^\s*m_Name: (.*)$", d.body, re.M)
        return m.group(1).strip() if m else "?"

    def source(self, guid):
        p = self.idx.get(guid)
        if not p:
            return None
        key = (self.rev, p)
        if key not in self.cache:
            self.cache[key] = Prefab(self.rev, p, self.idx, self.pkg, self.cache)
        return self.cache[key]

    def root_name(self):
        """이 프리팹 뿌리 GameObject 이름(바리언트면 덮어쓴 이름 또는 원본 이름)"""
        if self.variant_of:
            guid, iid = self.variant_of
            return self.inst_name(iid)
        for d in self.docs.values():
            if d.cls in (4, 224) and not d.stripped and ref(d.body, "m_Father")[0] == 0:
                g = self.docs.get(ref(d.body, "m_GameObject")[0])
                return self.go_name(g) if g else "?"
        return "?"

    def inst_name(self, iid):
        d = self.instances[iid]
        m = re.search(r"propertyPath: m_Name\s*\n\s*value: (.*)", d.body)
        if m:
            return m.group(1).strip()
        src = self.source(ref(d.body, "m_SourcePrefab")[1])
        return src.root_name() if src else "?(원본 없음)"

    def comps_of(self, go):
        out = []
        for cid in re.findall(r"- component: \{fileID: (-?\d+)\}", go.body):
            c = self.docs.get(int(cid))
            if c and c.cls not in (4, 224):
                out.append(self.comp_label(c))
        return out

    # 트리: (이름, 종류, 컴포넌트[], 자식[])  종류: go | nested | base
    def tree(self, depth=0):
        lines = []
        stats = {"go": 0, "nested": 0, "added_under_instance": 0, "orphans": 0}
        tr_of_inst = {}   # 인스턴스 → 그 인스턴스의 stripped Transform 들
        for d in self.docs.values():
            if d.cls in (4, 224) and d.stripped:
                tr_of_inst.setdefault(ref(d.body, "m_PrefabInstance")[0], []).append(d)
        kids = {}         # 부모 Transform id → 자식 Transform id (m_Father 기준, m_Children 이 없는 stripped 부모용)
        for d in self.docs.values():
            if d.cls in (4, 224) and not d.stripped:
                kids.setdefault(ref(d.body, "m_Father")[0], []).append(d.id)
        inst_kids = {}    # 부모 Transform id → 중첩 인스턴스 id
        for i, d in self.instances.items():
            inst_kids.setdefault(ref(d.body, "m_TransformParent")[0], []).append(i)
        seen = set()

        def emit_inst(iid, ind):
            d = self.instances[iid]
            guid = ref(d.body, "m_SourcePrefab")[1]
            sp = self.idx.get(guid)
            n_mod = len(re.findall(r"^\s*- target:", d.body, re.M))
            added_c = len(re.findall(r"addedObject:", d.body.split("m_AddedComponents:")[-1])) if "m_AddedComponents:" in d.body else 0
            stats["nested"] += 1
            lines.append(f"{'  ' * ind}◆ {self.inst_name(iid)}  ⟵ 프리팹 인스턴스: {os.path.basename(sp) if sp else '?guid:' + str(guid)[:8]} (덮어쓴 값 {n_mod}개)")
            # 인스턴스 안쪽 노드에 이 파일이 덧붙인 것: stripped Transform 을 부모로 삼는 일반 Transform
            srcp = self.source(guid)
            def deep(pf, fid, hops=0):
                """원본 파일에 없으면 '인스턴스 fileID XOR 원본 fileID' 규칙으로 한 단계씩 안쪽 프리팹을 따라감"""
                if pf is None or hops > 6:
                    return None
                if fid in pf.docs and not pf.docs[fid].stripped:
                    return pf, fid, hops
                for i2, d2 in pf.instances.items():
                    inner = pf.source(ref(d2.body, "m_SourcePrefab")[1])
                    for cand in ((fid ^ i2) & 0x7FFFFFFFFFFFFFFF, fid ^ i2):
                        r = deep(inner, cand, hops + 1)
                        if r:
                            return r
                return None

            def where(fid, is_tr=True):
                if srcp is None:
                    return f"원본 fileID {fid} (원본 프리팹 못 찾음)"
                r = deep(srcp, fid)
                if r is None:
                    stats["unresolved_src"] = stats.get("unresolved_src", 0) + 1
                    return f"원본 fileID {fid} (못 찾음)"
                pf2, f2, hops = r
                if hops:
                    stats["xor_resolved"] = stats.get("xor_resolved", 0) + 1
                dd = pf2.docs[f2]
                gid = ref(dd.body, "m_GameObject")[0] if is_tr else f2
                return ("원본의 " if not hops else f"{hops}단계 안쪽 {os.path.basename(pf2.path)} 의 ") + (pf2.path_of(gid) or f"fileID {f2}")
            for st in tr_of_inst.get(iid, []):
                src_fid = where(ref(st.body, "m_CorrespondingSourceObject")[0])
                for k in kids.get(st.id, []):
                    stats["added_under_instance"] += 1
                    lines.append(f"{'  ' * (ind + 1)}↳ ({src_fid} 아래에 추가)")
                    emit_tr(k, ind + 2)
                for k in inst_kids.get(st.id, []):
                    lines.append(f"{'  ' * (ind + 1)}↳ ({src_fid} 아래에 추가)")
                    emit_inst(k, ind + 2)
            # 인스턴스 안쪽 GameObject 에 덧붙인 컴포넌트: stripped GameObject 를 m_GameObject 로 가리키는 컴포넌트
            for g in self.docs.values():
                if g.cls == 1 and g.stripped and ref(g.body, "m_PrefabInstance")[0] == iid:
                    cs = [self.comp_label(c) for c in self.docs.values()
                          if c.cls not in (1, 4, 224, 1001) and not c.stripped and ref(c.body, "m_GameObject")[0] == g.id]
                    if cs:
                        lines.append(f"{'  ' * (ind + 1)}↳ ({where(ref(g.body, 'm_CorrespondingSourceObject')[0], False)} 에 컴포넌트 추가) [{', '.join(cs)}]")

        def emit_tr(tid, ind):
            if tid in seen:
                return
            seen.add(tid)
            d = self.docs.get(tid)
            if d is None:
                lines.append(f"{'  ' * ind}?(없는 Transform {tid})")
                return
            if d.stripped:
                iid = ref(d.body, "m_PrefabInstance")[0]
                if iid in self.instances and ("i", iid) not in seen:
                    seen.add(("i", iid))
                    emit_inst(iid, ind)
                return
            g = self.docs.get(ref(d.body, "m_GameObject")[0])
            stats["go"] += 1
            name = self.go_name(g) if g else "?"
            active = "" if (g and re.search(r"m_IsActive: 1", g.body)) else " (꺼짐)"
            cs = self.comps_of(g) if g else []
            lines.append(f"{'  ' * ind}{name}{active}" + (f"  [{', '.join(cs)}]" if cs else ""))
            for c in re.findall(r"^\s*- \{fileID: (-?\d+)\}", d.body.split("m_Children:")[-1].split("m_Father:")[0], re.M) if "m_Children:" in d.body else []:
                emit_tr(int(c), ind + 1)

        if self.variant_of:
            seen.add(("i", self.variant_of[1]))
            emit_inst(self.variant_of[1], 0)
        for tid in kids.get(0, []):
            emit_tr(tid, 0)
        # 어디에도 안 걸린 것
        for d in self.docs.values():
            if d.cls in (4, 224) and not d.stripped and d.id not in seen:
                stats["orphans"] += 1
        return lines, stats

    def script_map(self):
        """(GameObject fileID, 스크립트 이름) 집합과 GameObject 이름표"""
        pairs, names = set(), {}
        for d in self.docs.values():
            if d.cls == 114 and not d.stripped:
                gid = ref(d.body, "m_GameObject")[0]
                g = self.docs.get(gid)
                if g is None:
                    nm = "?(없는 GameObject)"
                elif g.stripped:
                    nm = f"(중첩/원본 프리팹 안쪽 노드, 원본 fileID {ref(g.body, 'm_CorrespondingSourceObject')[0]})"
                else:
                    nm = self.go_name(g)
                names[gid] = nm
                pairs.add((gid, self.script(d)))
        return pairs, names

    def path_of(self, gid):
        g = self.docs.get(gid)
        if g is None or g.stripped:
            return None
        tr = None
        for cid in re.findall(r"- component: \{fileID: (-?\d+)\}", g.body):
            c = self.docs.get(int(cid))
            if c and c.cls in (4, 224):
                tr = c
        parts = [self.go_name(g)]
        hops = 0
        while tr is not None and hops < 50:
            f = ref(tr.body, "m_Father")[0]
            p = self.docs.get(f)
            if p is None:
                break
            if p.stripped:
                parts.append("◆(프리팹 인스턴스 안쪽)")
                break
            pg = self.docs.get(ref(p.body, "m_GameObject")[0])
            parts.append(self.go_name(pg) if pg else "?")
            tr, hops = p, hops + 1
        return "/".join(reversed(parts))


# ---------- C# ----------
DECL = re.compile(
    r"^[ \t]*(?:\[[^\]\n]*\][ \t]*)*((?:(?:public|internal|private|protected|static|sealed|abstract|partial|readonly|unsafe|new|file)\s+)*)"
    r"(class|struct|interface|enum|record(?:\s+struct|\s+class)?)\s+([A-Za-z_]\w*)\s*(<[^>{]*>)?\s*(?:\([^)]*\)\s*)?(?::\s*([^{;\n]*?))?\s*(?:where\b[^{]*)?(?:\{|$)", re.M)


def strip_cs(src):
    # 줄 번호를 지키려고 여러 줄 주석은 줄바꿈만 남김
    src = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    src = re.sub(r'@"(?:[^"]|"")*"', '""', src)
    src = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', src)
    return src


def split_bases(s):
    out, depth, cur = [], 0, ""
    for ch in s or "":
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def decls(src):
    res = []
    s = strip_cs(src)
    for m in DECL.finditer(s):
        res.append({"kind": m.group(2), "name": m.group(3), "generic": m.group(4) or "", "bases": split_bases(m.group(5)),
                    "line": s.count("\n", 0, m.start(3)) + 1})
    for i, d in enumerate(res):
        d["end"] = res[i + 1]["line"] if i + 1 < len(res) else 10 ** 9
    return res


def type_index(rev):
    """기준 커밋에 선언된 타입 이름 → 파일 목록 (정규식, 한 줄 선언만)"""
    t = time.time()
    out = git("grep", "-E", r"^[[:space:]]*((public|internal|private|protected|static|sealed|abstract|partial|readonly)[[:space:]]+)*(class|struct|interface|enum|record)[[:space:]]+[A-Za-z_][A-Za-z0-9_]*", rev, "--", "*.cs")
    idx = {}
    for line in out.splitlines():
        m = re.match(r"^[0-9a-f]+:([^:]+):(.*)$", line)
        if not m:
            continue
        dm = re.search(r"\b(class|struct|interface|enum|record)\s+([A-Za-z_]\w*)", m.group(2))
        if dm:
            idx.setdefault(dm.group(2), []).append((dm.group(1), m.group(1)))
    lap("타입 색인", t)
    return idx



# ---------- C# diff hunk ----------
HUNK = re.compile(r"-(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)")


def cs_hunks(base, head, old_path, new_path):
    """변경 전·후 두 열로 놓을 행 목록. 지운 줄·더한 줄을 짝지어 한 행에 둠"""
    text = git("diff", "-U3", "-M", base, head, "--", old_path, new_path)
    out = []
    for h in re.split(r"(?m)^@@ ", text)[1:]:
        head_line, _, body = h.partition("\n")
        m = HUNK.match(head_line)
        if not m:
            continue
        a, b, ctx = int(m.group(1)), int(m.group(2)), m.group(3).strip()
        rows, dels, adds = [], [], []

        def flush():
            for i in range(max(len(dels), len(adds))):
                rows.append({"old": dels[i] if i < len(dels) else None,
                             "new": adds[i] if i < len(adds) else None, "kind": "chg"})
            dels.clear(); adds.clear()
        for l in body.split("\n"):
            if not l or l[0] not in " +-":
                continue
            if l[0] == "-":
                dels.append([a, l[1:]]); a += 1
            elif l[0] == "+":
                adds.append([b, l[1:]]); b += 1
            else:
                flush(); rows.append({"old": [a, l[1:]], "new": [b, l[1:]], "kind": "ctx"}); a += 1; b += 1
        flush()
        fn = re.search(r"([A-Za-z_]\w*)\s*\(", ctx)
        out.append({"context": ctx, "func": fn.group(1) if fn else None, "rows": rows})
    return out


# 선언 줄만: 접근·저장 한정자가 하나 이상 있어야 함(지역 변수·호출 배제)
MOD = r"(?:public|private|protected|internal|static|readonly|override|virtual|async|sealed|abstract|const|new|partial|event|extern|unsafe|volatile)"
MEMBER = re.compile(r"^\s*((?:\[[^\]]*\]\s*)*)((?:" + MOD + r"\s+)+)(?!class\b|struct\b|interface\b|enum\b|record\b)"
                    r"([\w<>\[\],.?() ]+?\s+)?([A-Za-z_]\w*)\s*(\(|<[^>]*>\s*\(|=>|=|;|\{)")
TYPE_DECL = re.compile(r"\b(record\s+struct|record\s+class|class|struct|interface|enum|record)\s+([A-Za-z_]\w*)")


ACCESS = re.compile(r"\b(?:public|private|protected|internal|readonly|override|virtual|sealed|abstract|async|new|partial|extern|unsafe|volatile)\s+")


def signature(lines, k):
    """lines[k] 부터 괄호가 닫힐 때까지 이어 붙인 선언 머리. 몸통·초기값은 뺌"""
    text, depth, i = "", 0, k
    while i < len(lines):
        ln, t = lines[i]
        if i > k and ln != lines[i - 1][0] + 1:
            break
        text += (" " if text else "") + t.strip()
        depth = text.count("(") - text.count(")")
        if depth <= 0:
            break
        i += 1
    text = re.sub(r"//.*", "", text)
    for cut in (" =>", "{", ";"):
        if cut in text:
            text = text[:text.index(cut)]
    if "(" not in text.split("=")[0]:
        text = text.split(" =")[0]
    text = re.sub(r"^(?:\[[^\]]*\]\s*)+", "", text)
    return re.sub(r"\s+", " ", ACCESS.sub("", text)).strip()


def member_decls(lines):
    """[(줄, 글)] → {이름: {kind, public, type, sig, line, attrs}}. kind: type | method | field | serialized | property"""
    out, prev_attr = {}, ""
    for k, (ln, l) in enumerate(lines):
        st = l.strip()
        if st.startswith(("using ", "//", "return ")):
            continue
        if re.fullmatch(r"(\[[^\]]*\]\s*)+", st):
            prev_attr = st
            continue
        tm = TYPE_DECL.search(strip_cs(l))
        if tm and re.match(r"^\s*(?:\[[^\]]*\]\s*)*(?:" + MOD + r"\s+)*(class|struct|interface|enum|record)\b", strip_cs(l)):
            out[tm.group(2)] = {"kind": "type", "public": "public" in l[:l.find(tm.group(1))], "type": "",
                                "sig": signature(lines, k), "line": ln, "attrs": prev_attr}
            prev_attr = ""
            continue
        m = MEMBER.match(l)
        if m:
            attrs, mods, name, tail = m.group(1) + prev_attr, m.group(2), m.group(4), m.group(5)
            if m.group(3) is None and tail != "(":
                prev_attr = ""
                continue
            kind = "method" if tail.endswith("(") else ("property" if tail in ("{", "=>") else ("serialized" if "SerializeField" in attrs else "field"))
            out[name] = {"kind": kind, "public": "public" in mods, "const": "const" in mods, "type": (m.group(3) or "").strip(),
                         "sig": signature(lines, k), "line": ln, "attrs": attrs.strip()}
        prev_attr = ""
    return out


def owner_of(types, ln):
    """줄을 담은 가장 안쪽 타입 이름"""
    best = None
    for d in types:
        if d["line"] <= ln < d["end"] and (best is None or d["line"] >= best["line"]):
            best = d
    return best["name"] if best else "(파일)"


def outline(path, status, da, dd, retyped, head_types, base_types):
    """타입별 선언 윤곽: [{type, kind, bases, status, lines:[{sign, sig, kind, group, line, side, note}]}]"""
    groups = {}
    meta = {d["name"]: d for d in base_types}
    meta.update({d["name"]: d for d in head_types})
    new_names = {d["name"] for d in head_types} - {d["name"] for d in base_types}

    def add(owner, e):
        g = groups.setdefault(owner, [])
        g.append(e)
    rt = {r["name"] for r in retyped}

    def ser(v):
        # [SerializeField] 또는 public 인스턴스 필드(Unity 가 저장)
        return v["kind"] == "serialized" or (v["kind"] == "field" and v["public"] and not v.get("const") and not v["sig"].startswith("static "))
    added_ser = {n: v for n, v in da.items() if ser(v) and n not in dd}
    removed_ser = {n: v for n, v in dd.items() if ser(v) and n not in da}
    for side, src, types in (("-", dd, base_types), ("+", da, head_types)):
        other = da if side == "-" else dd
        for n, v in src.items():
            if v["kind"] == "type":
                continue
            if n in other and n not in rt:
                continue
            note = None
            if n in rt:
                note = "타입 바뀜"
            elif side == "-" and ser(v):
                note = "직렬화 필드 제거 — 프리팹 값이 버려짐"
            pub = v["public"] or v["kind"] == "serialized"
            grp = 0 if pub and v["kind"] in ("field", "serialized", "property") else (1 if pub and v["kind"] in ("method", "ctor") else 2)
            if v.get("const"):
                grp = 2
            sig = ("[SerializeField] " if v["kind"] == "serialized" else "") + v["sig"]
            add(owner_of(types, v["line"]), {"sign": side, "name": n, "sig": sig, "kind": v["kind"], "group": grp,
                                             "line": v["line"], "side": "old" if side == "-" else "new", "note": note})
    out = []
    for owner, ls in groups.items():
        d = meta.get(owner, {})
        ls.sort(key=lambda e: (e["group"], e["name"], e["sign"] == "+"))
        # 직렬화 필드가 빠지고 새로 생겼는데 FormerlySerializedAs 가 없으면 이름만 바뀐 경우 값이 사라짐
        rm = sum(1 for e in ls if e["sign"] == "-" and e["note"] == "직렬화 필드 제거 — 프리팹 값이 버려짐")
        ad = sum(1 for e in ls if e["sign"] == "+" and e["name"] in added_ser and "FormerlySerializedAs" not in added_ser[e["name"]]["attrs"])
        rename = f"직렬화 필드 {rm}개 제거·{ad}개 추가, FormerlySerializedAs 없음 — 이름만 바뀐 것이면 프리팹 값이 사라짐" if rm and ad else None
        out.append({"type": owner, "kind": d.get("kind", ""), "bases": d.get("bases", []), "rename_warn": rename,
                    "status": "새 타입" if owner in new_names else "변경", "lines": ls})
    order = [d["name"] for d in head_types]
    out.sort(key=lambda o: order.index(o["type"]) if o["type"] in order else 999)
    return out


# ---------- 대상 ----------
def resolve(args):
    """(기준, 대상, 제목). 못 찾으면 None"""
    if args.range:
        if ".." not in args.range:
            return None
        b, h = args.range.split("..", 1)
        base, head = git("rev-parse", "--verify", "-q", b).strip(), git("rev-parse", "--verify", "-q", h or "HEAD").strip()
        if not base or not head:
            return None
        base = git("merge-base", base, head).strip() or base
        return base, head, git("log", "-1", "--format=%s", head).strip()
    ref_ = args.ref or "HEAD"
    if args.pr:
        for r in [ref_] + ([] if args.ref else ["--all"]):
            out = git("log", r, "--merges", "--format=%H\t%s", f"--grep=Merge pull request #{args.pr} ", "-n", "1").strip()
            if out:
                break
        if not out:
            return None
        head = out.split("\t")[0]
        title = git("log", "-1", "--format=%b", head).strip().splitlines()
        return git("rev-parse", head + "^1").strip(), head, (title[0] if title else out.split("\t", 1)[1])
    head = git("rev-parse", "--verify", "-q", ref_).strip()
    if not head:
        return None
    return git("rev-parse", head + "^1").strip(), head, git("log", "-1", "--format=%s", head).strip()


def tree_rows(lines):
    rows = []
    for l in lines:
        body = l.lstrip(" ")
        rows.append({"depth": (len(l) - len(body)) // 2, "text": body})
    return rows


def prefab_facts(st, row, idx_h, idx_b, base, head, pkg, cache, tree_max):
    path = row[-1]
    if st[0] == "D":
        return {"path": path, "status": "삭제"}
    p = Prefab(head, path, idx_h, pkg, cache)
    kind = "신규" if st[0] == "A" else ("이동" if st[0] == "R" else "변경")
    f = {"path": path, "status": kind, "variant_of": None, "variant_chain": []}
    cur, hops = p, 0
    while cur and cur.variant_of and hops < 8:
        sp = idx_h.get(cur.variant_of[0])
        n_mod = len(re.findall(r"^\s*- target:", cur.instances[cur.variant_of[1]].body, re.M))
        f["variant_chain"].append({"path": sp or "?guid:" + str(cur.variant_of[0]), "overrides": n_mod})
        cur, hops = cur.source(cur.variant_of[0]), hops + 1
    if f["variant_chain"]:
        f["variant_of"] = f["variant_chain"][0]["path"]
    f["nested"] = sorted({os.path.basename(idx_h.get(ref(d.body, "m_SourcePrefab")[1], "?"))
                          for i, d in p.instances.items() if not (p.variant_of and i == p.variant_of[1])})
    lines, stats = p.tree()
    f["stats"] = stats
    f["tree"] = tree_rows(lines[:tree_max])
    f["tree_total"] = len(lines)
    hp, hn = p.script_map()
    old = None
    bp = set()
    if st[0] != "A":
        old = Prefab(base, row[1], idx_b, pkg, cache)
        bp, _ = old.script_map()
    f["added_nodes"], f["removed_nodes"], f["changed"] = [], [], []
    if old is not None:
        f["added_nodes"] = sorted(p.path_of(i) or p.go_name(d) for i, d in p.docs.items() if d.cls == 1 and not d.stripped and i not in old.docs)
        f["removed_nodes"] = [old.path_of(i) or old.go_name(d) for i, d in old.docs.items() if d.cls == 1 and not d.stripped and i not in p.docs]
        ch = {}
        for i, d in p.docs.items():
            o = old.docs.get(i)
            if o is None or o.body == d.body or d.cls == 1:
                continue
            gid = ref(d.body, "m_GameObject")[0]
            ol, nl = o.body.splitlines(), d.body.splitlines()
            node = p.path_of(gid) or ("(프리팹 인스턴스 덮어쓰기)" if d.cls == 1001 else "(중첩 안쪽)")
            comp = "PrefabInstance" if d.cls == 1001 else (p.comp_label(d) if d.cls not in (4, 224) else d.type)
            e = ch.setdefault((node, comp), {"node": node, "component": comp, "lines": 0, "keys": set()})
            diff = set(ol) ^ set(nl)
            e["lines"] += len(diff)
            for l in diff:
                km = re.match(r"\s*-?\s*(?:propertyPath: )?([A-Za-z_][\w.\[\]]*):?", l)
                if km:
                    e["keys"].add(km.group(1))
        for e in sorted(ch.values(), key=lambda e: -e["lines"]):
            e["keys"] = sorted(e["keys"])[:12]
            f["changed"].append(e)
    proj = lambda s: not s.startswith("pkg:") and not s.startswith("?")
    f["scripts"] = {
        "count": len(hp),
        "added": [{"script": s, "node": p.path_of(g) or hn.get(g)} for g, s in sorted(hp - bp, key=lambda x: (not proj(x[1]), x[1], p.path_of(x[0]) or ""))],
        "removed": [{"script": s, "node_file_id": g} for g, s in sorted(bp - hp)],
    }
    f["unresolved_guids"] = sorted({g[:8] for g in p.unresolved})
    return f


def build(args):
    t_all = time.time()
    r = resolve(args)
    if r is None:
        return None
    base, head, title = r
    ns = [l.split("\t") for l in git("diff", "--name-status", "-M", base, head).splitlines() if l]
    st = git("diff", "--shortstat", base, head).strip()
    ins = int(re.search(r"(\d+) insertion", st).group(1)) if "insertion" in st else 0
    dele = int(re.search(r"(\d+) deletion", st).group(1)) if "deletion" in st else 0
    out = {"target": {"pr": args.pr, "range": args.range, "base": base[:10], "head": head[:10], "title": title},
           "files": [{"status": row[0][0], "path": row[-1], "old_path": row[1] if row[0][0] == "R" else None} for row in ns],
           "lines": {"added": ins, "removed": dele}, "prefabs": [], "types": {}, "cs_diff": [], "timing": {}}
    idx_h, idx_b = guid_index(head), guid_index(base)
    cache = {}
    for row in ns:
        if row[-1].endswith(".prefab"):
            out["prefabs"].append(prefab_facts(row[0], row, idx_h, idx_b, base, head, args.pkg, cache, args.tree_max))
    hunks_of = {}
    t = time.time()
    for row in ns:
        if row[-1].endswith(".cs"):
            hunks_of[row[-1]] = cs_hunks(base, head, row[1], row[-1])
    lap("C# diff", t)
    # 타입
    tidx = type_index(base)
    t = time.time()
    new_t, changed_t, partial_t, base_ch, reuse = [], [], [], [], {}
    for row in ns:
        s0, path = row[0], row[-1]
        if not path.endswith(".cs") or s0[0] == "D":
            continue
        src = git("show", f"{head}:{path}")
        ds = decls(src)
        old = {} if s0[0] == "A" else {d["name"]: d for d in decls(git("show", f"{base}:{row[1]}"))}
        hs = hunks_of.get(path, [])
        new_ln = {r["new"][0] for h in hs for r in h["rows"] if r["kind"] == "chg" and r["new"]}
        old_ln = {r["old"][0] for h in hs for r in h["rows"] if r["kind"] == "chg" and r["old"]}
        for d in ds:
            d["file"] = path
            if d["name"] in old:
                o = old[d["name"]]
                # 같은 파일에 있었을 뿐인 타입은 뺌: 선언 범위 안에 바뀐 줄이 있어야 함
                if not any(d["line"] <= n < d["end"] for n in new_ln) and not any(o["line"] <= n < o["end"] for n in old_ln):
                    continue
                changed_t.append(d)
                if sorted(old[d["name"]]["bases"]) != sorted(d["bases"]):
                    base_ch.append({"name": d["name"], "before": old[d["name"]]["bases"], "after": d["bases"]})
            elif d["name"] in tidx:
                d["declared_in"] = tidx[d["name"]][0][1]
                partial_t.append(d)
            else:
                new_t.append(d)
        if s0[0] == "A":
            own = {d["name"] for d in ds}
            # 앞이 "." 인 이름(Mathf.Max 같은 멤버 접근)은 타입 참조가 아님
            for tk in set(re.findall(r"(?<![.\w])[A-Z][A-Za-z0-9_]{2,}\b", strip_cs(src))) - own:
                if tk in tidx:
                    reuse.setdefault(tk, set()).add(os.path.basename(path))
    newset = {d["name"] for d in new_t}
    for d in new_t:
        where = []
        for b in d["bases"]:
            bm = re.match(r"[\w.]+", b)
            bn = bm.group(0).split(".")[-1] if bm else b
            where.append("새 타입" if bn in newset else ("기존 " + tidx[bn][0][1] if bn in tidx else "외부"))
        d["base_origin"] = where
    out["types"] = {"new": new_t, "changed": changed_t, "same_name": partial_t, "base_changes": base_ch,
                    "reused": [{"name": k, "kind": tidx[k][0][0], "files": sorted({f for _, f in tidx[k]}), "used_by": sorted(v),
                                "certain": len({f for _, f in tidx[k]}) == 1}
                               for k, v in sorted(reuse.items(), key=lambda kv: -len(kv[1])) if k not in newset]}
    lap("C# 파싱", t)
    for row in ns:
        if not row[-1].endswith(".cs"):
            continue
        hunks = hunks_of[row[-1]]
        dels = [tuple(r["old"]) for h in hunks for r in h["rows"] if r["kind"] == "chg" and r["old"]]
        adds = [tuple(r["new"]) for h in hunks for r in h["rows"] if r["kind"] == "chg" and r["new"]]
        da, dd = member_decls(adds), member_decls(dels)
        head_types = decls(git("show", f"{head}:{row[-1]}")) if row[0][0] != "D" else []
        base_types = decls(git("show", f"{base}:{row[1]}")) if row[0][0] != "A" else []
        # 이름이 파일의 타입 이름과 같은 메서드는 생성자
        tnames = {d["name"] for d in head_types + base_types}
        for m in list(da.items()) + list(dd.items()):
            if m[1]["kind"] == "method" and m[0] in tnames:
                m[1]["kind"] = "ctor"
        # 전·후 양쪽에 같은 이름 선언이 있고 타입이 다르면 타입 바뀜(직렬화 참조가 끊길 수 있음)
        retyped = [{"name": n, **da[n], "before": dd[n]["type"], "after": da[n]["type"]}
                   for n in sorted(set(da) & set(dd))
                   if da[n]["kind"] in ("field", "serialized", "property") and da[n]["type"] != dd[n]["type"]]
        out["cs_diff"].append({"path": row[-1], "status": row[0][0], "hunks": hunks,
                               "members_added": [{"name": n, **da[n]} for n in sorted(set(da) - set(dd))],
                               "members_removed": [{"name": n, **dd[n]} for n in sorted(set(dd) - set(da))],
                               "members_retyped": retyped,
                               "outline": outline(row[-1], row[0][0], da, dd, retyped, head_types, base_types)})
    out["timing"] = {k: round(v, 2) for k, v in TIMES.items()}
    out["timing"]["전체"] = round(time.time() - t_all, 2)
    return out


EPILOG = """예:
  extract_facts.py --repo ~/game --pr 1646 > facts.json
  extract_facts.py --repo ~/game --range origin/dev..feat/x --out facts.json
  extract_facts.py --repo ~/game --commit abc1234

PR 은 대상 참조(--ref, 기본 HEAD, 없으면 모든 참조)에서 "Merge pull request #N " 병합 커밋을 찾는다.
squash 병합 PR 은 --commit 으로 그 커밋을 준다. 다음 단계: change_doc.py facts.json"""


def main(argv=None):
    global REPO
    ap = argparse.ArgumentParser(prog="extract_facts.py", description=__doc__.split("\n")[0],
                                 epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pr", type=int, help="병합된 PR 번호(병합 커밋을 git log 로 찾음)")
    g.add_argument("--range", help="커밋 범위 기준..대상 (기준은 merge-base 로 맞춤)")
    g.add_argument("--commit", dest="ref_commit", help="커밋 하나(첫 부모와 비교)")
    ap.add_argument("--repo", default=".", help="git 저장소 경로(기본 현재 폴더)")
    ap.add_argument("--ref", help="--pr 를 찾을 참조(예: origin/dev)")
    ap.add_argument("--pkg", help="Library/PackageCache 경로. 패키지 스크립트 guid 이름 풀이용(선택)")
    ap.add_argument("--tree-max", type=int, default=80, help="프리팹 계층 최대 줄 수(기본 80)")
    ap.add_argument("--out", help="JSON 저장 경로(기본 표준 출력)")
    args = ap.parse_args(argv)
    REPO = os.path.expanduser(args.repo)
    if git("rev-parse", "--git-dir").strip() == "":
        print(f"오류: git 저장소가 아님: {REPO}. --repo 로 게임 저장소 경로를 준다.", file=sys.stderr)
        return 2
    if args.ref_commit:
        args.ref = args.ref_commit
    facts = build(args)
    if facts is None:
        what = f"PR #{args.pr} 병합 커밋" if args.pr else (args.range or args.ref)
        print(f"오류: {what} 를 찾지 못함. git fetch 후 다시 하거나 --ref origin/dev, squash 병합이면 --commit 을 쓴다.", file=sys.stderr)
        return 1
    text = json.dumps(facts, ensure_ascii=False, indent=1)
    if args.out:
        with open(args.out, "w") as fp:
            fp.write(text)
        print(json.dumps({"out": args.out, "seconds": facts["timing"]["전체"], "prefabs": len(facts["prefabs"]),
                          "cs_files": len(facts["cs_diff"])}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
