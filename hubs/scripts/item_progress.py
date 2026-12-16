#!/usr/bin/env python3
"""기능 항목 설명 맨 위에 진행 칸(상태·단계·남은 카드·막힌 이유·마지막 갱신)을 모델 없이 채움(12-09).

내용은 feature_board(작업판 읽기 전용 현황판)를 그대로 씀. 새로 집계하지 않음.
항목 쓰기는 봇 채팅 안에서만 되므로 두 단계로 나눔:
  collect  자동화 precheck 가 뒤에서 부름(모델 없음, 기능 하나에 작업판 조회 약 15초라 겹치면 건너뜀). 열린 기능 항목마다 현황을 만들고, 직전과 다를 때만 대기 표(orca-progress.json)에 넣음.
  flush    orca_item.py drain(이미 도는 '허브 보고 옮기기' 봇 실행)이 부름. 대기 표의 바뀐 칸만 항목 설명에 씀.
설명은 진행 칸만 갈아 끼우고 나머지(참고 칸 등)는 그대로 둠. 댓글은 남기지 않음.
'마지막 갱신'은 카드가 바뀐 시각이라 확인만 하고 바뀐 게 없으면 쓰지 않음.

사용:
  item_progress.py collect [--bot 개발짱짱짱] [--item N] [--json]   현황 수집(바뀐 것만 대기 표에)
  item_progress.py show --item N                                    대기 표의 그 항목 칸 출력
  item_progress.py flush [--dry-run]                                대기 칸을 항목 설명에 씀(봇 채팅 실행 안에서만 됨)
환경: LRM_HUB_DIR 작업 폴더 · ORCA_BIN · BOARD_DIR 작업판
종료 코드: 0 성공(바뀐 것 없음 포함), 1 조회·쓰기 실패, 2 인자 오류
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import item_relay  # noqa: E402

QUEUE = "orca-progress.json"  # {항목 번호: {epic, hub, block, hash, written}}
HEAD = "## 진행 (자동 갱신)"
REST_RE = re.compile(r"^참고\s*$", re.M)  # 진행 칸 다음에 오는 원래 설명의 시작
UPDATED_RE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC")
STATES = ("🔴 막힘", "🟡 사용자 답 기다림", "🟢 진행")  # feature_board.render 첫 줄 머리
TODO_MAX = 5  # 남은 카드 이름을 보이는 개수
FAIL_BACKOFF_S = 1800  # 쓰기 실패한 칸을 다시 시도하기까지 쉬는 시간
FAIL_LIMIT = 3  # 같은 칸이 이만큼 실패하면 내용이 바뀔 때까지 접음(12-16 precheck 빈 실행)


def _path() -> str:
    return os.path.join(item_relay.hub_dir(), QUEUE)


@contextlib.contextmanager
def queue():
    os.makedirs(item_relay.hub_dir(), exist_ok=True)
    with open(_path() + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(_path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        with open(_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(_path() + ".tmp", _path())


def local_time(text: str) -> str:
    """현황판의 UTC 시각을 이 컴퓨터 시각(MM-DD HH:MM)으로"""
    m = UPDATED_RE.search(text)
    if not m:
        return "미기재"
    at = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return at.astimezone().strftime("%m-%d %H:%M")


def block(board: str) -> str:
    """feature_board 본문 → 진행 칸(마크다운). 시각·순서가 같으면 같은 글"""
    lines = board.splitlines()
    first = lines[0] if lines else ""
    state = next((st for st in STATES if first.startswith(st)), "알 수 없음")
    pick = lambda pre: next((ln[len(pre):].strip() for ln in lines if ln.startswith(pre)), "")  # noqa: E731
    stage = pick("- 단계:")
    now = re.search(r"▶ (\d+ \S+)", stage)
    total = len(re.findall(r"(?:^|→ )(?:▶ )?\d+ ", stage))
    done = re.search(r"(\d+)/(\d+)", pick("- 결과:"))
    todo = [ln[4:].strip() for ln in lines if ln.startswith("- ⏳")]
    out = [HEAD, f"- 상태: {state}"]
    out.append(f"- 지금 단계: {now.group(1) if now else '미지정'}" + (f" ({total}단계 중)" if total else ""))
    if done:
        left = int(done.group(2)) - int(done.group(1))
        out.append(f"- 남은 카드: {left}개 (전체 {done.group(2)}개)" + (f" — {', '.join(todo[:TODO_MAX])}" if todo else ""))
    if state == STATES[0]:
        out.append(f"- 막힌 이유: {pick('- 지금:') or '기록 없음'}")
    else:
        out.append(f"- 최근 기록: {pick('- 지금:') or '기록 없음'}")
    out.append(f"- 오너 할 일: {pick('👉 사용자 할 일:') or '없음'}")
    out.append(f"- 마지막 갱신: {local_time(board)} (카드가 바뀐 시각)")
    return "\n".join(out)


def splice(description: str, text: str) -> str:
    """설명의 진행 칸만 교체. 없으면 맨 위에 넣음"""
    desc = description or ""
    if desc.startswith(HEAD):
        m = REST_RE.search(desc)
        desc = desc[m.start():] if m else ""
    return f"{text}\n\n{desc}".rstrip() + "\n"


def board_text(epic: str) -> str:
    import feature_board

    return feature_board.BdReader().text(epic)


def collect(bot: str, only: str = "", lister=None, reader=None) -> dict:
    """반환 {changed: [번호], same: n, skipped: [(번호, 사유)]}"""
    res = {"changed": [], "same": 0, "skipped": [], "dropped": []}
    items = item_relay.feature_items(bot, lister)  # 열린 항목만(done·canceled 제외)
    if not only:
        live = {str(it["number"]) for it in items}
        with queue() as q:
            for key in [k for k in q if k not in live]:
                q.pop(key)  # 닫힌 항목 줄이 남으면 flush 가 매 회차 거부당함(12-10 #455)
                res["dropped"].append(key)
    epics = {}  # 허브 → 기능 카드. 같은 허브의 열린 항목(요청 항목 포함) 전부에 같은 칸을 씀(12-10 #453·#465)
    for it in items:
        epic = item_relay.epic_of_item(it)
        if epic and "." not in epic:
            epics.setdefault(it["hub"], epic)
    boards = {}
    for it in items:
        key = str(it["number"])
        if only and key != only:
            continue
        epic = epics.get(it["hub"])
        if not epic:
            continue
        try:
            if epic not in boards:
                boards[epic] = block((reader or board_text)(epic))
            text = boards[epic]
        except Exception as err:  # noqa: BLE001 — 한 기능의 작업판 조회 실패가 다른 기능을 막지 않게
            res["skipped"].append((key, f"{type(err).__name__}: {str(err)[:120]}"))
            continue
        digest = hashlib.sha1(text.encode()).hexdigest()[:12]
        with queue() as q:
            row = q.get(key) or {}
            if row.get("hash") == digest:
                res["same"] += 1
                continue
            q[key] = {"epic": epic, "hub": it["hub"], "block": text, "hash": digest, "written": row.get("written", "")}
        res["changed"].append(key)
    return res


def _ready(v: dict, now: float) -> bool:
    n = int(v.get("fail_n", 0))
    return n < FAIL_LIMIT and (not n or now - float(v.get("fail_at", 0)) >= FAIL_BACKOFF_S)


def pending(now: float | None = None) -> list:
    """쓸 칸 번호. 실패해 쉬는 칸·접은 칸은 뺌(자동화 precheck 가 빈 실행을 깨우지 않게)"""
    now = time.time() if now is None else now
    with queue() as q:
        return [k for k, v in q.items() if v.get("hash") and v["hash"] != v.get("written") and _ready(v, now)]


def prune_closed(runner) -> list:
    """대기 칸 중 닫힌 항목을 뺌. 읽기만 하므로 precheck 에서 부를 수 있음. 반환 뺀 번호"""
    gone = []
    for key in pending():
        try:
            item = runner(["show", key])
        except Exception as err:  # noqa: BLE001 — 조회 실패는 남겨 둠(flush 가 판단)
            if CLOSED_ERR.search(str(err)):
                gone.append(key)
            continue
        item = item.get("item", item)
        if isinstance(item, dict) and str(item.get("status")) in CLOSED:
            gone.append(key)
    for key in gone:
        _drop(key)
    return gone


def _failed(key: str, why: str) -> None:
    with queue() as q:
        row = q.get(key)
        if row:
            row.update(fail_n=int(row.get("fail_n", 0)) + 1, fail_at=time.time(), fail_why=why[:200])


CLOSED = ("done", "canceled", "cancelled")
CLOSED_ERR = re.compile(r"\b(done|cancel+ed|closed)\b|이미 (완료|닫|done)", re.I)


def _drop(key: str) -> None:
    with queue() as q:
        q.pop(key, None)


def flush(dry: bool = False, runner=None) -> tuple:
    """대기 칸을 항목 설명에 씀. 반환 (쓴 수, 실패 사유). runner 는 orca_item.run 과 같은 모양"""
    if runner is None:
        import orca_item

        runner = orca_item.run
    done, why = 0, []
    for key in pending():  # 한 항목 실패는 사유만 남기고 다음 항목 계속
        with queue() as q:
            row = dict(q[key])
        try:
            item = runner(["show", key])
            item = item.get("item", item)
            if str(item.get("status")) in CLOSED:
                _drop(key)
                continue
            desc = splice(str(item.get("description") or ""), row["block"])
            if not dry:
                runner(["set", key, "--description", desc])
        except Exception as err:  # noqa: BLE001 — orca_item.ItemError 등. 다음 회차 재시도
            if CLOSED_ERR.search(str(err)):
                _drop(key)  # 닫힌 항목 거부는 실패 아님
                continue
            why.append(f"#{key}: {str(err)[:120]}")
            _failed(key, str(err))
            continue
        if not dry:
            with queue() as q:
                if q.get(key, {}).get("hash") == row["hash"]:
                    q[key]["written"] = row["hash"]
        done += 1
    return done, " · ".join(why)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="item_progress.py", description="기능 항목 진행 칸 자동 갱신(모델 없음)")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--bot", default="")
    c.add_argument("--item", default="")
    c.add_argument("--json", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("--item", required=True)
    f = sub.add_parser("flush")
    f.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "show":
        with queue() as q:
            row = q.get(a.item)
        print(row["block"] if row else f"#{a.item} 대기 칸 없음 — collect 먼저")
        return 0 if row else 1
    if a.cmd == "flush":
        n, why = flush(a.dry_run)
        print(f"진행 칸 {'(dry) ' if a.dry_run else ''}{n}건 씀" + (f" · 실패 {why}" if why else ""))
        return 1 if why else 0
    os.makedirs(item_relay.hub_dir(), exist_ok=True)
    with open(_path() + ".run", "a") as run_lock:
        try:
            fcntl.flock(run_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 작업판 조회가 길어 회차가 겹치면 뒤 회차는 건너뜀
        except OSError:
            print("앞 회차 수집 중 — 건너뜀")
            return 0
        return report(a)


def report(a) -> int:
    try:
        res = collect(a.bot or item_relay.bot_name(), a.item)
    except RuntimeError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"진행 칸 바뀜 {len(res['changed'])} · 같음 {res['same']} · 건너뜀 {len(res['skipped'])}")
        for k, why in res["skipped"]:
            print(f"  건너뜀 #{k}: {why}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
