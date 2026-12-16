"""PreToolUse(Bash·claude-artifacts publish_files|publish_version): orca bot item comment|reply --file, orca artifacts share|update, 아티팩트 도구로 올리는 .html 을 doc-kit check.py 로 검사해 실패면 거부.
doc-kit 을 거치지 않은 손 HTML 이 그대로 게시되던 사고(12-16 항목 774). 문서가 아닌 HTML 은 <meta name="doc-kit-not-doc" content="사유">.
실행 실패·파일 없음은 통과(게시 자체를 막지 않음)."""
import json
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
CHECK = os.environ.get("DOC_KIT_CHECK") or os.path.normpath(os.path.join(HERE, "..", "..", "..", "skills", "doc-kit", "scripts", "check.py"))
FAILED = "❌ 검사 실패"
CHANGE = os.environ.get("DOC_KIT_CHANGE") or os.path.join(os.path.dirname(CHECK), "change_doc.py")
CHANGE_MARK = "claude:viewport-fit-sides"
CLI_VARS = {"$ORCA_CLI_COMMAND", "${ORCA_CLI_COMMAND}"}


def segments(cmd):
    try:
        lex = shlex.shlex(cmd.replace("\\\n", " ").replace("$(", " ("), posix=True, punctuation_chars=";&|\n()`")
        lex.commenters = ""
        lex.whitespace_split = True
        lex.whitespace = " \t\r"
        toks = list(lex)
    except ValueError:
        return []
    out, cur = [], []
    for t in toks:
        if t and set(t) <= set(";&|\n()`"):
            out.append(cur)
            cur = []
        else:
            cur.append(t)
    return out + [cur]


def files(seg):
    """게시 명령이면 올리는 파일 목록, 아니면 []"""
    at = next((i for i, t in enumerate(seg) if os.path.basename(t) == "orca" or t in CLI_VARS), None)
    if at is None:
        return []
    a = seg[at + 1:]
    words = [t for t in a if not t.startswith("-")]
    art = words[:2] in (["artifacts", "share"], ["artifacts", "update"])
    bot = words[:3] == ["bot", "item", "comment"] or words[:2] == ["bot", "reply"]
    if not (art or bot):
        return []
    got, i = [], 0
    while i < len(a):
        t = a[i]
        if t == "--file" and i + 1 < len(a):
            got.append(a[i + 1])
            i += 1
        elif t.startswith("--file="):
            got.append(t.split("=", 1)[1])
        i += 1
    if art and not got:
        got += [w for w in words[2:] if w.lower().endswith((".html", ".htm"))]
    return got


def meta(text, name):
    for tag in re.findall(r"<meta\s[^>]*>", text, re.I):
        attrs = {k.lower(): v for k, _, v in re.findall(r"([\w-]+)\s*=\s*([\"'])(.*?)\2", tag)}
        if attrs.get("name") == name and attrs.get("content", "").strip():
            return attrs["content"].strip()
    return None


def change_verdict(path, part=False):
    """change_doc.py 산출물(변경 문서·설계 양식)은 change_doc.py check 로. path 는 파일 하나 또는 한 묶음(개요+상세 장) 목록"""
    paths = path if isinstance(path, list) else [path]
    try:
        r = subprocess.run([sys.executable, "-I", CHANGE, "check"] + (["--part"] if part else []) + paths, capture_output=True, text=True, timeout=20)
        probs = json.loads(r.stdout).get("problems", []) if r.returncode == 1 else []
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    return [f"{p.get('problem')} — {p.get('fix')}" for p in probs][:6]


