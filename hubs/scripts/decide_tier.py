#!/usr/bin/env python3
"""결정 등급(auto·proceed·block) 판정·자동 진행 기록·묶음 보고(사용자 12-01 "결정 카드 병목": 7일 571장 중 87% 가 추천안).

등급:
  auto    카드를 보내지 않고 추천안으로 진행한 것으로 기록. 답은 answer_store 에 source=auto 로 남아 기존 소비자가 그대로 읽음.
          하루 2번(DECIDE_DIGEST_HOURS, 기본 10,17시) 묶음 보고 1장에 줄마다 되돌리기 버튼. 누르면 평소 답 경로로 허브에 전달됨
  proceed 카드는 보내되 추천안으로 먼저 진행. PROCEED_MIN 분 안에 다른 안을 고르면 평소 답 경로로 허브에 전달(= 되돌림 신호).
          지나도록 답이 없으면 추천안으로 확정 기록(settle). 그 뒤 버튼은 '이미 추천안으로 자동 진행함'으로 늦은 답 처리
  block   답을 기다림(기본값, 기존 동작)
만료: 상한이 block 이 아닌 카드(되돌리기 쉬움·보통)가 EXPIRE_H 시간 넘게 답이 없으면 추천안으로 확정하고 허브에 알리고 묶음 보고에 실음.
허용 상한은 hubs/decide_tiers.tsv 한 곳(되돌리기 값·결정 번호 규칙). AI 가 상한보다 느슨한 등급을 고르면 거부함.
기간 위임(12-01, delegation.py): 사용자가 위임을 켠 시트·Jira 카드는 상한과 무관하게 1번으로 자동 기록하고 묶음 보고에 '위임으로 자동 승인' 줄로 실음.
자율주행(12-02, delegation.py autopilot): 켜진 프로젝트 카드 중 표의 autopilot 범위는 추천안으로 자동 기록하고 묶음 보고에 '자율주행으로 자동 진행' 줄로 실음.
같이 일하기(12-02): 자율주행 범위 결정의 등급을 사용자 자리 여부로 고름(표 cowork 줄). 자리에 있으면 proceed(카드 + 먼저 진행 + 멈춤 버튼),
  야간 창(night-ask.sh)·자리 비움(board-delegate away)이면 auto. 멈춤(hold)을 누른 결정은 block: settle 이 확정하지 않고 작업판 관문도 통과 안 함.
auto 답은 사람 승인이 아님: 훅(pr_guard·jira_guard)과 작업판 관문은 source=auto 답을 승인으로 치지 않음.

사용:
  decide_tier.py gate --tier T --card-json J --title 제목 [--tag 허브]   slack_notify.sh 가 부름. auto 면 기록 후 'auto <번호> <추천>' 출력
  decide_tier.py allowed --did D-x [--reversible 쉬움]                    허용 상한 출력
  decide_tier.py digest [--if-due] [--dry-run]                             묶음 보고 1장(폴러가 회차마다 --if-due 로 부름)
  decide_tier.py settle [--dry-run]                                        proceed 확정·무응답 만료(폴러가 회차마다 부름)
종료 코드: 0 정상, 1 기록·전송 실패, 2 인자 오류·상한 위반.
"""
from __future__ import annotations  # 시스템 python3 3.9(자동화 precheck)에서 `X | None` 주석 허용

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import answer_store  # noqa: E402

