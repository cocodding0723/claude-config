#!/usr/bin/env python3
"""문서 사이트 확인 목록(GET·POST /api/confirm 뒤쪽). doc_browser.py 의 처리기만 부름. 표준 라이브러리 + 공용 모듈만 사용.

읽기: 진행 스냅샷(progress.json) → confirm_items.build → 항목 목록(안 함 먼저). 수집은 서버의 수집 회차(refresh)가 하고 요청은 캐시만 읽음.
쓰기('했음' 버튼): 화면은 항목 키 하나만 보냄(알 수 없는 키는 요청 형식 오류). 서버가 현재 목록에서 그 항목을 찾아
  확인 가능한 종류(결정·병합 제외)이고 아직 안 함일 때만 확인 기록(confirm-log.jsonl) → 담당 허브에 '사용자 원문: 확인 완료: … (출처: 문서 사이트)' 한 줄.
  문구는 서버가 목록의 제목으로 조립함. 허브를 모르면 메인으로 보냄.
  전달 결과는 감사 로그에만 남김. 이미 확인한 항목을 다시 눌러도 다시 보내지 않음(전달 실패면 허브·메인에 직접 알림).
감사 로그: docsite-audit.jsonl 에 {at, source, kind: confirm, key, result} 한 줄. 본문·토큰은 남기지 않음.
"""
from __future__ import annotations
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import approval_ledger  # noqa: E402
import card_actions as actions  # noqa: E402
import confirm_items as ci  # noqa: E402
import hub_tell  # noqa: E402
import progress_collect as pc  # noqa: E402
import todo_facts  # noqa: E402
import todo_items  # noqa: E402

REQUEST_KEYS = {"id"}
RELATED_MAX = 2
SNAP_MAX_AGE_S = 600  # 수집기가 이만큼 멈췄으면 목록이 낡았다고 알림
KIND_TEXT = {ci.REVIEW: "검수 자료", ci.COMMAND: "직접 실행 명령", ci.SHEET: "시트·콘솔 작업", ci.WINDOW: "창 승인"}
APPROVED_BASIS = "승인함·병합 대기"
VOID_BASIS = "승인 무효(미병합 닫힘)"
STALE_BASIS = "승인 낡음 — 새 커밋"
SAY = "확인 완료: {title} ({kind})"
AUDIT_NAME = "docsite-audit.jsonl"
DOCSITE = "docsite"  # 확인·승인 기록의 source 값


class RequestError(Exception):
    """사용자에게 보여 줄 거부 사유(원인 + 조치)와 HTTP 상태"""

    def __init__(self, status: int, why: str) -> None:
        super().__init__(why)
        self.status, self.why = status, why


def related_docs(item: dict, recs: list, limit: int = RELATED_MAX) -> list:
    """항목과 관련된 문서 [{id, title}] 최근 순. 결정은 그 번호를 가진 문서, PR 은 제목에 #번호가 든 문서, 그 밖은 같은 허브 문서"""
    if item["did"]:
        hit = [r for r in recs if any(d.get("id") == item["did"] for d in r.decisions)]
    elif item["kind"] == ci.MERGE:
        hit = [r for r in recs if f"#{item['key'].rsplit('#', 1)[-1]}" in r.title]
    else:
        hit = []
    hit = hit or [r for r in recs if item["hub"] and r.hub == item["hub"]]
    return [{"id": r.id, "title": r.title, "hub": r.hub, "mtime": r.mtime} for r in sorted(hit, key=lambda r: -r.mtime)[:limit]]


