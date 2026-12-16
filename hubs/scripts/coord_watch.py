#!/usr/bin/env python3
"""멈춘 기능 코디네이터 깨우기. 열린 기능 카드마다 코디네이터 작업 공간을 보고, 이어갈 일이 있는데 쉬는 창에 한 줄을 보냄.

왜: 코디네이터는 사용자 글·Slack 답·작업자 알림이 있어야 움직임. 알림을 놓치거나 '다음에는 …하겠습니다'로 끝내면 아무도 깨우지 않음
(11-25: 기능 21개 중 14개가 이렇게 멈춤). stall_watch 는 워커만 봄.
깨우지 않는 경우: 세션이 작업 중·백그라운드 명령 실행 중, 살아 있는 작업자 있음, 답을 기다리는 결정 카드·전송 대기 결정 있음, 검수·병합 대기, 창 없음, 하루 넘게 쉼.
하루 넘게 쉰 창·세션 없는 창은 감시에서 빼지 않고 '유기'로 판정해 현황 문서 빨강 칸에 올림(abandoned, 12-16 항목 780). 깨우거나 닫지는 않음.
같은 기능 창이 둘 이상이면 깨우지 않고 경고만 올림(터미널 출력 시각으로는 맡은 창을 못 고름).
한 번 쉴 때마다 WAKE_MAX 회까지 깨우고, 그래도 멈추면 기능 스레드에 경고 1건을 올린 뒤 그 쉼이 끝날 때까지 조용함. 쉼이 끝났는지는 깨움 줄이 아닌 새 입력으로 판정.
쉰 시각은 세션 기록의 대화 시각으로 봄. 터미널 lastOutputAt 은 화면 갱신만으로 바뀌어 못 씀(5시간 쉰 창이 5분 전으로 나옴).
깨움 줄은 board_said 가 사용자 글로 세지 않음(WAKE_HEAD). 승인·병합·PR 은 이 줄로 풀리지 않음.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import board_cards  # noqa: E402  (bd 위치 찾기 재사용. 수신기의 짧은 PATH 에는 bd 가 없음)
import card_actions  # noqa: E402
import restart_watch as rw  # noqa: E402  (상태 파일 저장 재사용)
import stall_watch as sw  # noqa: E402  (워커 목록·조용한 시간 재사용)
import work_remind  # noqa: E402  (작업판 lib 위치 재사용)

flow = work_remind.flow_lib()
import board_said  # noqa: E402  (flow_lib 가 작업판 lib 경로를 넣음)

DIR = card_actions.DIR
STATE, LOCK = os.path.join(DIR, "coord-watch.json"), os.path.join(DIR, ".coord-watch.lock")
EPICS = os.path.join(DIR, "coord-watch-epics.json")  # 마지막으로 성공한 기능 카드 조회
REPORT = os.environ.get("LRM_HUB_REPORT") or os.path.join(DIR, "hub_report.py")
REPORT_TIMEOUT_S = 30
WAIT_MAX_S = 3 * 86400  # 답·만료 여부를 여기서 못 보므로 결정 대기 인정은 이 시간까지(주말 포함)
WAIT_SLACK_S = 300  # 마지막 대화 직전·직후에 올린 결정 보고는 오너 답 대기로 봄
OPEN_STAGES = ("understand", "design", "build", "verify")  # 접수(사용자 답 대기)와 검수·반영(카드가 닫힘)은 사용자 차례
WORKING = ("busy", "shell")  # 세션 등록부의 상태. shell 은 백그라운드 명령 실행 중
TAIL_BYTES = 400_000  # 세션 기록 끝에서 읽는 양. 긴 기록도 마지막 대화만 있으면 됨
WAKE_TEXT = ("코디네이터 이어가기: {mins}분째 멈춰 있음. ~/orca/board/bin/board-stage {epic} 로 다음 할 일을 보고 이어서 진행. 이 줄은 승인이 아님. "
             "사용자 답이 필요하면 창에만 두지 말고 hub_report.py decide 카드로 올리고, 검수·작업 창을 기다리면 그 창 화면에서 실제로 시작됐는지 확인. 외부 일을 기다리면 무엇인지 epic 코멘트에 남길 것")
WARN_TEXT = "코디네이터 멈춤: {name}\n- 무엇: {what}\n- 조치: 그 기능 창을 열어 이어서 진행하거나 닫기"
ABANDONED = "유기"
WARN_STUCK, WARN_DUP = "{n}번 깨웠지만 {mins}분째 진행이 없음", "같은 기능 창이 {n}개라 어느 창을 깨울지 모름. {mins}분째 멈춤"


@dataclass(frozen=True)
class Limits:
    """감시 기준 한 곳 모음. 환경 변수로만 바꿈"""
    idle_min: float = 20.0  # 이 시간(분) 넘게 대화가 없으면 멈춤
    gap_min: float = 20.0  # 깨움 사이 최소 간격
    max_age_min: float = 1440.0  # 이보다 오래 쉬면 깨우지 않고 유기로 표시
    wake_max: int = 2
    per_run: int = 3  # 한 번에 깨우는 창 수. 한꺼번에 깨어나 한도를 쓰는 것을 막음
    quiet: tuple = ()

    @classmethod
    def from_env(cls) -> "Limits":
        def num(name, default):
            try:
                v = float(os.environ.get(name, ""))
                return v if v > 0 else default
            except ValueError:
                return default
        return cls(num("LRM_COORD_IDLE_MIN", cls.idle_min), num("LRM_COORD_GAP_MIN", cls.gap_min), num("LRM_COORD_MAX_AGE_MIN", cls.max_age_min),
                   int(num("LRM_COORD_WAKE_MAX", cls.wake_max)), int(num("LRM_COORD_PER_RUN", cls.per_run)),
                   sw.quiet_hours(os.environ.get("LRM_COORD_QUIET", sw.QUIET_DEFAULT)))


@dataclass
class Seen:
    """한 작업 공간의 세션들. last 마지막 대화 시각, said 깨움 줄이 아닌 마지막 입력 시각, working 작업 중인 세션이 있음"""
    last: float = 0.0
    said: float = 0.0
    working: bool = False
    alive: int = 0  # 이 작업 공간의 살아 있는 세션 수(대화 기록 해석과 무관)


# ── 판정 (부수효과 없음) ──
def same_pause(rec: dict, seen: Seen) -> bool:
    """마지막 깨움 뒤 새 입력이 없었나. 입력 시각끼리 견주지 않음: 기록 끝부분만 읽어 옛 입력이 창 밖으로 밀리면 값이 바뀜"""
    return seen.said <= rec.get("at", 0)


def judge(e: dict, seen: Seen, waiting: bool, worker: bool, rec: dict, limits: Limits, now: float) -> tuple:
    """(할 일, 이유). 할 일: wake | warn | skip"""
    labels = e.get("labels") or []
    if e.get("status") == "closed" or not any(f"stage:{s}" in labels for s in OPEN_STAGES):
        return "skip", "사용자 차례 단계"
    if seen.working:
        return "skip", "작업 중"
    if not seen.last:
        return "skip", "대화 기록 없음"
    idle = (now - seen.last) / 60
    if idle < limits.idle_min:
        return "skip", "방금 대화함"
    if idle > limits.max_age_min:
        return "skip", ABANDONED
    if waiting:
        return "skip", "사용자 답 대기"
    if worker:
        return "skip", "작업자 진행 중"
    same = same_pause(rec, seen)
    n = rec.get("wakes", 0) if same else 0
    if n >= limits.wake_max:
        return ("skip", "이미 경고함") if rec.get("warned") else ("warn", f"{n}번 깨웠지만 멈춤")
    if same and now - rec.get("at", 0) < limits.gap_min * 60:
        return "skip", "깨운 지 얼마 안 됨"
    return "wake", f"{int(idle)}분째 멈춤"


# ── 원료 ──
def last_talk(path: str) -> tuple:
    """(마지막 대화 시각, 깨움 줄이 아닌 마지막 입력 시각). 압축 요약·시스템 줄은 대화로 안 셈"""
    last = said = 0.0
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("isMeta") or r.get("isSidechain") or r.get("type") not in ("user", "assistant"):
            continue
        at, body = board_said.stamp(r.get("timestamp")), (r.get("message") or {}).get("content")
        text = body if isinstance(body, str) else " ".join(str(b.get("text") or "") for b in body or [] if isinstance(b, dict))
        if text.startswith(board_said.NOISE_HEADS) and not text.startswith("<task-notification>"):
            continue
        last = max(last, at)
        # 자기 백그라운드 명령의 끝 알림은 새 입력이 아님: 세면 깨울 때마다 쉼이 새로 시작돼 끝없이 깨움
        if r["type"] == "user" and text.strip() and not text.startswith((board_said.COORD_WAKE_HEAD, "<task-notification>")):
            said = max(said, at)
    return last, said


def _pid_alive(name: str) -> int:
    try:
        os.kill(int(name), 0)
        return 1
    except (ValueError, OSError):
        return 0


def live_status(strict: bool = False, cwds: "dict | None" = None) -> dict:
    """{세션 id: 상태} 살아 있는 세션만. 등록부를 못 읽으면 빈 dict.
    strict 면 등록부 파일이 없거나 깨진 파일이 있을 때 RuntimeError(유기 판정을 하지 않게)"""
    out, files, broken = {}, 0, 0
    for d in board_said.config_dirs():
        for p in glob.glob(os.path.join(glob.escape(d), "sessions", "*.json")):
            files += 1
            try:
                with open(p, encoding="utf-8") as f:
                    s = json.load(f)
                pid, sid = int(s["pid"]), s["sessionId"]
            except FileNotFoundError:
                continue  # 목록 뒤 세션이 끝나 파일이 지워짐
            except (OSError, ValueError, KeyError, TypeError):
                broken += _pid_alive(os.path.basename(p)[:-len(".json")])  # 깨진 파일은 이름의 pid 가 살아 있을 때만 셈
                continue
            try:
                os.kill(pid, 0)
            except OSError:
                continue  # 없는 pid, 또는 다른 사용자가 재사용한 pid(세션은 모두 같은 사용자)
            out[sid] = s.get("status")
            if cwds is not None and s.get("cwd"):
                cwds[sid] = os.path.realpath(s["cwd"])
    if strict and (not files or broken):
        raise RuntimeError(f"세션 등록부 못 읽음(파일 {files}개 중 깨짐 {broken}개)")
    return out


def seen_of(ws: str, status: dict) -> Seen:
    out = Seen()
    for p in board_said.transcripts(ws):
        sid = os.path.basename(p)[:-len(".jsonl")]
        if sid not in status:
            continue
        out.alive += 1
        out.working = out.working or status[sid] in WORKING
        try:
            last, said = last_talk(p)
        except OSError:
            continue
        out.last, out.said = max(out.last, last), max(out.said, said)
    return out


def waiting_hubs(now: float) -> set:
    """한 시간 안에 결정 보고를 올린 허브 이름·기능 카드 id(답은 Orca 항목에서 기다림, 12-09)"""
    reports = flow.read_jsonl(os.environ.get("LRM_REPORT_OUTBOX") or os.path.join(DIR, flow.OUTBOX_NAME))
    out = set()
    for r in reports:
        if r.get("decision_id") and isinstance(r.get("at"), (int, float)) and now - r["at"] < 3600:
            out |= {r.get("hub"), r.get("card")}
    return {x for x in out if x}


def last_decisions() -> dict:
    """허브 이름·기능 카드 id → 마지막 결정 보고 시각"""
    out = {}
    for r in flow.read_jsonl(os.environ.get("LRM_REPORT_OUTBOX") or os.path.join(DIR, flow.OUTBOX_NAME)):
        if r.get("decision_id") and isinstance(r.get("at"), (int, float)):
            for k in (r.get("hub"), r.get("card")):
                if k:
                    out[k] = max(out.get(k, 0), r["at"])
    return out


def open_epics(limits: Limits, now: float, save: bool) -> list:
    """열린 기능 카드. 작업판이 느려 조회가 실패하면 마지막 성공 조회를 씀(부하가 높을 때 조회 1번이 30초를 넘김).
    쓰는 나이는 멈춤 기준의 절반까지: 그 사이 단계를 옮긴 코디네이터는 방금 대화한 것이라 잘못 깨우지 않음"""
    try:
        rows = [c for c in board_cards.bd_json("list", "-t", "epic", "--limit", "0") or []
                if isinstance(c, dict) and flow.FLOW_LABEL in (c.get("labels") or [])]
    except board_cards.Fail:
        old = rw.load_state_at(EPICS)
        if now - old.get("at", 0) > limits.idle_min * 60 / 2:
            raise
        return old["rows"]
    if save:
        rw.save_state_at(EPICS, {"at": now, "rows": rows})
    return rows


def busy_hubs(now: float) -> "set | None":
    """살아 있는 작업자를 둔 허브 이름. 조회 실패는 None(모르면 깨우지 않음)"""
    rows = sw.list_workers("active", 5)
    if rows is None:
        return None
    silent = sw.Limits.from_env().silence_min * 60
    out = set()
    tasks = {}
    for w in rows:
        at = ((w.get("projection") or {}).get("evidence") or {}).get("lastObservedAt")
        if w.get("workerState") != "ready" or not isinstance(at, (int, float)) or now - at / 1000 > silent:
            continue
        run = w.get("runId")
        if run not in tasks:
            tasks[run] = sw.run_tasks(run) or {}
        t = tasks[run].get(w.get("taskId"))
        if t and t["slug"]:
            out.add(t["slug"])
    return out


def coordinators(now: "float | None" = None, limits: "Limits | None" = None) -> list:
    """진행 단계 기능 코디네이터 [{epic, hub, work, mins, why}]. work = 순위 판정용 이름(제목·브랜치 label). why 가 있으면 유기. 읽기 전용"""
    now = time.time() if now is None else now
    limits = limits or Limits.from_env()
    cwds = {}
    status, out = live_status(strict=True, cwds=cwds), []
    alive_ws = set(cwds.values())
    asked = last_decisions()  # busy None(작업자 목록 모름) 회차는 하루 넘게 쉰 창의 유기 판정을 보류
    try:
        busy = busy_hubs(now)
    except Exception:  # noqa: BLE001 — 작업자 목록을 못 읽으면 None(모름)
        busy = None
    for e in open_epics(limits, now, False):
        labels = e.get("labels") or []
        if e.get("status") == "closed" or not any(f"stage:{s}" in labels for s in OPEN_STAGES):
            continue
        ws = os.path.expanduser(flow.coordinator_ws(e))
        seen = seen_of(ws, status) if ws and os.path.isdir(ws) else Seen()
        if not seen.alive and ws and os.path.realpath(ws) in alive_ws:
            seen.alive = 1  # 대화 기록 파일이 아직 없는 새 세션
        mins = int((now - seen.last) // 60) if seen.last else 0
        why = ""
        if seen.working or (seen.alive and not seen.last):
            pass  # 산 세션인데 대화 기록을 못 읽은 창은 판정 보류
        elif not seen.alive:
            why = "살아 있는 세션 없음"
        elif mins > limits.max_age_min and not (busy is None or flow.feature_hub(e) in busy or (
                max(asked.get(flow.feature_hub(e), 0), asked.get(e["id"], 0)) >= seen.last - WAIT_SLACK_S and now - seen.last < WAIT_MAX_S)):
            why = f"{time.strftime('%m-%d %H:%M', time.localtime(seen.last))}부터 멈춤"  # 경과 시간은 매시간 현황 문서 해시를 바꿈
        work = " ".join([e.get("title") or ""] + [lb for lb in labels if lb.startswith("branch:")])
        out.append({"epic": e["id"], "hub": flow.feature_hub(e), "work": work, "mins": mins, "why": why})
    return out


def abandoned(now: "float | None" = None, limits: "Limits | None" = None) -> list:
    """하루 넘게 쉼 또는 살아 있는 세션 없음"""
    return [r for r in coordinators(now, limits) if r["why"]]


# ── 실행 ──
def warn(e: dict, ws: str, what: str) -> bool:
    cmd = [sys.executable, REPORT, "add", "--hub", flow.feature_hub(e), "--task", "없음", "--kind", "warn", "--card", e["id"], "--ws", ws,
           "--text", WARN_TEXT.format(name=flow.feature_name(e), what=what)]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=REPORT_TIMEOUT_S, stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def check(limits: Limits, dry: bool, now: "float | None" = None) -> tuple:
    with card_actions.flock(LOCK, wait=False) as got:
        return _check(limits, dry, time.time() if now is None else now) if got else (0, {"status": "busy", "rows": []})


def _check(limits: Limits, dry: bool, now: float) -> tuple:
    if sw.is_quiet(limits.quiet, now) and not dry:
        return 0, {"status": "quiet", "rows": []}
    try:
        epics = open_epics(limits, now, not dry)
        workers = busy_hubs(now)
    except (board_cards.Fail, OSError, ValueError) as err:
        return 1, {"status": f"unavailable {str(err)[:80]}", "rows": []}
    if workers is None:
        return 1, {"status": "unavailable worker-list", "rows": []}
    waiting, status, st = waiting_hubs(now), live_status(), rw.load_state_at(STATE)
    rows, sent = [], 0
    for e in epics:
        ws, hub = os.path.expanduser(flow.coordinator_ws(e)), flow.feature_hub(e)
        if not ws or not os.path.isdir(ws):
            continue
        seen, rec = seen_of(ws, status), st.get(e["id"]) or {}
        act, why = judge(e, seen, e["id"] in waiting or hub in waiting, hub in workers, rec, limits, now)
        if act == "wake" and sent >= limits.per_run:
            act, why = "skip", "이번 회차 상한"
        rows.append({"epic": e["id"], "hub": hub, "act": act, "why": why, "mins": max(0, int((now - seen.last) // 60)) if seen.last else 0})
        if act == "skip" or dry:
            sent += act == "wake"
            continue
        mins, terms = rows[-1]["mins"], card_actions.ws_terminals(ws, writable_only=True) if act == "wake" else []
        if terms and len(terms) > 1:
            rows[-1].update(act="warn", why="창이 여럿")
            # 깨움을 다 쓴 것으로 적어 같은 쉼에는 다시 알리지 않음
            rec = {"wakes": limits.wake_max, "at": now, "warned": warn(e, ws, WARN_DUP.format(n=len(terms), mins=mins))}
        elif act == "warn":
            rec["warned"] = warn(e, ws, WARN_STUCK.format(n=rec.get("wakes", 0), mins=mins))
        else:
            res = card_actions.deliver_ws(ws, WAKE_TEXT.format(mins=mins, epic=e["id"]))
            rows[-1]["sent"] = res[0]
            sent += 1
            if res[0] not in (card_actions.SENT, card_actions.UNKNOWN):  # 막힘·창 없음은 횟수에 넣지 않고 다음 회차에 다시
                continue
            rec = {"wakes": (rec.get("wakes", 0) if same_pause(rec, seen) else 0) + 1, "at": now}
        st[e["id"]] = rec
        rw.save_state_at(STATE, st)
    return 0, {"status": "ok", "rows": rows}


# ── 아침 점검 ──
# 기다림 장치: 턴을 끝내도 나중에 창을 깨우는 것. 하나라도 있으면 '기다리는 중'으로 봄(LRM-1069: "CI 나오면 확인" 뒤 2일 멈춤)
WAKER_MARKS = ("automations watch-pr", "automations create", "--once", "ScheduleWakeup", "CronCreate", "hub_wait")
MORNING_TEXT = ("코디네이터 이어가기(아침 점검): {mins}분째 멈춰 있고 깨울 장치가 없음. ~/orca/board/bin/board-stage {epic} 로 다음 할 일을 보고 이어서 진행. "
                "기다려야 하면 orca automations watch-pr·--once 대기·리마인더 중 하나를 만들고 그 id 를 보고에 남길 것. 이 줄은 승인이 아님")


def waker_in(path: str) -> bool:
    """세션 기록 끝의 마지막 사람 입력 뒤 도구 호출에 기다림 장치 표시가 있나"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    hit = False
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        body = (r.get("message") or {}).get("content")
        if r.get("type") == "user" and isinstance(body, str) and body.strip():
            hit = False  # 새 지시 뒤에는 다시 셈
        if r.get("type") == "assistant" and isinstance(body, list):
            calls = json.dumps([b for b in body if isinstance(b, dict) and b.get("type") == "tool_use"], ensure_ascii=False)
            hit = hit or any(m in calls for m in WAKER_MARKS)
    return hit


