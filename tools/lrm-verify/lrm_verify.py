#!/usr/bin/env python3
"""LRM 로컬 검증: 정적 분석 → 순수 C# 시험 → 영향 범위. Unity 없이 돎.

경로·파일 목록을 박지 않음: asmdef·git ls-files·Library/Bee 를 실행 때 읽어 구조 변경(이동·이름 변경·asmdef 분리)을 따라감.
종료 코드: 0 통과 · 1 검사 실패 · 2 사용법·환경 오류(원인·조치 한 줄).
"""
from __future__ import annotations

import argparse
import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = HERE / "rules.tsv"
TEMPLATES = HERE / "templates"

# 소유 설정 한 곳. 바꿀 일이 생기면 여기만.
CFG = {
    "suite_branch": "test/local-suite",
    "suite_dir": "Tests.Local",
    "local_root": ".lrm-local",  # 작업 공간 안, .git/info/exclude 로 무시
    "pure_roots": ["Assets/Game", "Assets/Scripts"],  # 순수 후보를 찾을 곳(asmdef noEngineReferences 는 전체에서)
    "engine_using": re.compile(r"^\s*using\s+(static\s+)?(UnityEngine|UnityEditor|TMPro)\b", re.M),
    "sheet_globs": ["Assets/**/Data/**/*.json", "Assets/**/GameData/**/*.json"],
    "addr_glob": "Assets/AddressableAssetsData/**/*.asset",
    "asset_exts": (".prefab", ".unity", ".asset"),
    "nuget": {"NUnit": "4.3.2", "NUnit3TestAdapter": "4.6.0", "Microsoft.NET.Test.Sdk": "17.12.0", "FsCheck.NUnit": "3.3.2"},
    "lang": "9.0",  # Unity 6 C# 수준
    "analyzer_pkg": "microsoft.unity.analyzers",
    "edge_kinds": ["0", "최대", "음수", "빈 값", "동점", "취소", "연타", "재진입", "일시정지"],
}

DECL = re.compile(r"\b(?:class|interface|struct|record|enum)\s+([A-Z]\w*)")
CACHE = Path(os.environ.get("LRM_VERIFY_CACHE", Path.home() / ".cache/lrm-verify"))


class EnvError(Exception):
    """환경 문제. 메시지 = 원인 — 조치."""


