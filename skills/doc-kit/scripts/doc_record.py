"""Claude 문서 검사 기록. docs_skeleton.py check 가 결과를, Claude Docs 쓰기 훅이 마지막 수정 시각을 남기고
ready·병합 관문(dev_merge)이 '변경 문서:' 링크 문서의 통과 기록이 마지막 수정보다 새것인지 본다.
훅은 claude.ai 문서를 직접 읽지 못해서(MCP 전용) 로컬 기록으로 잇는다(12-16 항목 792)."""
import json
import os
import re
import time

REV_RE = re.compile(r"<doc\b[^>]*\brev=['\"](\d+)|\"rev\"\s*:\s*(\d+)")
KEY_RE = re.compile(r"artifact/([A-Za-z0-9_-]{8,})|\b([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b")


def folder():
    return os.environ.get("DOC_CHECK_DIR") or os.path.join(os.path.expanduser("~"), ".config", "lrm-hubs", "doc-check")


def keys(text):
    return sorted({a or b for a, b in KEY_RE.findall(text or "")})


def _path(key, ext):
    return os.path.join(folder(), re.sub(r"[^\w-]", "_", key) + ext)


def _write(key, ext, data):
    try:
        os.makedirs(folder(), exist_ok=True)
        with open(_path(key, ext), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        pass


def _read(key, ext):
    try:
        with open(_path(key, ext), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


DOC_REV_RE = re.compile(r"<doc\b[^>]*\brev=['\"](\d+)")


def rev(text):
    """쓰기 응답의 판 번호 중 가장 큰 것. 없으면 0"""
    return max((int(a or b) for a, b in REV_RE.findall(text or "")), default=0)


def doc_rev(text):
    """read 결과의 첫 <doc rev=…>. 본문 속 숫자는 보지 않음"""
    m = DOC_REV_RE.search(text or "")
    return int(m.group(1)) if m else 0


def has_slug(ks):
    """쓰기 훅은 slug 로 기록할 때가 있어, 통과 기록은 slug 를 알 때만 남김"""
    return any(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", k) for k in ks)


def mark_write(ks, r=0):
    for k in ks:
        _write(k, ".write", {"at": time.time(), "rev": r})


def save(ks, fails, kind="change", r=0):
    for k in ks:
        _write(k, ".json", {"ok": not fails, "at": time.time(), "rev": r, "kind": kind, "fails": fails[:6], "keys": ks})


def stale(rec, writes):
    """검사한 판보다 뒤에 쓴 판이 있으면 True. 판 번호가 없으면 시각으로"""
    for w in writes:
        if w.get("rev") and rec.get("rev"):
            if int(w["rev"]) > int(rec["rev"]):
                return True
        elif float(w.get("at") or 0) > float(rec.get("at") or 0):
            return True
    return False


def why(key):
    """통과면 ''. Claude Docs 도구로 쓴 적 없는 문서(HTML 아티팩트·다른 컴퓨터)는 기록을 요구하지 않음"""
    rec = _read(key, ".json")
    cmd = f"docs_skeleton.py check --kind change --doc https://claude.ai/artifact/{key} <read 결과 파일>"
    if not rec:
        return f"변경 문서 {key} 검사 기록 없음 — Claude Docs read 결과를 {cmd} 로 검사할 것" if _read(key, ".write") else ""
    if rec.get("kind", "change") != "change":
        return f"변경 문서 {key} 를 --kind {rec.get('kind')} 로 검사함 — {cmd}"
    if not rec.get("ok"):
        return f"변경 문서 {key} 검사 실패: " + " / ".join(rec.get("fails") or [])[:300]
    writes = [w for w in (_read(k, ".write") for k in rec.get("keys") or [key]) if w]
    if stale(rec, writes):
        return f"변경 문서 {key} 가 검사한 판 뒤에 수정됨 — 다시 read 해 {cmd} 로 검사할 것"
    return ""