HUB_DIR = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
TABLE_NAME = "decide_tiers.tsv"
LOG_NAME = "decide-tier.jsonl"  # 자동 처리한 결정 한 줄씩. 묶음 보고의 원본
STATE_NAME = "decide-tier-digest.json"
NOTIFY = os.environ.get("LRM_NOTIFY") or os.path.join(HERE, "slack_notify.sh")
AUTO, PROCEED, BLOCK = "auto", "proceed", "block"
TIERS = (AUTO, PROCEED, BLOCK)  # 느슨한 순
AUTO_TS = "auto."  # 카드 없이 기록한 결정의 가짜 ts 머리. Slack ts(숫자.숫자)와 겹치지 않음
DIGEST_ROWS_MAX = 20  # 버튼 줄 상한. Slack 메시지 블록 50개 안(줄마다 section+actions)
NOTIFY_TIMEOUT_S = 60
PROCEED_MIN = 30  # proceed 카드의 되돌리기 창
EXPIRE_H, EXPIRE_MAX_H = 24, 48  # 무응답 만료 기준. 48시간 넘은 카드는 재알림 대상도 아닌 옛 카드라 건드리지 않음(pending_rules max_age_hours)
EXPIRED = "expired"
DELEGATED = "delegated"  # delegation.REPORT_KIND 와 같음
DIGEST_KINDS = (AUTO, EXPIRED, DELEGATED)
# 결정 카드 길에서 위임을 적용하는 종류. 계획·검수는 작업판 관문(board_delegation)이 직접 봄
DELEGABLE = (("sheet", re.compile(r"D-[0-9A-Za-z]*SHEET")), ("jira", re.compile(r"D-JST")))
AUTOPILOT = "autopilot"  # delegation.AUTOPILOT 과 같음. 표 줄 머리이기도 함
COWORK, PRESENT, AWAY = "cowork", "present", "away"  # 표 줄 머리·자리 상태. away 는 delegation 종류 이름이기도 함
HOLD = "hold"  # 멈춤 버튼 기록 종류·버튼 값
NIGHT_ASK = os.environ.get("LRM_NIGHT_ASK_SH") or os.path.join(HERE, "..", "..", "claude", "hooks", "night-ask.sh")
REVOKE_HINT ="! ~/orca/board/bin/board-delegate --revoke <프로젝트> <종류> \"취소\""


class TierError(Exception):
    """상한 위반·인자 오류. 메시지는 원인 — 조치"""


def table_path(dirs=None) -> str:
    for d in dirs or (HUB_DIR, os.path.join(HERE, "..")):
        p = os.path.join(d, TABLE_NAME)
        if os.path.isfile(p):
            return p
    return ""


def load_table(path: str) -> tuple:
    """(되돌리기 값 → 상한, [(정규식, 상한, 설명)]). 틀린 줄은 건너뜀. 표가 없으면 빈 표 → 모두 block"""
    rev, ids = {}, []
    if not path:
        return rev, ids
    with open(path, encoding="utf-8") as f:
        for ln in f:
            c = ln.rstrip("\r\n").split("\t")
            if ln.startswith("#") or len(c) < 3 or c[2] not in TIERS:
                continue
            if c[0] == "reversible":
                rev[c[1]] = c[2]
            elif c[0] == "id":
                try:
                    ids.append((re.compile(c[1]), c[2], c[3] if len(c) > 3 else ""))
                except re.error:
                    continue
    return rev, ids


def load_autopilot(path: str) -> tuple:
    """자율주행 범위(되돌리기 값 집합, [번호 정규식]). 표가 없으면 빈 범위 → 아무것도 통과 안 함"""
    rev, ids = set(), []
    if not path:
        return rev, ids
    with open(path, encoding="utf-8") as f:
        for ln in f:
            c = ln.rstrip("\r\n").split("\t")
            if ln.startswith("#") or len(c) < 3 or c[0] != AUTOPILOT:
                continue
            if c[1] == "reversible":
                rev.add(c[2])
            elif c[1] == "id":
                try:
                    ids.append(re.compile(c[2]))
                except re.error:
                    continue
    return rev, ids


def autopilot_covers(did: str, reversible: str, needs_user: bool = False, table=None, scope=None) -> bool:
    """자율주행 중 사람 없이 통과하는 결정인가. 사용자 결정 표시 카드·block 번호 규칙(검수·병합 등)은 제외"""
    if needs_user:
        return False
    path = table_path()
    rev, rxs = scope if scope is not None else load_autopilot(path)
    if any(rx.match(did or "") for rx in rxs):
        return True
    _, ids = table if table is not None else load_table(path)
    return reversible in rev and not any(rx.match(did or "") and tier == BLOCK for rx, tier, _ in ids)


def load_cowork(path: str) -> dict:
    """자리 상태 → 자율주행 범위 결정의 등급. 줄이 없으면 auto(같이 일하기 이전 동작)"""
    out = {PRESENT: AUTO, AWAY: AUTO}
    if not path:
        return out
    with open(path, encoding="utf-8") as f:
        for ln in f:
            c = ln.rstrip("\r\n").split("\t")
            if not ln.startswith("#") and len(c) >= 3 and c[0] == COWORK and c[1] in out and c[2] in TIERS:
                out[c[1]] = c[2]
    return out