def sh(args, cwd=None, check=True, inp=None, env=None):
    p = subprocess.run(args, cwd=cwd, input=inp, capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise EnvError(f"{' '.join(map(str, args[:3]))} 실패: {(p.stderr or p.stdout).strip()[:200]}")
    return p


def git(repo, *a, check=True):
    return sh(["git", "-C", str(repo), *a], check=check).stdout


def toplevel(path="."):
    p = sh(["git", "-C", str(path), "rev-parse", "--show-toplevel"], check=False)
    if p.returncode:
        raise EnvError("git 저장소 밖 — 게임 작업 공간에서 실행할 것")
    return Path(p.stdout.strip())


def merge_base(repo, base):
    p = sh(["git", "-C", str(repo), "merge-base", base, "HEAD"], check=False)
    if p.returncode:
        raise EnvError(f"기준 {base} 없음 — git fetch origin dev 뒤 다시")
    return p.stdout.strip()


def trunk(repo):
    """프로젝트 기본 브랜치(origin/dev 우선, 없으면 origin/HEAD)."""
    for ref in ("origin/dev", "origin/HEAD"):
        if sh(["git", "-C", str(repo), "rev-parse", "-q", "--verify", ref], check=False).returncode == 0:
            return ref
    return None


def changed(repo, base):
    """기준 이후 '이 브랜치가' 바꾼 파일 → {경로: 바뀐 줄 집합(새 파일 기준)}. 커밋 안 된 변경 포함.
    dev 병합으로 들어온 줄은 빼려고 기본 브랜치와의 merge-base 대비 diff 와 교집합을 냄(사장님 12-07: 이번에 바뀐 줄만 차단)."""
    files = diff_lines(repo, merge_base(repo, base))
    t = trunk(repo)
    if t and t != base:
        own = diff_lines(repo, merge_base(repo, t))
        files = {f: lines & own[f] for f, lines in files.items() if f in own}
    return files


def diff_lines(repo, mb):
    out = git(repo, "diff", "-U0", "--no-color", "--find-renames", mb, "--")
    files, cur = {}, None
    for line in out.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/.* b/(.*)$", line)
            if m:
                files.setdefault(m.group(1), set())  # 순수 이동(줄 변경 없음)도 바뀐 파일로
        elif line.startswith("+++ "):
            cur = None if line == "+++ /dev/null" else line[6:]
            if cur:
                files.setdefault(cur, set())
        elif line.startswith("@@") and cur:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            s, n = int(m.group(1)), int(m.group(2) or 1)
            files[cur].update(range(s, s + n))
    for f in git(repo, "ls-files", "-o", "--exclude-standard", "--", "Assets").splitlines():
        if f.endswith(".cs"):
            files[f] = set(range(1, 100000))
    return files


def diff_text(repo, base):
    # 영향 표도 브랜치 자체 변경 기준(dev 병합으로 들어온 남의 변경 제외)
    return git(repo, "diff", "-U0", "--no-color", "--find-renames", merge_base(repo, trunk(repo) or base), "--")


def tracked(repo, pattern="Assets"):
    out = git(repo, "ls-files", "-co", "--exclude-standard", "--", pattern)
    return [f for f in out.splitlines() if f and (repo / f).exists()]


def read(p):
    try:
        return Path(p).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def local_dir(repo):
    d = repo / CFG["local_root"]
    d.mkdir(exist_ok=True)
    ex = Path(git(repo, "rev-parse", "--git-path", "info/exclude").strip())
    ex = ex if ex.is_absolute() else repo / ex
    line = f"/{CFG['local_root']}/"
    if line not in read(ex).splitlines():
        ex.parent.mkdir(parents=True, exist_ok=True)
        with ex.open("a") as fh:
            fh.write(f"\n{line}\n")
    return d


def asmdefs(repo):
    """{폴더: {name, refs, pure, guid}}. GUID 참조는 이름으로 풂."""
    found = {}
    for f in tracked(repo, "Assets"):
        if not f.endswith(".asmdef"):
            continue
        try:
            j = json.loads(read(repo / f))
        except json.JSONDecodeError:
            continue
        guid = re.search(r"guid:\s*(\w+)", read(repo / (f + ".meta")))
        found[str(Path(f).parent)] = {"name": j.get("name", ""), "refs": j.get("references", []),
                                      "pure": bool(j.get("noEngineReferences")), "guid": guid.group(1) if guid else ""}
    by_guid = {v["guid"]: v["name"] for v in found.values() if v["guid"]}
    for v in found.values():
        v["refs"] = [by_guid.get(r[5:], r) if r.startswith("GUID:") else r for r in v["refs"]]
    return found


def owner(path, defs):
    """파일을 컴파일하는 어셈블리 이름. asmdef 없으면 Unity 기본 규칙."""
    best = ""
    for d in defs:
        if (path + "/").startswith(d + "/") and len(d) > len(best):
            best = d
    if best:
        return defs[best]["name"]
    return "Assembly-CSharp-Editor" if "/Editor/" in "/" + path else "Assembly-CSharp"


def sources_of(asm, files, defs):
    return [f for f in files if f.endswith(".cs") and owner(f, defs) == asm]


def reverse_deps(names, defs):
    """names 를 직·간접 참조하는 어셈블리까지 포함."""
    out, grew = set(names), True
    while grew:
        grew = False
        for v in defs.values():
            if v["name"] not in out and any(r in out for r in v["refs"]):
                out.add(v["name"])
                grew = True
    if out & {"Assembly-CSharp"}:
        out.add("Assembly-CSharp-Editor")
    return out


def sdk_csc():
    p = sh(["dotnet", "--list-sdks"], check=False)
    rows = [l for l in p.stdout.splitlines() if "[" in l]
    if not rows:
        raise EnvError("dotnet SDK 없음 — brew install dotnet 뒤 다시")
    ver, root = rows[-1].split(" [")
    root = Path(root.rstrip("]"))
    csc = root / ver / "Roslyn/bincore/csc.dll"
    packs = sorted((root.parent / "packs/Microsoft.NETCore.App.Ref").glob("*/ref/net*"))
    if not csc.exists() or not packs:
        raise EnvError(f"Roslyn 또는 참조 팩 없음({root}) — dotnet SDK 재설치")
    return csc, packs[-1]


def nuget_dir(pkg):
    base = Path.home() / ".nuget/packages" / pkg
    vers = sorted(base.glob("*"), key=lambda p: [int(x) if x.isdigit() else 0 for x in p.name.split(".")])
    return vers[-1] if vers else None


def ensure_nuget(work):
    """분석기·시험 패키지를 캐시에 받음(이미 있으면 네트워크 없이 끝)."""
    if nuget_dir(CFG["analyzer_pkg"]) and all(nuget_dir(k.lower()) for k in CFG["nuget"]):
        return
    proj = work / "restore.csproj"
    refs = "".join(f'<PackageReference Include="{k}" Version="{v}"/>' for k, v in CFG["nuget"].items())
    proj.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>'
                    f'<ItemGroup>{refs}<PackageReference Include="Microsoft.Unity.Analyzers" Version="1.*"/></ItemGroup></Project>')
    p = sh(["dotnet", "restore", str(proj)], check=False)
    if p.returncode:
        raise EnvError("NuGet 패키지 받기 실패 — 네트워크 연결 뒤 한 번 실행하면 이후 오프라인 가능")


def find_ref(repo):
    """Library/Bee 가 있는 작업 공간(최신). LRM_REF_WORKSPACE 우선."""
    cands = [os.environ.get("LRM_REF_WORKSPACE", "")]
    for l in git(repo, "worktree", "list", "--porcelain").splitlines():
        if l.startswith("worktree "):
            cands.append(l[9:])
    best = None
    for c in filter(None, cands):
        for dag in Path(c).glob("Library/Bee/artifacts/*.dag"):
            if (dag / "LoveRevolutionMaker.Game.rsp").exists():
                t = dag.stat().st_mtime
                if c == cands[0]:
                    return Path(c), dag
                if not best or t > best[2]:
                    best = (Path(c), dag, t)
    if not best:
        raise EnvError("Library/Bee 있는 작업 공간 없음 — Unity 로 한 번 연 작업 공간을 LRM_REF_WORKSPACE 로 지정")
    return best[0], best[1]


