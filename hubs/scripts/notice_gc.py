#!/usr/bin/env python3
"""정리 후보 목록(읽기 전용, 12-07): 죽은 기능 코디네이터 작업 공간 + 알림으로 생긴 봇 항목.
죽은 코디네이터 = 이름이 feat-·coord-feat- 로 시작하고 보관되지 않았으며 살아 있는 터미널이 없는 작업 공간.
알림 항목 = 제목에 orca_item.NOTICES 문구가 든 열린 봇 항목. 지우거나 닫지 않음 — 삭제는 오너 승인 뒤 사람이 함.
사용: notice_gc.py [--json]   종료 코드: 0 목록 냄, 1 orca 호출 실패"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from orca_item import NOTICES  # noqa: E402

COORD = ("feat-", "coord-feat-")


def orca(*args):
    out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), *args, "--json"], capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "{}")
    if not data.get("ok"):
        raise RuntimeError(f"orca {' '.join(args)} 실패 — Orca 실행 확인")
    return data["result"]


def dead_coords():
    live = {t.get("worktreeId") for t in orca("terminal", "list")["terminals"] if not t.get("orphaned")}
    rows = []
    for w in orca("worktree", "list", "--limit", "1000")["worktrees"]:
        name = os.path.basename(w.get("path", ""))
        if name.startswith(COORD) and not w.get("isArchived") and w.get("id") not in live:
            rows.append({"name": name, "path": w["path"], "branch": (w.get("branch") or "").replace("refs/heads/", ""),
                         "status": w.get("workspaceStatus", "")})
    return rows


def notice_items():
    rows = []
    for bot in orca("bot", "list")["bots"]:
        for it in orca("bot", "item", "list", "--bot", bot["name"], "--limit", "100")["items"]:
            if any(n in (it.get("title") or "") for n in NOTICES):
                rows.append({"bot": bot["name"], "number": it["number"], "status": it["status"], "title": it["title"][:80]})
    return rows


def main():
    try:
        res = {"coords": dead_coords(), "items": notice_items()}
    except (RuntimeError, OSError, ValueError, KeyError) as err:
        sys.stderr.write(f"오류: {err}\n")
        return 1
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False))
        return 0
    print(f"죽은 코디네이터 작업 공간 {len(res['coords'])}개")
    for r in res["coords"]:
        print(f"- {r['name']} ({r['branch']}, {r['status']}) {r['path']}")
    print(f"알림 항목 {len(res['items'])}개")
    for r in res["items"]:
        print(f"- {r['bot']} #{r['number']} [{r['status']}] {r['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
