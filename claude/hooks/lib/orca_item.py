"""Orca 봇 항목 전체 읽기. `orca bot item show` 는 한 번에 events 50개만 주고 nextCursor 를 남김.
첫 페이지만 쓰면 긴 항목의 뒤쪽 owner 답을 못 봄(12-09 PR #1712, 항목 453)."""
import json
import os
import subprocess

MAX_PAGES = 200  # 무한 반복 방지(50 x 200 = 1만 이벤트)


def _page(orca, iid, after):
    args = [orca, "bot", "item", "show", str(iid), "--json"]
    if after:
        args += ["--after", after]
    out = subprocess.run(args, capture_output=True, text=True, timeout=15)
    return json.loads(out.stdout)["result"] if out.returncode == 0 else None


def show(iid, orca=None):
    """항목 JSON(result), events 는 nextCursor 를 따라 끝까지 모음. 실패는 None"""
    orca = orca or os.environ.get("ORCA_BIN", "orca")
    try:
        first = _page(orca, iid, None)
        if first is None:
            return None
        events = list(first.get("events") or [])
        cursor = first.get("nextCursor")
        for _ in range(MAX_PAGES):
            if not cursor:
                break
            page = _page(orca, iid, cursor)
            if page is None:
                return None
            more = page.get("events") or []
            nxt = page.get("nextCursor")
            if not more:
                break
            events += more
            if nxt == cursor:
                break
            cursor = nxt
        first["events"] = events
        first.pop("nextCursor", None)
        return first
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
