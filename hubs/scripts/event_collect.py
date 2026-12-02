#!/usr/bin/env python3
"""이벤트 원장 수집: 흩어진 허브 기록(jsonl)을 공통 형식 한 줄로 정규화해 원장에 증분 추가.

왜: 결정 대기·재작업·실패 원인을 매주 숫자로 보려면 기록을 작업 단위로 묶은 한 곳이 필요함(관측 단계, 사용자 12-01).
공통 형식: {id, src, at(epoch 초 int), kind, task, hub, actor(user|ai|bot), ref, data}
  task 는 찾을 수 있는 작업 키 중 앞선 것: 티켓(LRM-123) → 작업판 카드 id → 브랜치. 못 찾으면 "".
반복 실행 안전: 원본별 커서(줄 끝 바이트 위치 + 파일 머리 서명). 원본이 통째로 바뀌면(머리 서명 다름·크기 줄어듦)
  처음부터 다시 읽고 원장에 이미 있는 id 는 건너뜀. 통째로 다시 쓰는 장부(tasks.jsonl)는 본 id 목록으로 거름.
  원장 추가 뒤 커서 저장 전에 죽어도, 다음 실행이 원장 꼬리의 id 를 읽어 같은 이벤트를 두 번 쓰지 않음.
원본 하나가 없거나 깨져도 나머지는 진행(그 원본 커서는 그대로, 결과의 errors 에 남김). 깨진 줄은 건너뛰고 셈.
읽기 전용: 원본 기록을 고치지 않음. 쓰는 것은 원장과 커서 파일뿐.

사용: event_collect.py [--only 원본,…] [--json] [--dry-run]
예:   event_collect.py                 # 모든 원본 증분 수집
      event_collect.py --only gh_events,incidents --json
      event_collect.py --list          # 원본 목록과 경로
환경: LRM_HUB_DIR 허브 폴더(기본 ~/.config/lrm-hubs) · LRM_EVENTS 원장 경로(기본 <허브 폴더>/events.jsonl)
      BOARD_INCIDENTS·BOARD_DIR 작업판 사고 기록 · LRM_TICKET_KEYS 티켓 접두사(','·기본 LRM)
종료 코드: 0 성공(원본 일부 실패 포함, errors 확인), 1 원장·커서 쓰기 실패, 2 인자 오류
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
HEAD_SIG_BYTES = 256  # 머리 서명 길이. 통째로 다시 쓴 파일 감지용
TEXT_MAX = 200  # data 에 옮기는 글 길이 상한(원문은 원본에 남음)
EXTRA_SOURCES = []  # 다른 모듈이 붙이는 원본(세션 기록 등). (이름, 수집 함수) — 함수는 (상태, 설정) → (이벤트, 새 상태)


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def ledger_path() -> str:
    return os.environ.get("LRM_EVENTS") or os.path.join(hub_dir(), "events.jsonl")


def cursor_path() -> str:
    return ledger_path() + ".cursor.json"


def incidents_path() -> str:
    p = os.environ.get("BOARD_INCIDENTS")
    if p:
        return p
    return os.path.join(os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board"), "incidents.jsonl")


# ---- 시각·작업 키 ----

def to_epoch(value) -> int:
    """int·float epoch, ISO 문자열(Z·시간대 포함), 시간대 없는 ISO(이 기기 지역 시각으로 봄) → epoch 초. 못 읽으면 0"""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value / 1000) if value > 1e11 else int(value)  # 밀리초 epoch 도 받음
    s = str(value).strip()
    if not s:
        return 0
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return to_epoch(float(s))
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int(dt.timestamp())  # 시간대 없으면 지역 시각으로 해석됨


def ticket_re():
    keys = [k.strip().upper() for k in (os.environ.get("LRM_TICKET_KEYS") or "LRM").split(",") if k.strip()]
    return re.compile(r"(?<![A-Za-z0-9])(%s)-(\d+)(?!\d)" % "|".join(map(re.escape, keys)), re.I)


CARD_RE = re.compile(r"(?<![\w-])(lrm-[a-z0-9]{3,5}(?:\.\d+)*)(?![\w-])")  # 작업판 카드 id(예 lrm-me9j.7). 숫자만인 건 티켓이라 제외


def task_key(*texts, card="", branch="") -> str:
    """티켓 → 카드 → 브랜치 순. texts 는 브랜치·제목·본문처럼 티켓이 섞여 있을 수 있는 글"""
    rx = ticket_re()
    for t in (branch, *texts):
        m = rx.search(str(t or ""))
        if m:
            return f"{m.group(1).upper()}-{int(m.group(2))}"
    if card:
        return str(card)
    for t in texts:
        m = CARD_RE.search(str(t or ""))
        if m and not re.fullmatch(r"lrm-\d+", m.group(1)):
            return m.group(1)
    return str(branch or "")


def cut(text, n=TEXT_MAX) -> str:
    return " ".join(str(text or "").split())[:n]


def ev(at, kind, task="", hub="", actor="bot", ref="", **data) -> dict:
    return {"at": to_epoch(at), "kind": kind, "task": task or "", "hub": hub or "", "actor": actor,
            "ref": str(ref or ""), "data": {k: v for k, v in data.items() if v not in (None, "", [], {})}}


# ---- 원본별 변환. 한 줄(dict) → 이벤트 목록 ----

def from_hub_reports(d):
    task = d.get("task") if d.get("task") not in (None, "", "없음") else ""
    return [ev(d.get("at"), "report." + str(d.get("kind") or "info"), task_key(task, d.get("text"), card=d.get("card")),
               d.get("hub"), "ai", d.get("id"), decision_id=d.get("decision_id"), recommend=d.get("recommend"),
               card=d.get("card"), title=cut(str(d.get("text") or "").split("\n")[0], 80))]


def from_slack_inbox(d):
    at = d.get("received_at") or d.get("ts")
    task = task_key(d.get("title"), d.get("text"))
    if d.get("decision_id") and d.get("action") == "pick":
        return [ev(at, "decision.answer", task, "", "user", d.get("decision_id"), decision_id=d.get("decision_id"),
                   pick=d.get("pick"), card_kind=d.get("kind"), source=d.get("source"))]
    kind = {"thread_reply": "user.reply", "reaction": "user.reaction"}.get(d.get("type"), "user." + str(d.get("type") or d.get("kind") or "other"))
    return [ev(at, kind, task, "", "user", d.get("parent_ts") or d.get("ts"), decision_id=d.get("decision_id"),
               action=d.get("action"), emoji=d.get("emoji"))]


def from_slack_sent(d):
    return [ev(d.get("at"), "slack.sent", task_key(d.get("title"), card=d.get("card")), "", "bot", d.get("ts"),
               form_kind=d.get("form_kind"), decision_id=d.get("decision_id"), tag=d.get("tag"), channel=d.get("channel"))]


def from_answer_delivery(d):
    return [ev(d.get("at"), "decision.delivery", "", "", "bot", d.get("decision_id"),
               decision_id=d.get("decision_id"), state=d.get("state"), ok=d.get("ok"))]


def from_gh_events(d):
    actor = "ai" if d.get("mine") or d.get("by_me") else "bot"
    return [ev(d.get("ts"), "gh." + str(d.get("kind") or "event"), task_key(d.get("title"), branch=d.get("branch")), "", actor,
               d.get("url") or d.get("id"), repo=d.get("repo"), pr=d.get("pr"), result=d.get("result"),
               workflow=d.get("workflow"), branch=d.get("branch"), mine=bool(d.get("mine") or d.get("by_me")))]


def from_usage_limit(d):
    return [ev(d.get("at"), "usage.limit", task_key(d.get("cwd")), "", "bot", d.get("session"), account=d.get("account"))]


def from_user_approvals(d):
    return [ev(d.get("ts") or d.get("at"), "user.approval", task_key(d.get("text"), branch=d.get("branch")), "", "user",
               d.get("session_id"), approval=d.get("kind"), repo=d.get("repo"), branch=d.get("branch"), text=cut(d.get("text"), 80))]


def from_confirm_log(d):
    return [ev(d.get("at"), "user.confirm", task_key(d.get("source")), "", "user", d.get("key"), source=cut(d.get("source"), 120))]


def from_alert_dedup(d):
    return [ev(d.get("at"), "alert." + str(d.get("action") or "other"), "", "", "bot", d.get("rid") or d.get("key"),
               reason=d.get("reason"), key=cut(d.get("key"), 120), state=cut(d.get("state"), 80))]


def from_incidents(d):
    return [ev(d.get("at"), "incident." + str(d.get("kind") or "other"), task_key(card=d.get("card"), branch=d.get("branch")), "",
               "bot", d.get("card") or d.get("branch"), cause=cut(d.get("cause")), source=d.get("source"),
               card=d.get("card"), branch=d.get("branch"))]


def from_tasks(d):
    """작업 장부 한 행 → 상태 이력 한 건당 이벤트 하나. 장부는 통째로 다시 쓰여 snapshot 방식으로 읽음"""
    task = task_key(d.get("text")) or str(d.get("id") or "")
    return [ev(h.get("at"), "task.state", task, d.get("hub"), "ai", d.get("id"), state=h.get("state"), ledger_id=d.get("id"))
            for h in (d.get("history") or []) if isinstance(h, dict)]


# 원본 표: 이름 → (경로 함수, 변환, 방식). append = 끝에만 붙는 기록, snapshot = 통째로 다시 쓰는 장부
SOURCES = {
    "hub_reports": (lambda: os.path.join(hub_dir(), "hub-reports.jsonl"), from_hub_reports, "append"),
    "slack_inbox": (lambda: os.path.join(hub_dir(), "slack-inbox.jsonl"), from_slack_inbox, "append"),
    "slack_sent": (lambda: os.path.join(hub_dir(), "slack-sent.jsonl"), from_slack_sent, "append"),
    "answer_delivery": (lambda: os.path.join(hub_dir(), "answer-delivery.jsonl"), from_answer_delivery, "append"),
    "gh_events": (lambda: os.path.join(hub_dir(), "gh-events.jsonl"), from_gh_events, "append"),
    "usage_limit": (lambda: os.path.join(hub_dir(), "usage-limit.jsonl"), from_usage_limit, "append"),
    "user_approvals": (lambda: os.path.join(hub_dir(), "user-approvals.jsonl"), from_user_approvals, "append"),
    "confirm_log": (lambda: os.path.join(hub_dir(), "confirm-log.jsonl"), from_confirm_log, "append"),
    "alert_dedup": (lambda: os.path.join(hub_dir(), "alert-dedup.jsonl"), from_alert_dedup, "append"),
    "incidents": (incidents_path, from_incidents, "append"),
    "tasks": (lambda: os.path.join(hub_dir(), "tasks.jsonl"), from_tasks, "snapshot"),
}


# ---- 읽기 ----

def head_sig(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha1(f.read(HEAD_SIG_BYTES)).hexdigest()[:16]


def line_id(src: str, raw: bytes, n: int) -> str:
    """같은 원본·같은 줄 → 같은 id. 한 줄이 여러 이벤트가 되면 순번 n 으로 구분"""
    return f"{src}:{hashlib.sha1(raw).hexdigest()[:16]}" + (f":{n}" if n else "")


def read_append(src, path, conv, state):
    """(이벤트, 새 상태, 깨진 줄 수, 다시 읽었는지). 끝나지 않은 마지막 줄은 다음 회차로 미룸"""
    size = os.path.getsize(path)
    sig = head_sig(path)
    off = int(state.get("offset") or 0)
    reread = off > size or (off and state.get("sig") != sig)
    if reread:
        off = 0
    out, bad = [], 0
    with open(path, "rb") as f:
        f.seek(off)
        for raw in f:
            if not raw.endswith(b"\n"):
                break
            off += len(raw)
            line = raw.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                evs = conv(d) if isinstance(d, dict) else None
            except (ValueError, TypeError, AttributeError):
                evs = None
            if evs is None:
                bad += 1
                continue
            for n, e in enumerate(evs):
                if e["at"]:
                    out.append({"id": line_id(src, line, n), "src": src, **e})
    return out, {"offset": off, "sig": sig}, bad, bool(reread)


def read_snapshot(src, path, conv, state):
    """통째로 다시 쓰는 장부. 이벤트 id 를 (행 id·시각·종류·자료)로 만들어 본 목록으로 거름"""
    seen = set(state.get("seen") or [])
    out, bad = [], 0
    with open(path, "rb") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                evs = conv(d) if isinstance(d, dict) else None
            except (ValueError, TypeError, AttributeError):
                evs = None
            if evs is None:
                bad += 1
                continue
            for e in evs:
                key = json.dumps([e["ref"], e["at"], e["kind"], e["data"]], ensure_ascii=False, sort_keys=True)
                eid = f"{src}:{hashlib.sha1(key.encode()).hexdigest()[:16]}"
                if e["at"] and eid not in seen:
                    seen.add(eid)
                    out.append({"id": eid, "src": src, **e})
    return out, {"seen": sorted(seen)}, bad, False


def ledger_ids(path: str, start: int = 0, srcs=None) -> set:
    """원장에서 start 바이트 뒤의 이벤트 id. srcs 를 주면 그 원본 것만"""
    ids = set()
    try:
        with open(path, "rb") as f:
            f.seek(start)
            for raw in f:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and (srcs is None or d.get("src") in srcs):
                    ids.add(d.get("id"))
    except OSError:
        pass
    return ids


@contextlib.contextmanager
def locked(path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".lock", "a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        yield


def load_cursor() -> dict:
    try:
        with open(cursor_path(), encoding="utf-8") as f:
            c = json.load(f)
            return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cursor(c: dict) -> None:
    p = cursor_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False)
    os.replace(tmp, p)


def all_sources() -> dict:
    """이름 → 수집 함수 (상태) → (이벤트, 새 상태, 깨진 줄, 다시 읽음)"""
    load_plugins()
    out = {}
    for name, (path_fn, conv, mode) in SOURCES.items():
        reader = read_snapshot if mode == "snapshot" else read_append
        out[name] = (lambda st, n=name, p=path_fn, c=conv, r=reader: r(n, p(), c, st))
    for name, fn in EXTRA_SOURCES:
        out[name] = fn
    return out


def collect(only=None, dry=False) -> dict:
    """증분 수집 1회. 결과 {added, by_source, bad, errors, ledger}"""
    path = ledger_path()
    res = {"ledger": path, "added": 0, "by_source": {}, "bad": {}, "errors": {}, "reread": [], "missing": []}
    with locked(path):
        cur = load_cursor()
        states = cur.get("sources") or {}
        size_now = os.path.getsize(path) if os.path.exists(path) else 0
        # 원장에 붙인 뒤 커서 저장 전에 멈춘 회차의 꼬리: 그 id 는 다시 쓰지 않음
        skip = ledger_ids(path, min(int(cur.get("ledger_size") or 0), size_now)) if size_now > int(cur.get("ledger_size") or 0) else set()
        new_rows, new_states = [], {}
        for name, fn in all_sources().items():
            if only and name not in only:
                continue
            try:
                evs, st, bad, reread = fn(states.get(name) or {})
            except FileNotFoundError:
                res["missing"].append(name)
                continue
            except Exception as err:  # 원본 하나의 실패가 나머지를 막지 않게
                res["errors"][name] = f"{type(err).__name__}: {err}"[:300]
                continue
            if reread:
                res["reread"].append(name)
                skip |= ledger_ids(path, 0, {name})
            evs = [e for e in evs if e["id"] not in skip]
            skip |= {e["id"] for e in evs}
            new_rows.extend(evs)
            new_states[name] = st
            res["by_source"][name] = len(evs)
            if bad:
                res["bad"][name] = bad
        new_rows.sort(key=lambda e: e["at"])
        res["added"] = len(new_rows)
        if dry:
            return res
        if new_rows:
            with open(path, "a", encoding="utf-8") as f:
                f.write("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in new_rows))
                f.flush()
                os.fsync(f.fileno())
        states.update(new_states)
        save_cursor({"sources": states, "ledger_size": os.path.getsize(path) if os.path.exists(path) else 0})
    return res


def read_events(path=None, since=0, until=None) -> list:
    """원장 읽기(지표 계산용). 깨진 줄은 건너뜀"""
    out = []
    try:
        with open(path or ledger_path(), encoding="utf-8") as f:
            for ln in f:
                try:
                    e = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("at", 0) >= since and (until is None or e["at"] < until):
                    out.append(e)
    except OSError:
        pass
    return out


def build_parser():
    p = argparse.ArgumentParser(prog="event_collect.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="허브 기록 → 이벤트 원장 증분 수집", epilog=__doc__)
    p.add_argument("--only", default="", help="이 원본만(','). 이름은 --list")
    p.add_argument("--json", action="store_true", help="결과를 JSON 으로")
    p.add_argument("--dry-run", action="store_true", help="읽고 세기만, 원장·커서는 그대로")
    p.add_argument("--list", action="store_true", help="원본 이름 목록")
    return p


def load_plugins():
    """세션 기록 수집기 같은 추가 원본. 없으면 허브 기록만"""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    sys.modules.setdefault("event_collect", sys.modules[__name__])  # 직접 실행해도 추가 원본이 같은 표에 등록되게
    try:
        import session_events  # noqa: F401  (불러오면 EXTRA_SOURCES 에 등록)
    except ImportError:
        pass


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    names = all_sources()
    if args.list:
        for n, (pf, _, mode) in SOURCES.items():
            print(f"{n}\t{mode}\t{pf()}")
        for n, _ in EXTRA_SOURCES:
            print(f"{n}\tplugin")
        return 0
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    if only - set(names):
        print(f"오류: 모르는 원본 {','.join(sorted(only - set(names)))} — --list 로 확인", file=sys.stderr)
        return 2
    try:
        res = collect(only or None, args.dry_run)
    except OSError as err:
        print(f"오류: 원장·커서 쓰기 실패({err}) — LRM_EVENTS 경로 권한 확인", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"이벤트 {res['added']}건 추가 → {res['ledger']}" + (" (dry-run)" if args.dry_run else ""))
        for n, c in sorted(res["by_source"].items()):
            print(f"  {c:>6}  {n}" + (f"  (깨진 줄 {res['bad'][n]})" if n in res["bad"] else ""))
        for n, e in res["errors"].items():
            print(f"  실패  {n}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