# ---------- 1) 정적 분석 ----------

DIAG = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),\d+\): (?P<sev>warning|error) (?P<id>\w+): (?P<msg>.*?)(?: \[.*\])?$")


def load_rules():
    rules = []
    for line in read(RULES).splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        rid, scope, pat, msg = cols[:4]
        rules.append({"id": rid, "scope": scope, "re": re.compile(pat), "msg": msg, "warn": len(cols) > 4 and cols[4].strip() == "warn"})
    return rules


def allowed(text, rid):
    return re.search(rf"lrm-verify:\s*allow\s+{re.escape(rid)}\b", text) is not None


def text_checks(repo, files):
    """스크립트로 판정하는 규칙: 금지 API·비동기·주석 내레이션·중괄호 없는 if·이벤트 해제 누락."""
    found, rules = [], load_rules()
    for f, lines in files.items():
        if not f.endswith(".cs") or not (repo / f).exists():
            continue
        src = read(repo / f).splitlines()
        for i, text in enumerate(src, 1):
            if i not in lines:
                continue
            for r in rules:
                if r["scope"] == "line" and r["re"].search(text) and not allowed(text, r["id"]):
                    found.append({"file": f, "line": i, "id": r["id"], "msg": r["msg"], "warn": r["warn"]})
        body = "\n".join(src)
        # 이벤트: 추가한 줄의 += 구독마다 같은 파일 어딘가에 같은 대상 -= 가 있어야 함
        for i, text in enumerate(src, 1):
            m = re.search(r"([\w.]+)\s*\+=\s*([\w.]+)\s*;", text)
            if i in lines and m and not re.search(r"=\s*[\w.]+\s*\+\s*", text) and not allowed(text, "event-unsub"):
                if not re.search(rf"{re.escape(m.group(1))}\s*-=\s*{re.escape(m.group(2))}\b", body) and m.group(2)[:1].isupper():
                    found.append({"file": f, "line": i, "id": "event-unsub", "msg": f"{m.group(1)} += {m.group(2)} 의 해제(-=) 없음 — OnDisable·Dispose 에서 해제"})
    return found


def rsp_for(asm, dag, ref_root, sources, repo, out):
    src = dag / f"{asm}.rsp"
    if not src.exists():
        return None
    lines = []
    for raw in read(src).splitlines():
        l = raw.strip()
        if not l or re.match(r'^"Assets/.*\.cs"$', l) or re.match(r"^[-/](out|refout|warnaserror)", l):
            continue
        l = re.sub(r'"([^"]*)"', lambda m: m.group(0) if os.path.isabs(m.group(1)) else f'"{ref_root / m.group(1)}"', l)
        lines.append(l)
    an = nuget_dir(CFG["analyzer_pkg"])
    if an:
        for dll in (an / "analyzers/dotnet/cs").glob("*.dll"):
            lines.append(f'-analyzer:"{dll}"')
    lines += ["-warn:4", f'-out:"{out}"'] + [f'"{repo / s}"' for s in sources]
    return lines


def roslyn(repo, files, work, findings):
    """바뀐 파일의 어셈블리를 참조 작업 공간 rsp + Unity 분석기로 컴파일해 바뀐 줄의 경고를 모음."""
    ensure_nuget(work)
    note = ""
    ref_root, dag = find_ref(repo)
    csc, _ = sdk_csc()
    defs = asmdefs(repo)
    all_cs = tracked(repo, "Assets")
    seen = set()
    for asm in sorted({owner(f, defs) for f in files}):
        rsp = rsp_for(asm, dag, ref_root, sources_of(asm, all_cs, defs), repo, work / f"{asm}.dll")
        if rsp is None:
            note += f"{asm}: 참조 rsp 없음(미검사) "
            continue
        (work / f"{asm}.rsp").write_text("\n".join(rsp))
        p = sh(["dotnet", "exec", str(csc), "/noconfig", "/preferreduilang:en-US", f"@{work / f'{asm}.rsp'}"], cwd=repo, check=False)
        for line in p.stdout.splitlines():
            m = DIAG.match(line.strip())
            # 컴파일 오류는 compile-check(local-gate)가 맡음. 여기는 경고·분석기 진단만
            if not m or m["sev"] == "error":
                continue
            rel = os.path.relpath(m["file"], repo) if os.path.isabs(m["file"]) else m["file"]
            key = (rel, m["line"], m["id"])
            # 바뀐 줄의 진단만. 기존 빚은 이번 변경의 실패로 잡지 않음
            # 바뀐 줄은 차단, 같은 파일의 나머지 줄은 경고(사장님 12-07 결정)
            if rel in files and key not in seen:
                seen.add(key)
                findings.append({"file": rel, "line": int(m["line"]), "id": m["id"], "msg": m["msg"][:200],
                                 "warn": int(m["line"]) not in files[rel]})
    return note