def automation_keys() -> "list | None":
    """예약 자동화의 이름·지시 글. 조회 실패는 None"""
    res = card_actions.orca_json(["automations", "list", "--json"])
    if not isinstance(res, dict) or not isinstance(res.get("automations"), list):
        return None
    return [f"{a.get('name') or ''} {a.get('prompt') or ''}" for a in res["automations"] if isinstance(a, dict) and a.get("enabled", True) is not False]


def has_waker(e: dict, ws: str, seen: Seen, autos: list, status: dict) -> bool:
    if seen.working:
        return True
    keys = [k for k in (e.get("id"), flow.feature_hub(e), (e.get("title") or "").partition("]")[0].lstrip("[")) if k]
    if any(k in a for a in autos for k in keys):
        return True
    for p in board_said.transcripts(ws):
        if os.path.basename(p)[:-len(".jsonl")] in status:
            try:
                if waker_in(p):
                    return True
            except OSError:
                continue
    return False


def morning(min_idle: float, dry: bool, now: "float | None" = None) -> tuple:
    """열린 기능 코디네이터 중 min_idle 분 넘게 쉬고 깨울 장치가 없는 것을 목록화하고 재개 줄을 보냄. 판정 기준 max_age 없음(오래 쉰 것이 대상)"""
    now = time.time() if now is None else now
    try:
        epics = open_epics(Limits.from_env(), now, False)
    except (board_cards.Fail, OSError, ValueError) as err:
        return 1, {"status": f"unavailable {str(err)[:80]}", "rows": []}
    autos = automation_keys()
    if autos is None:
        return 1, {"status": "unavailable automations", "rows": []}
    status, rows = live_status(), []
    for e in epics:
        labels = e.get("labels") or []
        if e.get("status") == "closed" or not any(f"stage:{s}" in labels for s in OPEN_STAGES):
            continue
        ws = os.path.expanduser(flow.coordinator_ws(e))
        if not ws or not os.path.isdir(ws):
            continue
        seen = seen_of(ws, status)
        if not seen.last or (now - seen.last) / 60 < min_idle or has_waker(e, ws, seen, autos, status):
            continue
        mins = int((now - seen.last) // 60)
        row = {"epic": e["id"], "hub": flow.feature_hub(e), "mins": mins, "terminal": "", "sent": ""}
        rows.append(row)
        terms = card_actions.ws_terminals(ws, writable_only=True) or []
        if not terms:
            row["sent"] = "창 없음"
            continue
        handle = card_actions.pick_latest(terms)["handle"]  # 전체 핸들로 보냄(앞부분 id 는 다른 창과 겹칠 수 있음)
        row["terminal"] = handle
        if dry:
            row["sent"] = "dry-run"
            continue
        row["sent"] = card_actions.deliver_ws(ws, MORNING_TEXT.format(mins=mins, epic=e["id"]), only={handle})[0]
    return 0, {"status": "ok", "rows": rows}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="coord_watch.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="종료 코드: 0 정상, 1 작업판·작업자 조회 실패, 2 인자 오류\n예: coord_watch.py check --dry-run   # 보내지 않고 판정만 출력")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{check,morning}")
    c = sub.add_parser("check", help="멈춘 코디네이터를 찾아 깨움")
    c.add_argument("--dry-run", action="store_true", help="보내지 않고 판정만 출력(조용한 시간도 무시)")
    c.add_argument("--json", action="store_true", help="결과를 JSON 으로")
    m = sub.add_parser("morning", help="깨울 장치 없이 오래 쉰 기능 코디네이터를 목록화하고 재개 줄을 보냄")
    m.add_argument("--min-idle", type=float, default=120.0, help="이 시간(분) 이상 쉰 창만(기본 120)")
    m.add_argument("--dry-run", action="store_true", help="보내지 않고 목록만")
    m.add_argument("--json", action="store_true", help="결과를 JSON 으로")
    a = p.parse_args(argv)
    if a.cmd == "morning":
        rc, res = morning(a.min_idle, a.dry_run)
        if a.json:
            print(json.dumps(res, ensure_ascii=False))
            return rc
        print(f"coord_watch morning: {res['status']} 대상 {len(res['rows'])}")
        for r in res["rows"]:
            print(f"  {r['hub']:38}{r['mins']:>6}분  {r['terminal'] or '-'}  {r['sent']}")
        return rc
    rc, res = check(Limits.from_env(), a.dry_run)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
        return rc
    acts = [r for r in res["rows"] if r["act"] != "skip"]
    print(f"coord_watch: {res['status']} 깨움 {sum(r['act'] == 'wake' for r in acts)} 경고 {sum(r['act'] == 'warn' for r in acts)}")
    for r in res["rows"] if a.dry_run else acts:
        print(f"  {r['act']:5}{r['hub']:38}{r['mins']:>5}분  {r['why']}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
