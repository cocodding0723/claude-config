"""Claude 문서 검사 기록. docs_skeleton.py check 가 결과를, Claude Docs 쓰기 훅이 마지막 수정 시각을 남기고
ready·병합 관문(dev_merge)이 '변경 문서:' 링크 문서의 통과 기록이 마지막 수정보다 새것인지 본다.
훅은 claude.ai 문서를 직접 읽지 못해서(MCP 전용) 로컬 기록으로 잇는다(12-16 항목 792)."""
import json
import os
import re
import time

KEY_RE = re.compile(r"artifact/([A-Za-z0-9_-]{8,})|\"slug\"\s*:\s*\"([0-9a-f-]{36})\"")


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


def mark_write(ks):
    for k in ks:
        _write(k, ".write", {"at": time.time()})


def save(ks, fails):
    for k in ks:
        _write(k, ".json", {"ok": not fails, "at": time.time(), "fails": fails[:6], "keys": ks})


def why(key):
    """통과면 ''. 기록 없음·실패·검사 뒤 수정은 사유"""
    rec = _read(key, ".json")
    cmd = "docs_skeleton.py check --kind change <read 결과 파일>"
    if not rec:
        return f"변경 문서 {key} 검사 기록 없음 — Claude Docs read 결과를 {cmd} 로 검사할 것"
    if not rec.get("ok"):
        return f"변경 문서 {key} 검사 실패: " + " / ".join(rec.get("fails") or [])[:300]
    last = max(float((_read(k, ".write") or {}).get("at") or 0) for k in rec.get("keys") or [key])
    if last > float(rec.get("at") or 0):
        return f"변경 문서 {key} 가 검사 뒤 수정됨 — 다시 read 해 {cmd} 로 검사할 것"
    return ""