def verdict(path, cwd):
    """(실패 사유 줄들) — 빈 목록이면 통과"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    if len(meta(text, "doc-kit-not-doc") or "") >= 5:
        return []
    if meta(text, CHANGE_MARK):
        if os.path.basename(path) != "index.html":
            return change_verdict(path, True)
        base = os.path.dirname(path)
        pages = [os.path.join(base, l) for l in re.findall(r"href=['\"](?![a-z][\w+.-]*:|//)([^'\"#/]+\.html)", text)]
        return change_verdict([path] + [p for p in pages if os.path.isfile(p)])
    try:
        args = [sys.executable, "-I", CHECK] + (["--report"] if meta(text, "doc-kit-kind") == "보고서" else [])
        for opt, name in (("--audience", "doc-kit-audience"), ("--project", "doc-kit-project")):
            if meta(text, name):
                args += [opt, meta(text, name)]
        r = subprocess.run(args + [path], capture_output=True, text=True, timeout=20, cwd=cwd if os.path.isdir(cwd) else None)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 1 or FAILED not in r.stdout:
        return []
    lines = [l.strip() for l in (r.stdout + r.stderr).splitlines() if l.strip()]
    return [l[2:] for l in lines if l.startswith("- ")][:6] or lines[:6]


def mcp_targets(d):
    """claude-artifacts publish_files·publish_version 이 올리는 HTML (표시 이름, 파일 경로). 내용으로 온 것은 임시 파일로"""
    name, ti = str(d.get("tool_name") or ""), d.get("tool_input") or {}
    if name.endswith("__publish_files"):
        return [(f.get("as") or f.get("path"), f.get("path")) for f in ti.get("files") or []
                if isinstance(f, dict) and str(f.get("as") or f.get("path") or "").lower().endswith((".html", ".htm")) and f.get("path")]
    if name.endswith("__publish_version") and isinstance(ti.get("content"), str):
        import tempfile
        cwd = d.get("cwd") or os.getcwd()
        tmp = os.path.join(tempfile.mkdtemp(prefix=".doc-check-", dir=cwd if os.access(cwd, os.W_OK) else None), "page.html")  # publish_version 은 doctype 필수라 상세 장 규칙(doctype 있음)으로 검사
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(ti["content"])
        return [("index.html", tmp)]
    return []


def single_page(bundle):
    """개요가 링크한 상세 장이 이번 묶음에 모두 있으면(한 장 문서 포함) 재게시라도 묶음 검사를 그대로"""
    names = {os.path.basename(str(s)) for s, _ in bundle}
    for shown, path in bundle:
        if os.path.basename(str(shown)) == "index.html":
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    links = re.findall(r"href=['\"](?![a-z][\w+.-]*:|//)([^'\"#]+\.html)", f.read())
            except OSError:
                return False
            return all(os.path.basename(l) in names for l in links)
    return False


def is_change(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False
    return bool(meta(text, CHANGE_MARK)) and len(meta(text, "doc-kit-not-doc") or "") < 5


def deny(bad):
    body = "\n".join(f"- {p}: " + " / ".join(w) for p, w in bad)
    why = ("doc-kit 검사 실패 HTML 은 게시 불가 — doc-kit 스킬 절차로 다시 만든 뒤 "
           f"`python3 {CHECK} <파일>` 통과를 확인하고 올릴 것. "
           "독자·프로젝트를 바꿔 검사했다면 <meta name=\"doc-kit-audience\" content=\"개발자\">·<meta name=\"doc-kit-project\" content=\"이름\"> 를 넣는다. "
           "문서가 아닌 HTML(퀴즈·게임·캡처 뷰어)은 <head> 에 <meta name=\"doc-kit-not-doc\" content=\"사유\"> 추가.\n" + body)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": why}}, ensure_ascii=False))


def main():
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return
    if "claude-artifacts__" in str(d.get("tool_name") or ""):
        cwd = d.get("cwd") or os.getcwd()
        targets = mcp_targets(d)
        bundle = [t for t in targets if is_change(t[1])]
        bad = [(shown, why) for shown, path in targets if (shown, path) not in bundle for why in [verdict(path, cwd)] if why]
        ti = d.get("tool_input") or {}
        part = bool(ti.get("slug")) and ti.get("mode") != "replace" and not single_page(bundle)
        why = change_verdict([p for _, p in bundle], part) if bundle else []
        if why:
            bad.append((", ".join(s for s, _ in bundle), why))
        if str(d.get("tool_name")).endswith("__publish_version"):
            import shutil
            for _, path in targets:
                shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        if bad:
            deny(bad)
        return
    cmd = (d.get("tool_input") or {}).get("command") or ""
    if "orca" not in cmd.lower() or ".htm" not in cmd:
        return
    cwd = d.get("cwd") or os.getcwd()
    bad = []
    inner = [seg for sub in re.findall(r"\$\(([^()]*)\)", cmd) for seg in segments(sub)]
    for seg in segments(cmd) + inner:
        if seg[:1] == ["cd"]:
            cwd = os.path.join(cwd, os.path.expanduser(seg[1] if len(seg) > 1 else "~"))
            continue
        for p in files(seg):
            if not p.lower().endswith((".html", ".htm")):
                continue
            full = os.path.join(cwd, os.path.expanduser(p))
            why = verdict(full, cwd)
            if why:
                bad.append((p, why))
    if bad:
        deny(bad)


if __name__ == "__main__":
    main()