def run_static(repo, base, report):
    t0 = time.time()
    files = {f: l for f, l in changed(repo, base).items() if f.endswith(".cs") and (repo / f).exists()}
    findings = text_checks(repo, files)
    note = ""
    if files:
        work = Path(tempfile.mkdtemp(prefix="lrm-static-"))
        try:
            note += roslyn(repo, files, work, findings)
        except EnvError as e:
            # 분석기 부분만 못 돎. 텍스트 규칙 결과는 그대로 판정
            note += f"Roslyn 미실행: {e}"
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if note:
        print(f"static 참고: {note.strip()}", file=sys.stderr)
    block = [f for f in findings if not f.get("warn")]
    warns = [f for f in findings if f.get("warn")]
    report["steps"].append({"name": "static", "status": "fail" if block else "pass", "seconds": round(time.time() - t0, 1),
                            "files": len(files), "findings": block, "warnings": warns, "note": note.strip()})
    for f in block:
        print(f"static {f['file']}:{f['line']} {f['id']} {f['msg']}", file=sys.stderr)
    for f in warns:
        print(f"static 경고 {f['file']}:{f['line']} {f['id']} {f['msg']}", file=sys.stderr)
    return 1 if block else 0


# ---------- 2) 순수 C# 찾기 ----------

def pure_candidates(repo, defs, files):
    pure_dirs = [d for d, v in defs.items() if v["pure"]]
    out = []
    for f in files:
        if not f.endswith(".cs") or "/Editor/" in "/" + f or "/Tests/" in "/" + f:
            continue
        in_pure_asm = any((f + "/").startswith(d + "/") for d in pure_dirs)
        in_roots = any(f.startswith(r + "/") for r in CFG["pure_roots"])
        if in_pure_asm or (in_roots and not CFG["engine_using"].search(read(repo / f))):
            out.append(f)
    return out


def prune_pure(repo, cands, work):
    """후보를 .NET 참조만으로 컴파일해 오류 난 파일을 빼기를 반복. 남은 집합 = Unity 없이 도는 코드."""
    csc, refdir = sdk_csc()
    refs = [f'-r:"{d}"' for d in sorted(refdir.glob("*.dll"))]
    keep, rounds = list(cands), 0
    while keep and rounds < 30:
        rounds += 1
        rsp = work / "prune.rsp"
        rsp.write_text("\n".join(["-nologo", "-noconfig", "-nostdlib", "-target:library", f"-langversion:{CFG['lang']}",
                                  "-nowarn:CS0105,CS1591,CS0618,CS0649,CS0169,CS0414,CS8632", f'-out:"{work / "p.dll"}"', *refs,
                                  *[f'"{repo / f}"' for f in keep]]))
        p = sh(["dotnet", "exec", str(csc), "/noconfig", "/preferreduilang:en-US", f"@{rsp}"], cwd=repo, check=False)
        bad = set()
        for line in p.stdout.splitlines():
            m = DIAG.match(line.strip())
            if m and m["sev"] == "error":
                bad.add(os.path.relpath(m["file"], repo) if os.path.isabs(m["file"]) else m["file"])
        if p.returncode == 0:
            break
        if not bad:
            raise EnvError(f"순수 코드 추리기 실패: {p.stdout.strip()[:200]}")
        keep = [f for f in keep if f not in bad]
    return keep, rounds


def pure_set(repo, refresh=False):
    defs = asmdefs(repo)
    cands = pure_candidates(repo, defs, tracked(repo, "Assets"))
    h = hashlib.sha1()
    for f in sorted(cands):
        h.update(f.encode() + b"\0" + read(repo / f).encode())
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"pure-{h.hexdigest()[:16]}.json"
    if cache.exists() and not refresh:
        return json.loads(read(cache)), True
    work = Path(tempfile.mkdtemp(prefix="lrm-pure-"))
    try:
        keep, rounds = prune_pure(repo, cands, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    data = {"files": keep, "candidates": len(cands), "rounds": rounds,
            "asm": sorted({owner(f, defs) for f in keep})}
    cache.write_text(json.dumps(data, ensure_ascii=False))
    return data, False


def declared(text):
    return set(DECL.findall(re.sub(r"//.*|\"(?:\\.|[^\"])*\"", "", text)))


# ---------- 3) 로컬 시험 모음(test/local-suite) ----------

def suite_path(repo):
    return local_dir(repo) / "suite"


def suite_ref(repo):
    p = sh(["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/heads/{CFG['suite_branch']}"], check=False)
    return p.stdout.strip() or None


def suite_pull(repo, force=False):
    dst = suite_path(repo)
    tip = suite_ref(repo)
    if dst.exists() and any(dst.iterdir()) and not force:
        return dst, "있음(덮어쓰려면 --force)"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    if not tip:
        seed = dst / CFG["suite_dir"]
        shutil.copytree(TEMPLATES / "suite", seed)
        return dst, "브랜치 없음 → 템플릿으로 시작(suite save 때 브랜치 생성)"
    arc = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", tip], capture_output=True)
    if arc.returncode:
        raise EnvError(f"{CFG['suite_branch']} 꺼내기 실패 — git branch -v 로 브랜치 상태 확인")
    subprocess.run(["tar", "-x", "-C", str(dst)], input=arc.stdout, check=True)
    return dst, f"{tip[:8]} 꺼냄"


def suite_save(repo, msg):
    """체크아웃 없이 임시 색인으로 커밋(여러 작업 공간이 같은 브랜치를 써도 안전). push 하지 않음."""
    src = suite_path(repo) / CFG["suite_dir"]
    if not src.is_dir():
        raise EnvError("꺼낸 시험 폴더 없음 — suite pull 먼저")
    env = dict(os.environ, GIT_INDEX_FILE=str(local_dir(repo) / "suite.index"))
    Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)
    for f in sorted(src.rglob("*")):
        if f.is_file() and "/bin/" not in str(f) and "/obj/" not in str(f):
            blob = sh(["git", "-C", str(repo), "hash-object", "-w", str(f)]).stdout.strip()
            rel = f.relative_to(suite_path(repo)).as_posix()
            sh(["git", "-C", str(repo), "update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}"], env=env)
    tree = sh(["git", "-C", str(repo), "write-tree"], env=env).stdout.strip()
    Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)
    tip = suite_ref(repo)
    if tip and git(repo, "rev-parse", f"{tip}^{{tree}}").strip() == tree:
        return tip, "바뀐 것 없음"
    args = ["commit-tree", tree, "-m", msg] + (["-p", tip] if tip else [])
    new = git(repo, *args).strip()
    sh(["git", "-C", str(repo), "update-ref", f"refs/heads/{CFG['suite_branch']}", new] + ([tip] if tip else []))
    return new, "커밋"