def night() -> bool:
    """야간 모드 창 안인가(night-ask.sh 판정 재사용). 도구가 없거나 실패하면 낮으로 봄(사람에게 카드가 가는 쪽)"""
    try:
        p = subprocess.run(["bash", NIGHT_ASK, "--status"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "now_active=yes" in p.stdout


def presence(tag: str, hub: str) -> str:
    """사용자 자리 상태. 자리 비움 표시는 사용자 '!' 명령으로만 생김(delegation 원장 보호)"""
    if night():
        return AWAY
    sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
    try:
        import delegation
    except ImportError:
        return PRESENT
    return AWAY if delegation.active(AWAY, [tag], hub=hub) is not None else PRESENT


def cowork_tier(tag: str, hub: str = "") -> str:
    """자율주행 범위 결정을 지금 어떤 등급으로 처리할지. 판정은 여기 한 곳(결정 카드 길·작업판 관문 공용)"""
    hub = hub or HUB_DIR
    return load_cowork(table_path([hub, os.path.join(HERE, "..")]))[presence(tag, hub)]


def hold(hub_dir: str, did: str, ts: str, now: float | None = None) -> None:
    """멈춤 버튼 기록. 이 결정은 사람 답을 기다림(block)"""
    append(os.path.join(hub_dir or HUB_DIR, LOG_NAME), {"at": int(time.time() if now is None else now), "kind": HOLD, "decision_id": did, "ts": ts})


def held(did: str, hub_dir: str = "") -> bool:
    return any(r.get("kind") == HOLD and r.get("decision_id") == did for r in read_jsonl(os.path.join(hub_dir or HUB_DIR, LOG_NAME)))


def strictest(*tiers) -> str:
    return max(tiers, key=TIERS.index)


def allowed(did: str, reversible: str, table=None) -> tuple:
    """(허용 상한, 이유). 되돌리기 값이 없거나 표에 없으면 block"""
    rev, ids = table if table is not None else load_table(table_path())
    cap = rev.get(reversible or "", BLOCK)
    why = f"되돌리기 {reversible or '미지정'} → {cap}"
    for rx, tier, note in ids:
        if rx.match(did or "") and TIERS.index(tier) > TIERS.index(cap):
            cap, why = tier, f"{rx.pattern} → {tier}({note})"
    return cap, why


def id_blocks(did: str, table=None) -> bool:
    """번호 규칙만으로 답을 기다리는 결정인가(병합·ready·삭제·외부 게시 등). 되돌리기 값 없이도 보낼 수 있음"""
    _, ids = table if table is not None else load_table(table_path())
    return any(rx.match(did or "") and tier == BLOCK for rx, tier, _ in ids)


def deadline_min(did: str, reversible: str, path: str = "") -> int:
    """Orca 항목 결정의 기한(분). 0 = 기한 없음(사람 답). 상한이 block 이면 0. 표 deadline 줄이 없으면 0"""
    path = path or table_path()
    if allowed(did, reversible, load_table(path))[0] == BLOCK or not path:
        return 0
    with open(path, encoding="utf-8") as f:
        for ln in f:
            c = ln.rstrip("\r\n").split("\t")
            if len(c) >= 3 and c[0] == "deadline" and c[1] == reversible and c[2].isdigit():
                return int(c[2])
    return 0


def wait_warn_min(path: str = "") -> int:
    """기한 없는 결정의 대기 경고(분). 0 = 경고 없음. 표 wait 줄 한 곳"""
    path = path or table_path()
    if not path:
        return 0
    with open(path, encoding="utf-8") as f:
        for ln in f:
            c = ln.rstrip("\r\n").split("\t")
            if len(c) >= 3 and c[0] == "wait" and c[1] == BLOCK and c[2].isdigit():
                return int(c[2])
    return 0


def check(tier: str, did: str, reversible: str, table=None) -> str:
    """상한 안이면 ''. 넘으면 원인 — 조치"""
    if tier not in TIERS:
        return f"--tier 값 오류: {tier} — {'|'.join(TIERS)} 중 하나"
    cap, why = allowed(did, reversible, table)
    if TIERS.index(tier) < TIERS.index(cap):
        return f"--tier {tier} 는 {did} 에 허용 안 됨(상한 {cap}: {why}) — --tier {cap} 이하로 보내거나 생략(전송 안 함)"
    return ""


def append(path: str, rec: dict) -> None:
    answer_store.AnswerStore.append(path, json.dumps(rec, ensure_ascii=False) + "\n")


def record_auto(card: dict, title: str, tag: str, hub_dir: str = "", now: float | None = None) -> str:
    """카드 없이 추천안으로 진행한 기록 3곳: 보낸 카드 기록(sent)·답 기록(inbox, source=auto)·묶음 보고 원본. 가짜 ts 반환"""
    hub_dir = hub_dir or HUB_DIR
    now = time.time() if now is None else now
    did, rec = card["decision_id"], int(card["recommended"])
    ts = f"{AUTO_TS}{int(now * 1e6)}"
    store = answer_store.AnswerStore(hub_dir)
    append(store.sent, {"at": int(now), "channel": "", "ts": ts, "thread_ts": "", "kind": "text", "title": title[:200], "tag": tag,
                        "form_kind": "decide", **card, "tier": AUTO})
    label = f"{rec}. {card['options'].get(str(rec), '')}"
    store.record(answer_store.Answer(did, ts, "", title, label, answer_store.AUTO, {"action": "pick", "pick": rec}), now)
    append(os.path.join(hub_dir, LOG_NAME), {"at": int(now), "kind": AUTO, "decision_id": did, "ts": ts, "tag": tag, "title": title[:120],
                                             "recommended": rec, "options": card["options"]})
    return ts


def delegated(card: dict, title: str, tag: str, hub_dir: str = "") -> str:
    """사용자 기간 위임이 켜진 종류의 카드면 1번(승인)으로 자동 기록하고 '' 아닌 결과. 위임 판정은 delegation.py.
    카드 길에는 조건 근거가 없어 any 위임만 통과. 병합 카드는 위임 종류에 없어 늘 지나감"""
    did = str(card.get("decision_id") or "")
    kind = next((k for k, rx in DELEGABLE if rx.match(did)), "")
    if not kind or "1" not in card.get("options", {}):
        return ""
    sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
    try:
        import delegation
    except ImportError:
        return ""
    rec = delegation.allows(kind, [tag], hub=hub_dir or HUB_DIR)
    if rec is None:
        return ""
    record_auto({**card, "recommended": 1}, title, tag, hub_dir)
    delegation.note(rec, did, title, tag, hub=hub_dir or HUB_DIR)
    return f"{AUTO} {did} 1"


def autopilot(card: dict, title: str, tag: str, hub_dir: str = "", needs_user: bool = False) -> str:
    """자율주행이 켜진 허브의 범위 안 카드면 추천안으로 자동 기록하고 '' 아닌 결과"""
    did = str(card.get("decision_id") or "")
    hub = hub_dir or HUB_DIR
    paths = [hub, os.path.join(HERE, "..")]
    if not tag or not autopilot_covers(did, str(card.get("reversible") or ""), needs_user, load_table(table_path(paths)),
                                       load_autopilot(table_path(paths))):
        return ""
    sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
    try:
        import delegation
    except ImportError:
        return ""
    rec = delegation.active(AUTOPILOT, [tag], hub=hub)
    if rec is None:
        return ""
    mode = cowork_tier(tag, hub)
    if mode == BLOCK:
        return ""
    if mode == PROCEED:  # 같이 일하기: 카드를 보내고 추천안으로 먼저 진행. 자율주행 범위라 상한 검사는 건너뜀
        append(os.path.join(hub, LOG_NAME), {"at": int(time.time()), "kind": PROCEED, "decision_id": did})
        return PROCEED
    record_auto(card, title, tag, hub_dir)
    delegation.note(rec, did, title, tag, hub=hub)
    return f"{AUTO} {did} {card['recommended']}"


def gate(tier: str, card: dict, title: str, tag: str, hub_dir: str = "", needs_user: bool = False) -> str:
    """slack_notify.sh 입구. 상한 위반이면 TierError. auto·위임·자율주행이면 기록하고 'auto 번호 선택', 그 밖은 등급 이름"""
    did = str(card.get("decision_id") or "")
    if out := delegated(card, title, tag, hub_dir) or autopilot(card, title, tag, hub_dir, needs_user):
        return out
    if why := check(tier, did, str(card.get("reversible") or ""), load_table(table_path([hub_dir or HUB_DIR, os.path.join(HERE, "..")]))):
        raise TierError(why)
    if tier == PROCEED:  # 카드 ts 는 전송 뒤에야 생기므로 시각으로 짝지음(settle)
        append(os.path.join(hub_dir or HUB_DIR, LOG_NAME), {"at": int(time.time()), "kind": PROCEED, "decision_id": did})
    if tier != AUTO:
        return tier
    record_auto(card, title, tag, hub_dir)
    return f"{AUTO} {did} {card['recommended']}"


# ---- proceed 확정·무응답 만료 ----
def close_auto(store, c: dict, now: float) -> bool:
    """카드에 추천안 답을 source=auto 로 남김. 이미 답이 있으면 False(사람 답이 먼저)"""
    rec = int(c["recommended"])
    label = f"{rec}. {c['options'].get(str(rec), '')}"
    return not store.record(answer_store.Answer(c["decision_id"], c["ts"], c.get("channel", ""), c.get("title", ""), label, answer_store.AUTO,
                                                {"action": "pick", "pick": rec}), now)


def tell_hub(store, c: dict) -> None:
    """만료를 결정을 올린 허브에 평소 답처럼 전달. 실패해도 기록은 유지(묶음 보고로 사용자에게 보임)"""
    try:
        import answer_route
        import main_inbox
        rec = int(c["recommended"])
        body = f"결정 {c['decision_id']} = 선택 {rec}({c['options'].get(str(rec), '')}) ({EXPIRE_H}시간 무응답, 추천안 자동 확정)"
        answer_route.Router(store, main_inbox.sender("decide_tier", "answer")).route(c["decision_id"], c["ts"], answer_store.AUTO, body)
    except Exception as err:  # noqa: BLE001 — 전달 실패가 만료 기록을 막지 않음
        print(f"결정 {c['decision_id']} 허브 전달 실패({type(err).__name__}) — 묶음 보고에는 실림", file=sys.stderr)


def settle(hub_dir: str = "", now: float | None = None, dry: bool = False, deliver=tell_hub) -> list:
    """(동작, 결정 번호) 목록. proceed 는 PROCEED_MIN 분 지나면 확정, 상한이 block 이 아닌 카드는 EXPIRE_H 시간 무응답이면 만료"""
    hub_dir = hub_dir or HUB_DIR
    now = time.time() if now is None else now
    store, table = answer_store.AnswerStore(hub_dir), load_table(table_path([hub_dir, os.path.join(HERE, "..")]))
    asked = [r for r in read_jsonl(os.path.join(hub_dir, LOG_NAME)) if r.get("kind") == PROCEED and isinstance(r.get("at"), int)]
    done = []
    for c in store.cards():
        if c["by"] or c["ts"].startswith(AUTO_TS) or not isinstance(c.get("at"), int) or "recommended" not in c:
            continue
        age = now - c["at"]
        proceed = any(r["decision_id"] == c["decision_id"] and r["at"] - 60 <= c["at"] <= r["at"] + 600 for r in asked)
        if proceed and held(c["decision_id"], hub_dir):  # 멈춤: 사람 답을 기다림. 만료도 안 함
            continue
        if proceed and age >= PROCEED_MIN * 60:
            if dry or close_auto(store, c, now):
                done.append((PROCEED, c["decision_id"]))
        elif not proceed and EXPIRE_H * 3600 <= age < EXPIRE_MAX_H * 3600 and allowed(c["decision_id"], str(c.get("reversible") or ""), table)[0] != BLOCK:
            if dry or close_auto(store, c, now):
                done.append((EXPIRED, c["decision_id"]))
                if not dry:
                    append(os.path.join(hub_dir, LOG_NAME), {"at": int(now), "kind": EXPIRED, "decision_id": c["decision_id"], "ts": c["ts"],
                                                             "tag": c.get("tag", ""), "title": str(c.get("title", ""))[:120],
                                                             "recommended": int(c["recommended"]), "options": c["options"]})
                    deliver(store, c)
    return done


# ---- 묶음 보고 ----
def state_path(hub_dir: str) -> str:
    return os.path.join(hub_dir, STATE_NAME)


def load_state(hub_dir: str) -> dict:
    try:
        with open(state_path(hub_dir), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(hub_dir: str, st: dict) -> None:
    tmp = state_path(hub_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, state_path(hub_dir))


def due_slot(st: dict, now: datetime.datetime) -> str:
    """지금 보고할 시간대 이름. 이미 보고한 시간대·시각 전이면 ''. merge_batch.due_slot 과 같은 규칙"""
    hours = sorted(int(h) for h in (os.environ.get("DECIDE_DIGEST_HOURS") or "10,17").split(",") if h.strip().isdigit())
    passed = [h for h in hours if now.hour >= h]
    if not passed:
        return ""
    slot = f"{now:%Y%m%d}-{passed[-1]:02d}"
    return "" if st.get("last_slot") == slot else slot


def read_jsonl(path: str) -> list:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        pass
    return out


def pending_rows(hub_dir: str, since: int) -> list:
    """묶음 보고에 아직 안 실린 자동 처리 기록. 같은 번호는 마지막 것만"""
    rows = {}
    for r in read_jsonl(os.path.join(hub_dir, LOG_NAME)):
        if not (r.get("kind") in DIGEST_KINDS and isinstance(r.get("at"), int) and r["at"] > since):
            continue
        if r["kind"] == DELEGATED and isinstance(r.get("delegation"), dict):
            rows[r.get("decision_id")] = {**rows.get(r.get("decision_id"), {}), **r}  # 같은 카드의 auto 줄 선택지를 이어받음
        elif isinstance(r.get("options"), dict):
            rows[r.get("decision_id")] = r
    return sorted(rows.values(), key=lambda r: r["at"])


def delegated_line(r: dict, at: str) -> str:
    d = r["delegation"]
    until = str(d.get("until", ""))[11:16]
    revoke = REVOKE_HINT.replace('<프로젝트>', str(d.get('project'))).replace('<종류>', str(d.get('kind')))
    if d.get("kind") == AUTOPILOT:
        pick = f"{r['recommended']}번 {r['options'].get(str(r['recommended']), '')}" if isinstance(r.get("options"), dict) and "recommended" in r else "승인"
        return (f"• {r.get('tag') or '허브 미확인'} · {r.get('title', '')} — 자율주행으로 자동 진행({pick}, "
                f"{str(d.get('until', ''))[5:10]} {until}까지, {at}). 끄기: {revoke}")
    return (f"• {r.get('tag') or '허브 미확인'} · {r.get('title', '')} — 위임으로 자동 승인({d.get('kind')}, 조건 {d.get('cond')}, "
            f"{until}까지, {at}). 되돌리기: {REVOKE_HINT.replace('<프로젝트>', str(d.get('project'))).replace('<종류>', str(d.get('kind')))} "
            f"로 위임을 끄고 담당 허브에 {r['decision_id']} 취소를 지시")


def digest_text(rows: list) -> str:
    lines = [f"자동 진행한 결정 {len(rows)}건",
             "• 배경: 되돌리기 쉬운 결정은 카드 없이 추천안으로 진행하고 하루 2번 모아 알림. 바꿀 줄만 아래 버튼을 누르면 담당 허브에 전달됨",
             "• 용어: 되돌리기 — 추천안 대신 다른 안으로 바꾸라는 신호. 위임 — 사용자가 기간을 정해 맡긴 승인(board-delegate). 자율주행 — 사용자가 켠 프로젝트의 중간 결정을 추천안으로 진행"]
    for r in rows:
        at = time.strftime("%m-%d %H:%M", time.localtime(r["at"]))
        if r.get("kind") == DELEGATED:
            lines.append(delegated_line(r, at))
            continue
        how = "24시간 무응답, 추천안 확정" if r.get("kind") == EXPIRED else "추천안 진행"
        lines.append(f"• {r.get('tag') or '허브 미확인'} · {r.get('title', '')} — {r['recommended']}번 {r['options'].get(str(r['recommended']), '')} ({how}, {at})")
    if len(rows) > DIGEST_ROWS_MAX:
        lines.append(f"• 버튼은 앞 {DIGEST_ROWS_MAX}건만. 나머지는 decide-answer <번호> <선택지> 로 바꿈")
    return "\n".join(lines)


def revert_rows(rows: list) -> list:
    """줄마다 되돌리기 버튼 재료(slack_notify.sh 가 버튼 블록으로 만듦). 추천안이 아닌 선택지만"""
    return [{"decision_id": r["decision_id"], "line": f"{r.get('title', '')}",
             "options": {k: v for k, v in r["options"].items() if k != str(r["recommended"])}}
            for r in rows[:DIGEST_ROWS_MAX] if isinstance(r.get("options"), dict) and "recommended" in r]


def send_digest(text: str, rows: list, slot: str) -> bool:
    env = {**os.environ, "LRM_REVERT_ROWS": json.dumps(revert_rows(rows), ensure_ascii=False)}
    cmd = [NOTIFY, "--kind", "progress", "--from", "decide_tier", "--state", slot or str(int(time.time())), text]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=NOTIFY_TIMEOUT_S, stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0


def digest(hub_dir: str = "", if_due: bool = False, dry: bool = False, now: datetime.datetime | None = None) -> int:
    hub_dir = hub_dir or HUB_DIR
    st = load_state(hub_dir)
    slot = due_slot(st, now or datetime.datetime.now()) if if_due else ""
    if if_due and not slot:
        return 0
    rows = pending_rows(hub_dir, int(st.get("reported_until") or 0))
    if not rows:
        if slot and not dry:
            save_state(hub_dir, {**st, "last_slot": slot})
        print("보고할 자동 결정 없음")
        return 0
    text = digest_text(rows)
    if dry:
        print(text)
        return 0
    if not send_digest(text, rows, slot):
        print("묶음 보고 전송 실패 — slack_notify.sh 확인. 다음 회차에 다시 보냄", file=sys.stderr)
        return 1
    save_state(hub_dir, {**st, "last_slot": slot or st.get("last_slot", ""), "reported_until": rows[-1]["at"]})
    print(f"묶음 보고 {len(rows)}건")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate")
    g.add_argument("--tier", default=BLOCK)
    g.add_argument("--card-json", required=True, help="slack_notify.sh 가 검증한 카드 필드(decision_id·options·recommended·reversible)")
    g.add_argument("--title", required=True)
    g.add_argument("--tag", default="")
    g.add_argument("--hub-dir", default="")
    g.add_argument("--needs-user", action="store_true", help="사용자 결정 표시. 자율주행 중에도 사람에게 보냄")
    al = sub.add_parser("allowed")
    al.add_argument("--did", required=True)
    al.add_argument("--reversible", default="")
    st = sub.add_parser("settle")
    st.add_argument("--dry-run", action="store_true")
    dg = sub.add_parser("digest")
    dg.add_argument("--if-due", action="store_true")
    dg.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "allowed":
            cap, why = allowed(a.did, a.reversible)
            print(f"{cap}\t{why}")
            return 0
        if a.cmd == "settle":
            for what, did in settle(dry=a.dry_run):
                print(f"{what}\t{did}")
            return 0
        if a.cmd == "digest":
            return digest(if_due=a.if_due, dry=a.dry_run)
        try:
            card = json.loads(a.card_json)
        except ValueError:
            raise TierError("--card-json 형식 오류 — slack_notify.sh 의 카드 필드 JSON")
        if not isinstance(card, dict) or not isinstance(card.get("options"), dict):
            raise TierError("--card-json 에 options 없음 — --options 카드에서만 등급 사용")
        print(gate(a.tier, card, a.title, a.tag, a.hub_dir, a.needs_user))
        return 0
    except TierError as err:
        print(f"거부: {err}", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"기록 실패({err.strerror}) — {HUB_DIR} 쓰기 권한 확인 뒤 다시 보내세요", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
