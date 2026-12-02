#!/usr/bin/env python3
"""변경 범위(기반...브랜치)의 코드 영향 분석. 바뀐 C# 타입·에셋과 그걸 참조하는 곳(호출·상속·DI 등록·구독·직렬화 GUID)을 그래프로.
blast-radius 스킬의 Unity/C# 연결 점검표를 실행 가능한 형태로 옮긴 것. 기능 상태 문서(feature_state_doc.py)와 스킬이 같이 씀.

grep 기반이라 출발점이다: 단어 경계 검색 + 같은 이름공간·using 일치로 오탐을 줄이지만 리플렉션·문자열 호출은 못 봄.
결과는 head·base 커밋 기준으로 캐시(--cache 폴더). 같은 커밋이면 다시 계산하지 않음.

사용:
  code_impact.py --repo <저장소> --base origin/dev --head <브랜치> [--depth 1|2] [--json] [--cache DIR]
종료: 0 분석 · 2 사용법·ref 없음 · 4 git 실패"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict

TYPE_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|internal|private|protected|static|sealed|abstract|partial|readonly|ref)\s+)*"
                     r"(class|interface|struct|enum|record)\s+([A-Z]\w*)", re.M)
NS_RE = re.compile(r"^\s*namespace\s+([\w.]+)", re.M)
USING_RE = re.compile(r"^\s*using\s+(?:static\s+)?([\w.]+)\s*;", re.M)
GUID_RE = re.compile(r"^guid:\s*([0-9a-f]{32})", re.M)
ASSET_EXTS = (".prefab", ".unity", ".asset")
DATA_HINT = re.compile(r"(Addressable|/Data/|Sheet|\.json$|\.csv$)", re.I)
TEST_HINT = re.compile(r"(^|/)Tests?(/|$)|Tests?\.cs$")
# 참조 줄 → 간선 종류. 위에서부터 처음 맞는 것
EDGE_KINDS = (("di", re.compile(r"\bRegister(?:Component|Instance|Entry|Factory)?\s*[<(]")),
              ("event", re.compile(r"\.Subscribe\s*\(|\+=|\bOnNext\s*\(|\bPublish\s*\(|IPublisher<|ISubscriber<")),
              ("inherit", re.compile(r"(?:class|interface|struct|record)\s+\w+[^{]*:\s*")),
              ("call", re.compile(r"\w\s*\(")))
EDGE_NAMES = {"di": "DI 등록", "event": "이벤트·구독", "inherit": "상속·구현", "call": "호출", "ref": "타입 참조", "guid": "직렬화(프리팹·씬)"}
MAX_GREP_NAMES = 200


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=120)
    if check and r.returncode not in (0, 1):
        raise RuntimeError(f"git {' '.join(args[:3])} 실패: {r.stderr.strip()[:200]}")
    return r.stdout


def resolve(repo, ref):
    """원격 이름 우선, 없으면 로컬 이름. 못 찾으면 ''"""
    for cand in (ref, f"origin/{ref}" if not ref.startswith("origin/") else ""):
        if cand and subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", cand + "^{commit}"], capture_output=True).returncode == 0:
            return git(repo, "rev-parse", cand).strip()
    return ""


def show(repo, rev, path):
    return git(repo, "show", f"{rev}:{path}", check=False)


def asm_of(path, asmdefs):
    """파일이 속한 어셈블리(가장 가까운 상위 asmdef 이름). 없으면 Assembly-CSharp"""
    best = ""
    for d in asmdefs:
        if path.startswith(d + "/") and len(d) > len(best):
            best = d
    return asmdefs.get(best, "Assembly-CSharp")


def edge_kind(text):
    return next((k for k, rx in EDGE_KINDS if rx.search(text)), "ref")


def namespace_ok(name_ns, file_text):
    """참조 파일이 그 타입의 이름공간 안이거나 using 으로 가져오면 True. 이름공간 없는 타입은 늘 True"""
    if not name_ns:
        return True
    own = NS_RE.search(file_text)
    if own and (own.group(1) == name_ns or own.group(1).startswith(name_ns + ".") or name_ns.startswith(own.group(1) + ".")):
        return True
    return name_ns in USING_RE.findall(file_text)


def grep_refs(repo, head, names, files_glob=("*.cs",)):
    """git grep 단어 경계 검색 → [(파일, 줄, 글, 맞은 이름)]"""
    out = []
    names = sorted(names)[:MAX_GREP_NAMES]
    if not names:
        return out
    args = ["grep", "-n", "-w", "-I"]
    for n in names:
        args += ["-e", n]
    raw = git(repo, *args, head, "--", *files_glob)
    pat = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
    for ln in raw.splitlines():
        parts = ln.split(":", 3)  # <rev>:<file>:<line>:<text>
        if len(parts) < 4:
            continue
        _, f, no, text = parts
        if text.lstrip().startswith(("//", "/*", "*", "using ", "namespace ")):
            continue  # 주석·using 은 실제 연결이 아님
        for m in set(pat.findall(text)):
            out.append((f, int(no), text.strip()[:160], m))
    return out


def analyze(repo, base, head, depth=1):
    """영향 그래프 dict: nodes·edges·files(바뀐 파일 줄 수)·base·head"""
    b, h = resolve(repo, base), resolve(repo, head)
    if not (b and h):
        raise LookupError(f"ref 없음: {base if not b else head}")
    mb = git(repo, "merge-base", b, h).strip() or b
    stat = {}
    for ln in git(repo, "diff", "--numstat", f"{mb}..{h}").splitlines():
        a, d, f = (ln.split("\t") + ["", "", ""])[:3]
        if f and not f.endswith(".meta"):
            stat[f] = (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    added = set(git(repo, "diff", "--name-only", "--diff-filter=A", f"{mb}..{h}").split())
    asmdefs = {}
    for f in git(repo, "ls-tree", "-r", "--name-only", h).splitlines():
        if f.endswith(".asmdef"):
            try:
                asmdefs[os.path.dirname(f)] = json.loads(show(repo, h, f) or "{}").get("name") or os.path.basename(f)[:-7]
            except ValueError:
                asmdefs[os.path.dirname(f)] = os.path.basename(f)[:-7]
    nodes, edges = {}, []

    def node(nid, **kw):
        n = nodes.setdefault(nid, {"id": nid, "level": 9, "refs": [], "tested": False, "added": False, **kw})
        for k, v in kw.items():
            if k == "level":
                n["level"] = min(n["level"], v)
            elif v and not n.get(k):
                n[k] = v
        return n

    types = {}  # 타입 이름 → (이름공간, 파일)
    for f in stat:
        if f.endswith(".cs") and not TEST_HINT.search(f):
            text = show(repo, h, f)
            ns = (NS_RE.search(text) or [None, ""])[1] if NS_RE.search(text) else ""
            for kind, name in TYPE_RE.findall(text):
                types.setdefault(name, (ns, f))
                node(name, kind=kind, label=name, file=f, asm=asm_of(f, asmdefs), level=0, changed=stat[f], added=f in added)
        elif f.endswith(ASSET_EXTS) or DATA_HINT.search(f):
            node(f, kind="asset" if f.endswith(ASSET_EXTS) else "data", label=os.path.basename(f), file=f,
                 asm=asm_of(f, asmdefs), level=0, changed=stat[f], added=f in added)
    texts = {}

    def file_text(f):
        if f not in texts:
            texts[f] = show(repo, h, f)
        return texts[f]

    frontier = dict(types)
    for lvl in range(1, depth + 1):
        found = {}
        for f, no, text, name in grep_refs(repo, h, frontier):
            ns, home = frontier[name]
            if f == home or not namespace_ok(ns, file_text(f)):
                continue
            src_types = [t for _, t in TYPE_RE.findall(file_text(f))]
            src = next((t for t in src_types if t in nodes and nodes[t].get("file") == f), src_types[0] if src_types else f)
            if TEST_HINT.search(f):
                nodes[name]["tested"] = True
                continue
            n = node(src, kind="class" if src_types else "file", label=src, file=f, asm=asm_of(f, asmdefs), level=lvl)
            n.setdefault("uses", []).append(f"{f}:{no}  {text}")
            nodes[name]["refs"].append(f"{f}:{no}  {text}")
            edges.append({"from": src, "to": name, "kind": edge_kind(text)})
            if src not in types and src not in found and src_types:
                found[src] = (NS_RE.search(file_text(f)).group(1) if NS_RE.search(file_text(f)) else "", f)
        frontier = found
        if not frontier:
            break
    # 영향 쪽 타입도 시험이 있는지: 시험 폴더의 참조만 셈
    outer = {n["id"] for n in nodes.values() if n["level"] > 0 and n.get("kind") != "file"}
    for f, _, _, name in grep_refs(repo, h, outer):
        if TEST_HINT.search(f) and name in nodes:
            nodes[name]["tested"] = True
    # 직렬화 참조: 바뀐 스크립트의 .meta GUID 를 쓰는 프리팹·씬·에셋
    guids = {}
    for name, (_, f) in types.items():
        m = GUID_RE.search(show(repo, h, f + ".meta"))
        if m:
            guids.setdefault(m.group(1), name)
    if guids:
        args = ["grep", "-l", "-I"]
        for g in guids:
            args += ["-e", g]
        hits = git(repo, *args, h, "--", *[f"*{e}" for e in ASSET_EXTS])
        for ln in hits.splitlines():
            f = ln.split(":", 1)[-1]
            body = show(repo, h, f)
            for g, name in guids.items():
                if g in body:
                    node(f, kind="asset", label=os.path.basename(f), file=f, asm=asm_of(f, asmdefs), level=1)
                    nodes[f]["refs"].append(f"{f}  guid {g[:8]}… → {name}")
                    edges.append({"from": f, "to": name, "kind": "guid"})
    seen = set()
    uniq = []
    for e in edges:
        k = (e["from"], e["to"], e["kind"])
        if k not in seen and e["from"] != e["to"]:
            seen.add(k)
            uniq.append(e)
    for n in nodes.values():
        n["refs"] = list(dict.fromkeys(n["refs"]))[:40]
        n["uses"] = list(dict.fromkeys(n.get("uses", [])))[:40]
    return {"base": mb, "head": h, "files": stat, "added": sorted(added), "nodes": sorted(nodes.values(), key=lambda n: (n["level"], n.get("asm", ""), n["id"])),
            "edges": uniq}


def cached(repo, base, head, depth=1, cache_dir=""):
    """같은 기반·브랜치 커밋이면 캐시 결과. 캐시 폴더가 없으면 그냥 계산"""
    b, h = resolve(repo, base), resolve(repo, head)
    path = os.path.join(cache_dir, f"impact-{b[:12]}-{h[:12]}-d{depth}.json") if cache_dir and b and h else ""
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except ValueError:
            pass
    res = analyze(repo, base, head, depth)
    if path:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    return res


def hunks(repo, base, head, path, context=3):
    """그 파일의 diff 덩어리 → [{header, before[], after[]}]. 줄마다 (표시, 글): '-' 지움·'+' 더함·' ' 그대로"""
    raw = git(repo, "diff", f"-U{context}", f"{base}..{head}", "--", path)
    out, cur = [], None
    for ln in raw.splitlines():
        if ln.startswith("@@"):
            cur = {"header": ln.split("@@")[-1].strip(), "before": [], "after": []}
            out.append(cur)
        elif cur is None or ln.startswith(("---", "+++", "\\")):
            continue
        elif ln.startswith("-"):
            cur["before"].append(("-", ln[1:]))
        elif ln.startswith("+"):
            cur["after"].append(("+", ln[1:]))
        else:
            cur["before"].append((" ", ln[1:]))
            cur["after"].append((" ", ln[1:]))
    return out


def changed_files(repo, base, head):
    """기반과의 갈래점 이후 그 브랜치가 바꾼 파일(.meta 제외). ref 가 없으면 빈 집합"""
    b, h = resolve(repo, base), resolve(repo, head)
    if not (b and h):
        return set()
    mb = git(repo, "merge-base", b, h).strip() or b
    return {f for f in git(repo, "diff", "--name-only", f"{mb}..{h}").split() if not f.endswith(".meta")}


def overlaps(repo, base, mine, others):
    """다른 기능 브랜치와 같이 고치는 파일: {다른 브랜치: [파일]}"""
    out = {}
    for br in others:
        both = sorted(set(mine) & changed_files(repo, base, br))
        if both:
            out[br] = both
    return out


def last_subject(repo, base, head, path):
    return git(repo, "log", "-1", "--format=%s", f"{base}..{head}", "--", path).strip()


def risks(res, limit=4):
    """사용자가 볼 위험 후보: 시험 없는 바뀐 타입의 1단계 영향, 프리팹 직렬화 참조"""
    by = {n["id"]: n for n in res["nodes"]}
    out = []
    weight = defaultdict(int)
    for e in res["edges"]:
        weight[e["from"]] += 2 if e["kind"] in ("di", "event", "inherit") else 1
    untested = sorted((n for n in res["nodes"] if n["level"] == 1 and n.get("kind") not in ("asset", "data", "file") and not n["tested"]),
                      key=lambda n: -weight[n["id"]])
    if untested:
        names = ", ".join(n["label"] for n in untested[:3])
        out.append(f"바뀐 코드를 쓰는 {len(untested)}곳에 EditMode 시험이 없다(가장 많이 엮인 곳: {names}). 화면 확인으로만 잡힌다")
    guid = [e for e in res["edges"] if e["kind"] == "guid"]
    if guid:
        out.append(f"바뀐 스크립트를 프리팹·씬 {len({e['from'] for e in guid})}개가 직렬화로 참조한다. 필드 이름을 바꿨다면 값이 사라질 수 있다")
    return out[:limit]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0], epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--depth", type=int, choices=(1, 2), default=1)
    ap.add_argument("--cache", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        res = cached(os.path.expanduser(a.repo), a.base, a.head, a.depth, a.cache)
    except LookupError as e:
        print(f"오류: {e}. 조치: git fetch 뒤 다시, 또는 ref 이름 확인", file=sys.stderr)
        return 2
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 4
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    kinds = defaultdict(int)
    for e in res["edges"]:
        kinds[e["kind"]] += 1
    print(f"바뀐 파일 {len(res['files'])} · 노드 {len(res['nodes'])} · 연결 " + ", ".join(f"{EDGE_NAMES[k]} {v}" for k, v in kinds.items()))
    for n in res["nodes"]:
        print(f"[{'직접' if n['level'] == 0 else str(n['level']) + '단계'}] {n['label']} ({n.get('asm', '')}) 시험 {'있음' if n['tested'] else '없음'} — {n.get('file', '')}")
        for r in n["refs"][:5]:
            print(f"    {r}")
    for r in risks(res):
        print(f"⚠️ {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