# ---------- 2) 순수 시험 실행 ----------

def suite_lint(tests):
    """시험이 내부 상태에 묶이지 않게: 리플렉션 비공개 접근·InternalsVisibleTo 금지."""
    bad = []
    for f in tests:
        for i, l in enumerate(read(f).splitlines(), 1):
            if re.search(r"BindingFlags\.NonPublic|InternalsVisibleTo|GetField\(\s*\"_|\.GetMethod\(\s*\"[a-z_]", l):
                bad.append(f"{f.name}:{i} 비공개 상태 접근 — 공개 계약(입력·결과·포트)으로 바꿀 것")
    return bad


def select_tests(repo, base, tests, pure_files):
    """바뀐 순수 파일의 타입·그 타입이 구현한 인터페이스를 언급하는 시험 파일만."""
    ch = [f for f in changed(repo, base) if f in set(pure_files)]
    names = set()
    for f in ch:
        t = read(repo / f)
        names |= declared(t)
        for m in re.finditer(r"(?:class|struct|record)\s+\w+[^:{]*:\s*([^{\n]+)", t):
            names |= {x.strip().split("<")[0] for x in m.group(1).split(",") if x.strip().startswith("I")}
    picked = [t for t in tests if any(re.search(rf"\b{re.escape(n)}\b", read(t)) for n in names)]
    return picked, sorted(names)


def explain_missing(repo, out, pure_files, base="origin/dev"):
    """컴파일 실패 시 없는 이름 → 옮겨진 위치·순수 아님·이름 변경 후보 안내."""
    missing = sorted(set(re.findall(r"error CS0(?:246|234|103): .*?'(\w+)'", out)))
    if not missing:
        return []
    decls = {}
    for f in tracked(repo, "Assets"):
        if f.endswith(".cs"):
            for n in declared(read(repo / f)):
                decls.setdefault(n, []).append(f)
    pure = set(pure_files)
    # 이번 변경에서 새로 생긴 이름 = 이름 변경의 가장 유력한 후보
    fresh = set()
    try:
        mb = merge_base(repo, base)
        for f in changed(repo, base):
            if f.endswith(".cs"):
                old = sh(["git", "-C", str(repo), "show", f"{mb}:{f}"], check=False).stdout
                fresh |= declared(read(repo / f)) - declared(old)
    except EnvError:
        pass
    tips = []
    for n in missing[:10]:
        if n in decls:
            where = decls[n][0]
            why = "순수 집합 안" if where in pure else "Unity 의존이라 순수 집합 밖 — 포트(인터페이스)로 시험하거나 의존을 끊을 것"
            tips.append(f"{n}: {where} 로 옮겨짐({why})")
        else:
            near = sorted(fresh) + [x for x in difflib.get_close_matches(n, decls.keys(), n=3, cutoff=0.6) if x not in fresh]
            tips.append(f"{n}: 선언 없음 — 이름이 바뀌었으면 후보 {', '.join(near) or '없음'}")
    return tips