class Checklist:
    def __init__(self, store: ci.Store | None = None, teller: hub_tell.Teller | None = None, now=time.time) -> None:
        self.store = store or ci.Store()
        self.teller = teller or hub_tell.Teller(hub_tell.main_sender(self.store.dir))
        self.ledger = approval_ledger.Ledger(self.store.dir)
        self.now = now
        self.audit_path = os.path.join(self.store.dir, AUDIT_NAME)
        self._facts_cache: dict = {}
        self._items: list = []
        self._notes: list = []
        self._at = 0.0
        self._lock = threading.Lock()

    # ---- 읽기 ----
    def refresh(self, use_pr: bool = True) -> None:
        """스냅샷을 읽어 목록을 다시 만듦. 실패하면 이전 목록을 두고 안내만 남김"""
        notes = []
        try:
            snap = pc.load_snapshot(pc.snapshot_path())
        except pc.SourceError as err:
            snap, notes = None, [f"원천 읽기 실패 — {err}"]
        if snap is None and not notes:
            notes = ["원천 읽기 실패 — 진행 스냅샷 없음(수집기가 돌아야 목록이 채워짐)"]
        if snap is None:
            # 원천을 못 읽은 것과 '할 일 없음'은 다름: 빈 목록으로 build 하면 명부 항목이 전부 '함'으로 바뀌므로 build·명부 저장을 건너뜀
            with self._lock:
                self._notes = notes + ["이전 목록을 유지함"]
            return
        if self.now() - snap.get("updatedAt", 0) > SNAP_MAX_AGE_S:
            notes.append("진행 스냅샷이 낡음 — 수집기 확인 필요")
        raw = [(i["key"], i["bucket"], i["title"], i["since"] if isinstance(i.get("since"), (int, float)) else 0.0) for i in snap["items"]]
        now = self.now()
        facts = todo_facts.make_facts([r[0] for r in raw], self._facts_cache, now, use_pr)
        items = ci.build(raw, now, facts, self.store)
        with self._lock:
            self._items, self._notes, self._at = items, notes + facts.errors, now

    def payload(self) -> dict:
        with self._lock:
            items, notes, at = list(self._items), list(self._notes), self._at
        counts = {k: sum(1 for i in items if i.kind == k and not i.done) for k in ci.KIND_ORDER}
        return {"items": [self.public(i) for i in items], "todo": sum(counts.values()), "done": sum(1 for i in items if i.done),
                "counts": counts, "kinds": [{"kind": k, "label": label} for k, label in ci.KINDS], "notes": notes, "at": at, "scanning": not at}

    def public(self, item) -> dict:
        """항목 응답. 승인했지만 아직 병합 안 된 PR 은 todo 로 두고 approved(승인 시각)·basis 만 붙임(병합되면 done 으로 넘어감)"""
        d = item.public()
        if item.kind != ci.MERGE:
            return d
        rec = self.ledger.approvals().get(item.key)
        if not rec or rec.get("at", 0) < int(self.store.load_seen()["first"].get(item.key, 0)):
            return d
        info = self._facts_cache.get(item.key) or {}
        if item.done:
            if info.get("state") in todo_facts.CLOSED_STATES and info["state"] != "MERGED":
                d["basis"] = VOID_BASIS  # 병합 없이 닫힘: 승인은 쓰이지 않음(다시 열려도 옛 승인은 되살리지 않음)
        elif info.get("head") and rec.get("head", "") != info["head"]:
            d["basis"] = STALE_BASIS  # 승인 뒤 새 커밋: 안 함으로 두고 다시 승인받음
        else:
            d["approved"], d["basis"] = rec["at"], APPROVED_BASIS
        return d

    def fresh_pr(self, key: str):
        """캐시를 거치지 않는 PR 재조회 → {state, head, ...} 또는 None(조회 실패). 승인 직전 확인용"""
        repo, num = key[len(pc.PR_PREFIX):].rsplit("#", 1)
        return todo_facts.make_facts([key], {}, self.now(), True)._view(num, [repo])

    # ---- 쓰기: 했음 ----
    def handle(self, req: dict) -> dict:
        if not isinstance(req, dict) or set(req) != REQUEST_KEYS or not isinstance(req["id"], str):
            raise RequestError(400, "요청 형식 오류 — id(항목 키) 하나만 받음. 문구는 서버가 만듦")
        key = req["id"]
        item = self.find(key)
        if item is None:
            self.audit(key, "rejected:404")
            raise RequestError(404, "없는 항목 — 목록을 새로 고치세요")
        if item.kind not in ci.CONFIRMABLE:
            self.audit(key, "rejected:kind")
            raise RequestError(409, "이 종류는 '했음'으로 확인하지 않음 — 결정은 답으로, PR 은 병합으로 닫힘")
        if item.done:
            return self.again(key, item)
        at = int(self.now())
        if not self.store.confirm(key, DOCSITE, at, self.store.load_seen()["first"].get(key, at)):
            return self.again(key, item)
        return self.deliver(key, item)

    def deliver(self, key: str, item) -> dict:
        """담당에게 '확인 완료' 한 줄 전달하고 결과를 감사 로그에 남김"""
        hub = "" if item.hub in ("", todo_items.UNKNOWN_HUB) else pc.hub_slug(item.hub, pc.load_slugs(os.path.join(self.store.dir, "hubs.tsv")))
        out = self.teller.tell(hub, key, SAY.format(title=item.title, kind=KIND_TEXT[item.kind]))
        self.audit(key, f"{out.via}:{'ok' if out.ok else 'fail'}")
        self.refresh(use_pr=False)
        if not out.ok:
            raise RequestError(502, f"확인은 기록했지만 담당에게 전달하지 못함 — {out.note}. 허브·메인에 직접 알려 주세요")
        return {"ok": True, "via": out.via, "hub": out.hub, "note": out.note}

    def again(self, key: str, item) -> dict:
        """이미 확인한 항목을 또 누름. 다시 보내지 않음"""
        self.audit(key, "already")
        return {"ok": True, "already": True, "note": item.basis or "이미 확인됨"}

    # ---- 내부 ----
    def find(self, key: str):
        with self._lock:
            return next((i for i in self._items if i.key == key), None)

    def audit(self, key: str, result: str, kind: str = "confirm") -> None:
        key = key if ci.KEY_RE.fullmatch(key) else "invalid"  # 형식이 틀린 값은 그대로 남기지 않음(로그 오염 방지)
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.now())), "source": DOCSITE, "kind": kind, "key": key, "result": result}
        try:
            actions.append_line(self.audit_path, json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as err:
            print(f"감사 로그 기록 실패 {type(err).__name__}", file=sys.stderr, flush=True)
