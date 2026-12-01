"""작업 흐름도 데이터: 작업판 기능 카드(열린 epic)를 단계별로 묶음. 문서 모아보기 서버의 GET /api/flow 가 씀.

단계 이름·판정은 작업판 규칙(board/lib/board_flow.py)을 그대로 씀. 설치본은 링크라 resolve 로 저장소 board/lib 를 찾음.
칩 상세는 있는 데이터만: 티켓(external_ref·jira: label·제목의 [ABC-123]), 브랜치(branch: label), PR(pr: label, 하위 카드 포함),
마지막 보고(기능과 하위 카드 중 가장 최근 metadata.beat_note).
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "board/lib"))
import board_flow  # noqa: E402

BOARD_DIR = os.environ.get("LRM_FLOW_BOARD") or os.path.expanduser("~/orca/board")
BD = os.environ.get("LRM_FLOW_BD", "bd")
TIMEOUT_S = 20
NOTE_MAX = 300
TICKET_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
NO_PROJECT = ""


def label_values(card: dict, head: str) -> list:
    return [x[len(head):] for x in card.get("labels") or [] if x.startswith(head)]


def ticket_of(card: dict) -> str:
    ref = str(card.get("external_ref") or "")
    if ref.startswith("jira-"):
        return ref[len("jira-"):]
    jira = label_values(card, "jira:")
    if jira:
        return jira[0]
    m = TICKET_RE.search(card.get("title") or "")
    return m.group(1) if m else ""


def last_report(cards: list) -> "dict | None":
    """beat_note 가 있는 카드 중 가장 최근 것"""
    best = None
    for c in cards:
        meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
        note = str(meta.get("beat_note") or "").strip()
        if not note:
            continue
        at = c.get("heartbeat_at") or c.get("updated_at") or ""
        if best is None or at > best["at"]:
            best = {"at": at, "text": note[:NOTE_MAX], "card": c.get("id")}
    return best


def build(rows: list) -> dict:
    """bd list 행 → 흐름도 payload. 단계 표시가 있는 열린 기능 카드만"""
    kids: dict[str, list] = {}
    for r in rows:
        rid = str(r.get("id") or "")
        if "." in rid:
            kids.setdefault(rid.split(".", 1)[0], []).append(r)
    features = []
    for r in rows:
        if r.get("status") == "closed" or not board_flow.is_feature(r):
            continue
        st = board_flow.current(r)
        if st is None:
            continue
        tree = [r] + kids.get(str(r.get("id")), [])
        project = (label_values(r, "project:") or [NO_PROJECT])[0]
        features.append({
            "id": r.get("id"), "title": re.sub(r"^\s*\[[^\]]*\]\s*", "", r.get("title") or "") or r.get("title") or "",
            "project": project, "stage": st.key, "status": r.get("status"),
            "size": board_flow.SIZES.get(board_flow.size_of(r), ""),
            "ticket": ticket_of(r), "branches": label_values(r, "branch:"),
            "prs": sorted({p for c in tree for p in label_values(c, "pr:")}),
            "report": last_report(tree), "updated": r.get("updated_at") or "",
        })
    features.sort(key=lambda f: f["updated"], reverse=True)
    return {"stages": [{"key": s.key, "name": s.name} for s in board_flow.STAGES], "features": features}


class Flow:
    """작업판 읽기 + 마지막 성공 결과 보관. 실패하면 이전 결과를 유지하고 error 에 원인을 남김"""

    def __init__(self):
        self._data = {"stages": [{"key": s.key, "name": s.name} for s in board_flow.STAGES], "features": []}
        self._at = 0.0
        self._error = ""
        self._lock = threading.Lock()

    def refresh(self):
        try:
            p = subprocess.run([BD, "list", "--all", "--json", "--limit", "0"], cwd=BOARD_DIR, capture_output=True,
                               text=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
            if p.returncode != 0:
                raise RuntimeError(f"bd 종료 코드 {p.returncode}")
            rows = json.loads(p.stdout or "[]")
            if not isinstance(rows, list):
                raise ValueError("목록 아님")
            data = build([r for r in rows if isinstance(r, dict)])
        except (OSError, subprocess.TimeoutExpired, ValueError, RuntimeError) as e:
            with self._lock:
                self._error = f"작업판 읽기 실패({type(e).__name__}) — {BOARD_DIR} 에서 bd list 확인"
            return
        with self._lock:
            self._data, self._at, self._error = data, time.time(), ""

    def payload(self) -> dict:
        with self._lock:
            return dict(self._data, at=self._at, error=self._error)