def trx_failures(trx):
    """trx(XML)에서 실패 시험 이름과 첫 메시지 줄. 콘솔 출력 언어·형식에 기대지 않음."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(trx).getroot()
    except (ET.ParseError, OSError):
        return []
    out = []
    for r in root.iter():
        if r.tag.endswith("UnitTestResult") and r.get("outcome") == "Failed":
            msg = next((m.text or "" for m in r.iter() if m.tag.endswith("Message")), "")
            out.append(f"{r.get('testName')}: {msg.strip().splitlines()[0][:160] if msg.strip() else ''}")
    return out[:20]


def write_proj(build, repo, pure_files, tests):
    pkgs = dict(CFG["nuget"])
    if not any("FsCheck" in read(t) for t in tests):
        pkgs.pop("FsCheck.NUnit")
    items = "".join(f'<Compile Include="{repo / f}" Link="Pure/{f}"/>' for f in pure_files)
    items += "".join(f'<Compile Include="{t}" Link="Tests/{t.name}"/>' for t in tests)
    refs = "".join(f'<PackageReference Include="{k}" Version="{v}"/>' for k, v in pkgs.items())
    (build / "LocalTests.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk">
<PropertyGroup><TargetFramework>net10.0</TargetFramework><LangVersion>{CFG['lang']}</LangVersion><Nullable>disable</Nullable>
<ImplicitUsings>disable</ImplicitUsings><EnableDefaultCompileItems>false</EnableDefaultCompileItems><IsPackable>false</IsPackable>
<NoWarn>CS0105;CS0618;CS0649;CS0169;CS0414;CS8632;NU1603;NU1701</NoWarn><GenerateDocumentationFile>false</GenerateDocumentationFile></PropertyGroup>
<ItemGroup>{items}</ItemGroup><ItemGroup>{refs}</ItemGroup></Project>""")


def run_pure(repo, base, report, run_all=False):
    t0 = time.time()
    data, cached = pure_set(repo)
    suite = suite_path(repo) / CFG["suite_dir"]
    if not suite.is_dir():
        suite_pull(repo)
    tests = sorted(p for p in suite.rglob("*.cs") if "/bin/" not in str(p) and "/obj/" not in str(p))
    shared = [t for t in tests if t.parent.name == "_Shared"]
    cases = [t for t in tests if t not in shared]
    picked, names = (cases, []) if run_all else select_tests(repo, base, cases, data["files"])
    step = {"name": "pure", "seconds": 0, "pure_files": len(data["files"]), "pure_asm": data["asm"],
            "cache": cached, "tests_total": len(cases), "tests_picked": [p.name for p in picked], "names": names}
    lint = suite_lint(cases)
    if lint:
        step.update(status="fail", findings=lint)
    elif not cases:
        step.update(status="pass", note="로컬 시험 없음 — lrm-verify suite pull 뒤 기능 폴더에 시험 작성")
    else:
        # 컴파일은 모든 시험으로(이름 변경·이동으로 깨진 시험을 놓치지 않게), 실행은 고른 것만
        build = local_dir(repo) / "build"
        build.mkdir(exist_ok=True)
        ensure_nuget(build)
        write_proj(build, repo, data["files"], shared + cases)
        trx = build / "result.trx"
        trx.unlink(missing_ok=True)
        classes = sorted({c for t in picked for c in re.findall(r"\bclass\s+(\w+)", read(t))})
        args = ["dotnet", "test", str(build / "LocalTests.csproj"), "--nologo", "-v", "q", "--logger", f"trx;LogFileName={trx}"]
        if not picked:
            args = ["dotnet", "build", str(build / "LocalTests.csproj"), "--nologo", "-v", "q"]
        elif not run_all:
            args += ["--filter", "|".join(f"FullyQualifiedName~.{c}" for c in classes)]
        p = sh(args, check=False, env=dict(os.environ, DOTNET_CLI_UI_LANGUAGE="en"))
        out = p.stdout + p.stderr
        if p.returncode and re.search(r"error (NU|MSB)\d+", out) and "error CS" not in out:
            step.update(status="fail", findings=sorted({l.strip()[-200:] for l in out.splitlines() if re.search(r"error (NU|MSB)", l)})[:5],
                        hints=["시험 프로젝트 준비 실패 — 패키지 캐시·네트워크 확인(첫 실행만 네트워크 필요)"])
        elif p.returncode and "error CS" in out:
            step.update(status="fail", findings=sorted({l.strip() for l in out.splitlines() if "error CS" in l})[:10],
                        hints=explain_missing(repo, out, data["files"], base))
        elif not picked:
            step.update(status="pass", note="시험 컴파일 통과, 바뀐 순수 코드와 관련된 시험 없음(실행 생략)")
        else:
            m = re.search(r"(Passed|Failed)!.*", out)
            step.update(status="fail" if p.returncode else "pass", trx=str(trx), summary=m.group(0).strip()[:160] if m else "",
                        findings=trx_failures(trx))
    step["seconds"] = round(time.time() - t0, 1)
    report["steps"].append(step)
    for f in step.get("findings", []) + step.get("hints", []):
        print(f"pure {f}", file=sys.stderr)
    return 1 if step["status"] == "fail" else 0


# ---------- 5) 경계값 표 ----------

