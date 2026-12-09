"""사람 승인이 필요한 거부를 Orca 봇 항목 질문으로 올리고, 그 답을 결정 카드 승인으로 기록(12-03 사용자 결정).

왜: ready·병합·새 PR 거부가 나면 세션이 사람을 기다리며 멈춤(12-03 집계 ready 3건). 결정 카드를 손으로 올리는 단계를 훅이 대신함.
흐름: 거부 → request() 가 hub_report outbox 에 decide 한 줄(topic=approval:<결정 번호>) → '허브 보고 옮기기' 자동화가
  항목 needs-you 질문(승인/거절)으로 올림 → owner 답 → 재시도 때 approved() 가 항목을 읽어 승인이면 승인 장부(approval_ledger)에
  card:<결정 번호> 로 기록하고 통과. 승인 원천은 항목 답뿐(12-09 결정, Slack 시절 답 기록은 읽지 않음).
중복 방지: <작업 폴더>/approval-requests.json 에 결정 번호를 남겨 두 번째 거부부터는 새 요청을 만들지 않음.
실패(모듈·폴더·orca 없음)는 조용히 넘어가 거부 문구만 그대로 둠 — 훅 판정을 바꾸지 않음."""
import json
import os
import re
import subprocess
import sys
import time

STATE = "approval-requests.json"
HUB = "hook-approval"  # outbox 보고의 허브 이름(봇 항목 제목 앞머리)
TOPIC = "approval:"
# 카드 필수 칸(사용자 12-03: 번호만 있는 카드는 무슨 작업인지 모름). 빠지면 카드를 만들지 않음
FIELDS = {"ws": "작업 공간", "work": "요청한 기능", "pr": "PR", "why": "왜 지금", "yes": "승인하면", "no": "거절하면"}
YES = re.compile(r"^\s*(1|승인|진행|ok|yes|ㅇㅇ|응)\W*$", re.I)
NO = re.compile(r"거절|보류|하지\s*마|말아|취소|금지|no\b", re.I)
RECOMMENDED = re.compile(r"\s*\(recommended\)\s*$", re.I)  # 추천 선택지를 고르면 orca 가 답 끝에 붙임(12-09 실제 답 형식)
KEY = "card:"  # 승인 장부 키 앞머리(pr: 키와 섞이지 않게)
WAIT = "승인 요청을 Orca 항목에 올렸다(결정 {did}). 같은 명령을 다시 치지 말고 사용자 답을 기다려라 — 승인 답이 오면 재시도가 통과"
SENT = "승인 요청이 이미 Orca 항목에 있음(결정 {did}). 사용자 답을 기다려라 — 승인 답이 오면 재시도가 통과"


def _state_path(hub_dir):
    return os.path.join(hub_dir, STATE)


def _load(hub_dir):
    try:
        with open(_state_path(hub_dir), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(hub_dir, d):
    p = _state_path(hub_dir)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def _one(v, n=120):
    return " ".join(str(v or "").split())[:n].replace(",", "·")  # 선택지 구분자(,) 충돌 방지


def card(title, ctx, did):
    """쉬운 말 카드 (본문, 선택지). 필수 칸이 비면 ValueError. 결정 번호 등 내부 기호는 맨 아래 참고 줄에만"""
    miss = [label for k, label in FIELDS.items() if not _one(ctx.get(k))]
    if miss:
        raise ValueError("승인 카드 필수 칸 없음: " + ", ".join(miss))
    text = "\n".join([
        _one(title, 40),
        f"배경: {_one(ctx['ws'], 40)} 작업 공간에서 「{_one(ctx['work'], 60)}」 진행 중. {_one(ctx['why'])}",
        f"PR: {_one(ctx['pr'], 160)}",
        "용어: 없음",
        f"참고: 결정 번호 {did}",
    ])
    return text, f"1=승인 => {_one(ctx['yes'])},2=거절 => {_one(ctx['no'])}"


def request(did, title, why, hub_dir, scripts, ctx=None, repo=""):
    """결정 번호 did 의 승인 질문을 outbox 에 한 번만 올림. 반환: 거부 문구에 붙일 안내('' = 올리지 못함)"""
    try:
        state = _load(hub_dir)
        if did in state:
            return SENT.format(did=did)
        text, options = card(title, dict(ctx or {}, why=(ctx or {}).get("why") or why), did)
        sys.path.insert(0, scripts)
        import hub_report
        rep = {"hub": HUB, "task": hub_report.NO_TASK, "kind": "decide", "text": text, "files": [],
               "options": options, "recommend": "1", "decision_id": did, "reversible": "어려움", "no_doc": True,
               "topic": TOPIC + did}
        hub_report.add(hub_report.outbox_path(), rep, time.time(), False)
        state[did] = {"at": int(time.time()), "title": title[:120], "repo": repo}
        _save(hub_dir, state)
        return WAIT.format(did=did)
    except Exception:  # noqa: BLE001 요청 실패는 거부 판정에 영향 없음
        return ""


def auto_grant(did, title, scripts):
    """승인 등급 표(hubs/approval_tiers.tsv)가 auto 면 사후 보고 기록 후 True. 모듈·표를 못 읽으면 False(사람 승인 그대로)"""
    try:
        sys.path.insert(0, scripts)
        import approval_tier
        if approval_tier.grade(did, title) != approval_tier.AUTO:
            return False
        approval_tier.log_auto(did, title, "훅 자동 승인")
        return True
    except Exception:  # noqa: BLE001 판정 실패는 사람 승인으로
        return False


def item_answer(item):
    """owner 의 마지막 답 → True(승인)·False(거절)·None(아직)"""
    last = None
    for e in item.get("events", []):
        if e.get("kind") == "commented" and (e.get("actor") or {}).get("kind") == "owner":
            last = str((e.get("data") or {}).get("text") or "")
    if last is None:
        return None
    last = RECOMMENDED.sub("", last)
    if NO.search(last):
        return False
    return True if YES.search(last) else None


def _show(iid):
    try:
        out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), "bot", "item", "show", iid, "--json"],
                             capture_output=True, text=True, timeout=15)
        return json.loads(out.stdout)["result"] if out.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def _item_id(hub_dir, did):
    for name in ("orca-items.json", "orca-items-feature.json"):
        try:
            with open(os.path.join(hub_dir, name), encoding="utf-8") as f:
                iid = json.load(f).get(TOPIC + did)
        except (OSError, ValueError, AttributeError):
            continue
        if iid:
            return iid
    return ""


def approved(did, store, hub_dir, show=None, repo=""):
    """기록된 승인이 있거나, 이번에 항목 답이 승인이면 기록하고 True.
    결정 번호(D-RDY12 등)는 저장소를 담지 않음 — 요청 때 남긴 저장소와 다르면 다른 PR 의 승인이라 False(저장소 없는 옛 요청은 그대로)"""
    asked = _load(hub_dir).get(did)
    if repo and isinstance(asked, dict) and asked.get("repo") and asked["repo"].lower() != repo.lower():
        return False
    if KEY + did in store.approvals():
        return True
    if asked is None:
        return False  # 훅이 올린 요청이 아니면 항목을 찾지 않음
    iid = _item_id(hub_dir, did)
    item = (show or _show)(iid) if iid else None
    if not item or item_answer(item) is not True:
        return False
    store.approve(KEY + did, "orca-item")
    return True