def run_edges(repo, report):
    """Tests.Local/<기능>/edges.md 의 각 줄이 실제 시험 메서드에 연결됐는지, 필수 종류가 빠지지 않았는지."""
    t0, bad, tables = time.time(), [], 0
    suite = suite_path(repo) / CFG["suite_dir"]
    methods = set()
    for t in suite.rglob("*.cs"):
        methods |= set(re.findall(r"void\s+(\w+)\s*\(", read(t)))
    for md in sorted(suite.rglob("edges.md")):
        if md.parent.name == "_Shared":
            continue
        tables += 1
        kinds = set()
        for row in read(md).splitlines():
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            if len(cells) < 4 or cells[0] in ("종류", "") or set(cells[0]) <= set("-: "):
                continue
            kind, test = cells[0], cells[3]
            kinds.add(kind)
            if test.startswith("해당 없음"):
                if len(test) < 8:
                    bad.append(f"{md.parent.name}/{kind}: 해당 없음의 이유 필요")
            elif test not in methods:
                bad.append(f"{md.parent.name}/{kind}: 시험 '{test}' 없음")
        for k in CFG["edge_kinds"]:
            if k not in kinds:
                bad.append(f"{md.parent.name}: 경계 '{k}' 줄 없음(해당 없으면 '해당 없음 — 이유')")
    report["steps"].append({"name": "edges", "status": "fail" if bad else "pass", "tables": tables,
                            "findings": bad, "seconds": round(time.time() - t0, 1)})
    for b in bad:
        print(f"edges {b}", file=sys.stderr)
    return 1 if bad else 0


# ---------- 6) 영향 범위 ----------

def grep_count(repo, pattern, paths, fixed=False, words=False):
    args = ["grep", "-l"] + (["-F"] if fixed else ["-E"]) + (["-w"] if words else []) + ["-e", pattern, "--"] + paths
    p = sh(["git", "-C", str(repo), *args], check=False)
    return [l for l in p.stdout.splitlines() if l]


def run_impact(repo, base, report):
    t0 = time.time()
    defs = asmdefs(repo)
    ch = changed(repo, base)
    dtext = diff_text(repo, base)
    rows = []
    cs = [f for f in ch if f.endswith(".cs")]
    # 지운 줄·바뀐 줄의 심볼: 선언 이름·공개 메서드 이름
    removed = "\n".join(l[1:] for l in dtext.splitlines() if l.startswith("-") and not l.startswith("---"))
    added = "\n".join(l[1:] for l in dtext.splitlines() if l.startswith("+") and not l.startswith("+++"))
    syms = declared(removed) | set(re.findall(r"\bpublic\s+(?:static\s+|virtual\s+|override\s+|async\s+)*[\w<>\[\],. ]+?\s+([A-Z]\w*)\s*\(", removed))
    gone = sorted(s for s in syms if not re.search(rf"\b{re.escape(s)}\b", added))
    for s in gone[:20]:
        hits = [h for h in grep_count(repo, s, ["*.cs"], words=True) if h not in ch]
        rows.append(("호출처", s, f"{len(hits)}곳", ", ".join(hits[:3]), "높음" if hits else "낮음"))
    for kind, block in (("추가", added), ("삭제", removed)):
        for l in block.splitlines():
            if re.search(r"[\w.]+\s*(\+=|-=)\s*[A-Z][\w.]*\s*;|\.Subscribe\(", l):
                rows.append(("이벤트 구독", l.strip()[:60], kind, "", "확인"))
    for m in re.finditer(r"\[SerializeField\][^\n;]*?\s(\w+)\s*(?:=[^;]*)?;|^\s*public\s+(?!static|const|readonly)[\w<>\[\]]+\s+(\w+)\s*;", removed, re.M):
        name = m.group(1) or m.group(2)
        if re.search(rf"\b{name}\b", added) or re.search(rf"FormerlySerializedAs\(\"{name}\"\)", added):
            continue
        hits = grep_count(repo, rf"^\s+{name}:", [f"*{e}" for e in CFG["asset_exts"]])
        rows.append(("직렬화 필드", name, f"에셋 {len(hits)}개", ", ".join(hits[:3]), "높음" if hits else "중간"))
    for f in cs:
        meta = repo / (f + ".meta")
        g = re.search(r"guid:\s*(\w+)", read(meta))
        if g:
            hits = grep_count(repo, g.group(1), [f"*{e}" for e in CFG["asset_exts"]], fixed=True)
            if hits:
                rows.append(("프리팹·씬 GUID", f, f"{len(hits)}개", ", ".join(hits[:3]), "확인"))
    for f in re.findall(r"^diff --git a/(\S+\.cs) b/\S+\n(?:deleted|similarity)", dtext, re.M):
        rows.append(("프리팹·씬 GUID", f, "삭제·이동", ".meta GUID 유지 여부 확인", "높음"))
    strs = sorted(set(re.findall(r'"([A-Za-z_][\w/.\-]{2,60})"', added + "\n" + removed)))
    for s in strs[:80]:
        a = grep_count(repo, f"m_Address: {s}", [CFG["addr_glob"]], fixed=True)
        if a:
            rows.append(("Addressables 주소", s, f"{len(a)}곳", ", ".join(a[:2]), "확인"))
        k = grep_count(repo, f'"{s}"', CFG["sheet_globs"], fixed=True)
        if k:
            rows.append(("시트·번역 키", s, f"{len(k)}곳", ", ".join(k[:2]), "확인"))
    owners = {owner(f, defs) for f in cs}
    affected = reverse_deps(owners, defs)
    tests_asm = sorted(a for a in affected if "Test" in a)
    step = {"name": "impact", "status": "pass", "rows": [list(r) for r in rows], "assemblies": sorted(affected),
            "test_assemblies": tests_asm, "seconds": round(time.time() - t0, 1)}
    report["steps"].append(step)
    return 0


def impact_md(step):
    out = ["| 연결 | 대상 | 규모 | 위치(앞 3개) | 위험 |", "|---|---|---|---|---|"]
    for r in step["rows"] or [("—", "diff 밖 연결 없음", "", "", "")]:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
    out.append("")
    out.append(f"영향 어셈블리: {', '.join(step['assemblies']) or '없음'}")
    out.append(f"돌릴 Unity 시험 어셈블리: {', '.join(step['test_assemblies']) or '없음'}")
    return "\n".join(out)


# ---------- 7) 결과물 확인 안내 ----------

def observe_plan(repo, base):
    ch = changed(repo, base)
    screens = sorted(f for f in ch if f.endswith((".prefab", ".unity")))
    views = sorted(f for f in ch if re.search(r"(View|Presenter|Popup|Screen|Panel)\w*\.cs$", f))
    lines = ["바뀐 기능만 실행·녹화(앱 확인 단계):",
             f"- 바뀐 화면 에셋 {len(screens)}개: " + (", ".join(screens[:5]) or "없음"),
             f"- 바뀐 View·Presenter {len(views)}개: " + (", ".join(Path(v).stem for v in views[:5]) or "없음")]
    if screens or views:
        lines += ["- 디버그 진입·가짜 상태 프리셋으로 그 화면에 바로 들어가 1080×1920 녹화: verify.sh --editor --record",
                  "- 영상은 비공개 Artifact 로 올리고 링크만 PR·보고에 붙임(원본 파일 공유 금지)"]
    else:
        lines.append("- 화면 변경 없음: 녹화 생략 가능(시험 결과로 갈음)")
    return "\n".join(lines)


def record(report, rc):
    """ready 관문(pr_guard)이 찾는 로컬 검증 기록. 내용 판정 없이 커밋별 1개"""
    d = Path(os.environ.get("LRM_HUB_DIR") or Path.home() / ".config/lrm-hubs") / "local-verify"
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{report['head'][:12]}.json").write_text(json.dumps({**report, "rc": rc, "at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False))
    except OSError as e:
        print(f"lrm-verify: 검증 기록 쓰기 실패 {d}: {e}", file=sys.stderr)


def finish(report, path, rc):
    report["total_seconds"] = round(sum(s.get("seconds", 0) for s in report["steps"]), 1)
    if path:
        Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    for s in report["steps"]:
        print(f"{s['name']}: {s['status']} ({s['seconds']}초)")
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lrm-verify", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="예: lrm-verify gate --base origin/dev --report /tmp/r.json\n    lrm-verify suite pull && lrm-verify pure --all")
    ap.add_argument("--repo", default=".")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, hlp in [("static", "1 바뀐 줄 정적 분석"), ("pure", "2 순수 C# 시험"), ("impact", "6 영향 범위 표"),
                      ("edges", "5 경계값 표 점검"), ("gate", "1→2→5→6 차례로"), ("observe", "7 녹화 대상 안내"),
                      ("pure-set", "순수 파일 목록")]:
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--base", default="origin/dev")
        p.add_argument("--report")
        p.add_argument("--all", action="store_true", help="pure: 관련 시험만이 아니라 전부")
        p.add_argument("--md", action="store_true", help="impact: PR 본문용 표 출력")
        p.add_argument("--refresh", action="store_true")
    s = sub.add_parser("suite", help="3 test/local-suite 꺼내기·저장")
    s.add_argument("action", choices=["pull", "save", "path"])
    s.add_argument("-m", "--message", default="로컬 시험 갱신")
    s.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    try:
        repo = toplevel(a.repo)
        if a.cmd == "suite":
            if a.action == "pull":
                d, why = suite_pull(repo, a.force)
                print(f"{d / CFG['suite_dir']} — {why}")
            elif a.action == "save":
                h, why = suite_save(repo, a.message)
                print(f"{CFG['suite_branch']} {h[:8]} — {why}(push 금지)")
            else:
                print(suite_path(repo) / CFG["suite_dir"])
            return 0
        if a.cmd == "pure-set":
            d, c = pure_set(repo, a.refresh)
            print(json.dumps({**d, "cached": c}, ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "observe":
            print(observe_plan(repo, a.base))
            return 0
        report = {"head": git(repo, "rev-parse", "HEAD").strip(), "base": a.base, "steps": []}
        rc = 0
        if a.cmd in ("static", "gate"):
            rc |= run_static(repo, a.base, report)
        if a.cmd in ("pure", "gate"):
            rc |= run_pure(repo, a.base, report, a.all)
        if a.cmd in ("edges", "gate"):
            rc |= run_edges(repo, report)
        if a.cmd in ("impact", "gate"):
            rc |= run_impact(repo, a.base, report)
            if a.md or a.cmd == "impact":
                print(impact_md(report["steps"][-1]))
        if a.cmd == "gate":
            record(report, rc)
        return finish(report, a.report, rc)
    except EnvError as e:
        print(f"lrm-verify 환경: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
