#!/usr/bin/env python3
"""옆 패널 자동 칸 수집기. 진입은 panel_collect.sh.

읽기 전용 원료(orca terminal list·worker-list·task-list, Slack 기록 파일, slack-push.log, gh)를 모아
panel-auto.json 을 원자 교체로 씀. 진행 스냅샷(progress.json, progress_collect.py)도 같은 회차에 갱신함(진행 칸 원료). 작업판(bd)이 결정·할 일·승인·헤드라인의 정본(11-16, 손 칸 panel.json 폐지).
화면(preview)·메시지 본문·토큰은 파일·로그에 남기지 않음. slack-bot.env·main.env 는 읽지 않음(Slack API 호출 없음).
"""
from __future__ import annotations
import sys

if sys.version_info < (3, 10):  # 하위 모듈이 3.10 문법(X | None)을 씀. launchd 가 시스템 python(3.9)을 잡으면 TypeError 로 조용히 실패하므로 원인·조치를 냄
    print(f"ERROR: Python 3.10 이상 필요(현재 {sys.version_info.major}.{sys.version_info.minor}). plist 의 LRM_PYTHON3·python 경로를 3.10 이상 절대 경로로 바꾸고 install.sh 를 다시 실행", file=sys.stderr)
    sys.exit(2)

import calendar
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time

sys.dont_write_bytecode = True
SELF_DIR = os.path.dirname(os.path.abspath(__file__))
DIR = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
OUT = os.path.join(DIR, "panel-auto.json")
LOCK = os.path.join(DIR, ".panel-collect.lock")
LOG = os.path.join(DIR, "panel-collect.log")
GH_STAMP = os.path.join(DIR, ".panel-gh.stamp")
DU_STAMP = os.path.join(DIR, ".panel-du.stamp")
CONF = os.path.join(DIR, "panel.env")
SENT, INBOX, DONE = (os.path.join(DIR, n) for n in ("slack-sent.jsonl", "slack-inbox.jsonl", "slack-done.txt"))
PUSH_LOG = os.path.join(DIR, "slack-push.log")

VERSION = 1
LOCK_STALE = 600                 # 10분 넘은 잠금은 죽은 실행의 잔재로 보고 회수(주기 90초의 6배 이상)
LOCK_BEAT, LOCK_BEAT_MAX = 60, 1800  # 실행 중 잠금 시각 갱신 간격·상한(초). 상한을 넘긴 실행은 갱신을 멈춰 회수될 수 있게 함
ORCA_TIMEOUT, GH_TIMEOUT = 15, 20
GH_PR_LIMIT = 100                # gh pr list --limit. 이만큼 나오면 더 있을 수 있음(capped)
TITLE_MAX = 40                   # 패널에 싣는 제목 길이. 우리가 보낸 카드·작업 제목이며 사용자 원문 아님
PUSH_LINES, PUSH_TAIL = 5, 64 * 1024
RECENT_RUNS = 3                  # 최근 기록 제목을 얻으려고 task-list 를 부르는 Run 수 상한
# 번호 카드(slack_notify.sh --options) 답. slack_pending.sh 의 card_state 와 같은 규칙(시험이 대조)
DECISION_ID_RE = re.compile(r"D-[0-9A-Za-z]{1,16}", re.ASCII)
ANSWER_ACTIONS = ("pick", "approve", "hold")
LOG_MAX = 1 << 20
CONF_KEYS = ("PANEL_GH_REPOS", "PANEL_GH_INTERVAL", "PANEL_HUB_ROOT", "PANEL_RECENT", "PANEL_DISK_MIN_GB", "PANEL_WS_DIR",
             "PANEL_DU_INTERVAL", "PANEL_DU_TIMEOUT")
# 쉬는 자원 칸. 목록·숫자만 만들고 정리(삭제·종료)는 사람이 함
IDLE_LIST_MAX = 20
ENDED = ("succeeded", "failed", "stopped", "abandoned")
LEFT_TERMINAL = frozenset({"active", "retained", "reclaimable", "release_pending", "release_unknown"})  # 종료 뒤에도 터미널이 남은 상태
GIT_TIMEOUT, DF_TIMEOUT = 5, 10
LIST_LIMIT = "1000"              # terminal·worktree list 기본 개수에서 잘림(실측 워크스페이스 226개)
# worker-list 는 한 쪽 최대 100건, 최신이 앞(실측 2034건). nextCursor 로 끝까지 넘기되 쪽 수·시간에 상한(실측 21쪽 4.4초)
WORKER_PAGE, WORKER_PAGES_MAX, WORKER_BUDGET = "100", 60, 40
# 지금 도는 워커·최근 끝난 워커(AI 진행 칸). 시작·종료 시각·모델은 worker-show 에만 있어 부르는 수에 상한(실측 1회 0.15초)
AGENT_WINDOW_MIN = 60            # 끝난 워커를 이 분까지 실음
AGENT_SHOW_MAX = 12              # 회차당 worker-show 상한. 넘으면 시각·모델만 비움(줄은 남김)
AGENT_SCAN_ROWS = 40             # 해제 시각이 없는 종료 행은 최신 이만큼만 worker-show 로 종료 시각 확인(옛 retained 행 수백 건 방지)
AGENT_LIST_MAX = 20

# 허브 화면 분류. preview 는 Orca 가 주는 화면 끝 300자 안팎이라 위쪽 질문은 못 봄
SCREEN_TAIL = 8
BUSY_MARK = "esc to interrupt"
# Claude Code 작업 표시 줄 = 회전 기호 + 영어 동사 + '…'(예: ✻ Thinking…, ✻ Compacting conversation…).
# 끝난 턴 요약 줄(✻ Worked for 3m)은 '…' 가 없고, 글머리 '· 설치 정리 중…' 은 영어 동사가 아니라 제외
SPIN_RE = re.compile(r"^[·✢✳✶✻✽] [A-Z][a-z]+(?: [a-z]+)?…")
QUIET_IDLE_MIN = 2               # 작업 표식·입력 칸이 안 보여도 이만큼 출력이 없으면 입력 대기로 봄(preview 가 입력 칸을 자르는 경우가 많음)
# patrol.sh 의 막힘 키워드. 'allow'·'승인' 은 평범한 출력에도 나와 오탐이 잦음 → 화면이 작업 중·입력 대기로 판별되지 않을 때만 씀
PATROL_KEYS = ("do you want", "allow", "승인", "(y/n)", "❯ 1.")
# 허브가 사용자 결정을 허브 창에 텍스트로 묻는 말버릇('이 창에서 확인/답'). 결정은 Slack 카드로 가야 사용자가 봄(11-13 D-CFGAPPLY).
# 화면 끝(preview)만 보므로 놓칠 수 있음. 화면 내용은 저장하지 않고 허브별 참/거짓만 남김
ASK_HERE_RE = re.compile(r"이 (?:창|터미널)(?:에서|에)\s*(?:확인|답|응답|승인)|(?:확인|답|응답)(?:해|을|를)?\s*이 (?:창|터미널)에")
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
PUSH_RE = re.compile(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d):\d\d push ([a-z_]+)\b(.*)$")
REASON_RE = re.compile(r"\breason=([a-z_]+)")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
CI_FAIL = frozenset({"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"})

try:  # 입력 칸·대화상자 판별은 slack_push.py 의 것을 그대로 씀(같은 화면 규칙 한 곳). 없으면 대기 판별만 포기
    sys.path.insert(0, SELF_DIR)
    from slack_push import screen_state  # noqa: E402
except Exception:  # noqa: BLE001 — 가져오기 실패가 수집 전체를 막지 않게 함
    screen_state = None
import answer_store  # noqa: E402  다시 올린 결정의 답 판정
import pending_judge  # noqa: E402  대기 목록 대상 판정(재알림과 같은 한 곳)


class SourceError(Exception):
    """원료 하나의 실패. code 는 오류 종류만(timeout·missing·exit·parse·io·auth)"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def usage():
    return "\n".join([
        "사용: panel_collect.sh --once | --print | --help",
        "  --once   1회 수집해 panel-auto.json 을 원자 교체(launchd 가 90초마다 호출)",
        "  --print  1회 수집해 표준출력으로만 냄. 파일·로그·gh 간격 표식은 쓰지 않음",
        "원료: orca terminal list(허브 상태 분류만 저장, 화면 본문 없음), slack-sent/inbox/done(결정 대기),",
        "      slack-push.log(최근 결과 코드), orca orchestration worker-list·task-list(최근 종료 작업 제목·상태·시각),",
        "      gh pr list(PANEL_GH_REPOS 가 있을 때만, PANEL_GH_INTERVAL 초마다),",
        "      orca orchestration worker-show·worktree list(지금 도는 워커·60분 안에 끝난 워커의 작업 공간·허브·모델·시각)",
        "설정: 환경 변수 또는 작업 폴더의 panel.env(KEY=값, 아래 키만 읽음. 양식 hubs/panel.env.example)",
        "  PANEL_GH_REPOS 공백·쉼표로 구분한 owner/repo 목록(비면 gh 건너뜀), PANEL_GH_INTERVAL gh 간격 초(기본 300, 60~86400)",
        "  PANEL_HUB_ROOT 허브 폴더 상위 경로(비면 폴더 이름 coord-* 만 봄), PANEL_RECENT 최근 기록 건수(기본 5, 1~20)",
        "  PANEL_DISK_MIN_GB 홈 볼륨 여유 경고 기준(기본 50), PANEL_WS_DIR 크기를 잴 워크스페이스 폴더(기본 ~/orca/workspaces),",
        "  PANEL_DU_INTERVAL 폴더 크기 측정 간격 초(기본 1800, 300~86400), PANEL_DU_TIMEOUT 측정 시간 상한 초(기본 120, 1~600)",
        "쉬는 자원(idle): 워커 상태별 건수·종료 뒤 남은 터미널(worker-list 전 쪽), 터미널 없는 워크스페이스(최대 20개), 디스크 여유.",
        "  목록만 만들고 정리하지 않음",
        "환경 변수: LRM_HUB_DIR 작업 폴더(기본 ~/.config/lrm-hubs), PANEL_ORCA·PANEL_GH·PANEL_GIT·PANEL_DF·PANEL_DU 실행 파일(시험용),",
        "  PANEL_WORKER_BUDGET worker-list 쪽 넘기기 시간 상한 초(시험용, 1~40, 기본 40)",
        "출력: 작업 폴더의 panel-auto.json. 원료마다 ok·err·at(마지막 성공)·tried·stale·value. 실패한 원료는 이전 값 유지 + stale:true",
        "로그: 작업 폴더의 panel-collect.log(원료별 결과 코드만)",
        "종료 코드: 0 정상(일부 원료 실패 포함, 잠금으로 건너뜀 포함), 2 인자·설정 오류",
    ])


# ---- 설정 -------------------------------------------------------------------------------------
def load_conf():
    """환경 변수가 우선. panel.env 는 정해진 키만 KEY=값 으로 읽고 실행하지 않음"""
    conf = {}
    try:
        with open(CONF, encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.strip().partition("=")
                if sep and k in CONF_KEYS:
                    conf[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    for k in CONF_KEYS:
        if k in os.environ:
            conf[k] = os.environ[k]
    return conf


def conf_int(conf, key, default, lo, hi):
    raw = (conf.get(key) or "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not lo <= int(raw) <= hi:
        raise ValueError(f"{key} 는 {lo}~{hi} 정수여야 함")
    return int(raw)


def gh_repos(conf):
    repos = [r for r in re.split(r"[\s,]+", conf.get("PANEL_GH_REPOS") or "") if r]
    bad = [r for r in repos if not REPO_RE.match(r)]
    if bad:
        raise ValueError(f"PANEL_GH_REPOS 형식 오류 {len(bad)}건(owner/repo 여야 함)")
    return repos


# ---- 외부 명령 --------------------------------------------------------------------------------
def run_json(argv, timeout):
    """명령 JSON 출력. 실패는 SourceError(종류만). 표준오류·출력 원문은 어디에도 남기지 않음"""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise SourceError("timeout")
    except OSError:
        raise SourceError("missing")
    if p.returncode != 0:
        low = (p.stderr or "").lower()
        raise SourceError("auth" if "auth login" in low or "not logged" in low or "authentication" in low else "exit")
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise SourceError("parse")


def orca(*args):
    d = run_json([os.environ.get("PANEL_ORCA", "orca"), *args, "--json"], ORCA_TIMEOUT)
    if not isinstance(d, dict) or not d.get("ok") or not isinstance(d.get("result"), dict):
        raise SourceError("exit")
    return d["result"]


class Fetch:
    """한 회차 안에서 같은 orca 조회는 한 번만(허브·쉬는 자원이 terminal list 를, 기록·쉬는 자원이 worker-list 를 같이 씀). 실패도 기억"""

    def __init__(self):
        self.memo = {}

    def __call__(self, *args):
        return self.once(args, lambda: orca(*args))

    def once(self, key, fn):
        """key 별 결과(또는 SourceError)를 회차 안에서 재사용"""
        if key not in self.memo:
            try:
                self.memo[key] = (True, fn())
            except SourceError as e:
                self.memo[key] = (False, e)
        ok, v = self.memo[key]
        if not ok:
            raise v
        return v


def run_text(argv, timeout):
    """명령 표준출력 문자열. 실패는 SourceError(종류만).
    시간 초과면 새 세션으로 띄운 프로세스 묶음 전체를 끝냄(du 같은 느린 명령과 그 자식이 남지 않게)"""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             text=True, start_new_session=True)
    except OSError:
        raise SourceError("missing")
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.stdout.close()  # 묶음 밖으로 빠진 손자가 출력 관을 쥐고 있어도 기다리지 않음
        p.wait()
        raise SourceError("timeout")
    if p.returncode != 0:
        raise SourceError("exit")
    return out


# ---- 원료: 허브 상태 ---------------------------------------------------------------------------
def classify(preview, quiet_min=None):
    """화면 끝으로 본 허브 상태: busy(작업 중) | approval(승인창) | idle(입력 대기) | unknown(확인불가).
    순서: 대화상자 → 작업 표식 → 빈 입력 칸 → patrol 키워드 → 출력 멈춤 시간"""
    lines = [ln for ln in ANSI_RE.sub("", str(preview or "")).replace("\r", "\n").split("\n") if ln.strip()]
    if not lines:
        return "unknown"
    tail_lines = lines[-SCREEN_TAIL:]
    tail = "\n".join(tail_lines).lower()
    st = screen_state(preview) if screen_state else None
    if st == "dialog":
        return "approval"
    if BUSY_MARK in tail or any(SPIN_RE.match(ln.strip()) for ln in tail_lines):
        return "busy"
    if st in ("idle", "draft"):
        return "idle"
    if any(k in tail for k in PATROL_KEYS):
        return "approval"
    # 입력 칸(❯)이 마지막 줄이고 번호 선택지(❯ 1.)가 아니면 입력 대기. 뒤에 'Crunched … done' 같은 상태 글이 붙어도 같음
    last = tail_lines[-1].strip()
    if last.startswith("❯") and not re.match(r"❯\s*\d+\.", last):
        return "idle"
    if quiet_min is not None and quiet_min >= QUIET_IDLE_MIN:
        return "idle"
    return "unknown"


def ask_here(preview):
    """허브 출력이 '이 창에서 확인/답' 류로 사용자에게 창에서 답하라고 하는지"""
    return bool(ASK_HERE_RE.search(ANSI_RE.sub("", str(preview or ""))))


def hub_state(t, quiet, get):
    """목록 미리보기로 못 정하면(TUI 는 실행 명령만 남기도 함, 11-11 실측) 렌더된 화면을 한 번 더 읽어 판정"""
    state = classify(t.get("preview"), quiet)
    if state != "unknown" or not t.get("handle"):
        return state
    try:
        tail = (get("terminal", "read", "--terminal", t["handle"], "--screen", "--limit", "40").get("terminal") or {}).get("tail") or []
    except SourceError:
        return state
    return classify("\n".join(str(x) for x in tail), quiet)


def hub_name(base, slugs=None):
    """옆 패널 허브 칸 이름(표시용). 작업 공간 수 키(workspace_counts)·상태 파일 이름과 같은 hubs.tsv slug"""
    import progress_collect  # 지연 가져오기(순환 방지)
    return progress_collect.hub_slug(base, slugs)


def terminal_list(get):
    return get("terminal", "list", "--limit", LIST_LIMIT)


def terminals(get):
    terms = terminal_list(get).get("terminals")
    if not isinstance(terms, list):
        raise SourceError("parse")
    return [t for t in terms if isinstance(t, dict)]


def terminals_truncated(get):
    """Orca 가 터미널 목록을 잘랐는지. 잘리면 허브가 빠지고 터미널 없는 워크스페이스가 과대 집계됨"""
    return bool(terminal_list(get).get("truncated"))


def collect_hubs(conf, now, get):
    """허브 식별은 patrol.sh 규칙: 작업 폴더 이름 coord-* + 에이전트 붙은 터미널(+ PANEL_HUB_ROOT 가 있으면 그 아래)"""
    terms = terminals(get)
    if not isinstance(terms, list):
        raise SourceError("parse")
    root = (conf.get("PANEL_HUB_ROOT") or "").rstrip("/")
    import progress_collect  # 지연 가져오기(순환 방지)
    slugs = progress_collect.load_slugs()
    rows = []
    for t in terms:
        if not isinstance(t, dict):
            continue
        path = str(t.get("worktreePath") or "")
        base = os.path.basename(path.rstrip("/"))
        if not base.startswith("coord-") or not t.get("agentIdentity"):
            continue
        if root and not path.startswith(root + "/"):
            continue
        last = t.get("lastOutputAt")
        quiet = int((now * 1000 - last) // 60000) if isinstance(last, (int, float)) and last > 0 else None
        # orphaned = 탭은 닫혔지만 세션은 살아 있음(11-11 실측: 재시작한 허브가 orphaned·connected 로 계속 출력). 연결 여부만 봄
        connected = bool(t.get("connected"))
        rows.append({
            "hub": base,
            "name": hub_name(base, slugs),
            "agent": str(t.get("agentIdentity"))[:20],
            "state": hub_state(t, quiet, get) if connected else "unknown",
            "quietMin": max(quiet, 0) if quiet is not None else None,
            "connected": connected,
            "askHere": ask_here(t.get("preview")),
        })
    # 같은 허브에 터미널이 여럿이면(재시작 뒤 옛 세션 남음) 연결된 것 → 최근 출력 순으로 하나만 남기고 dup 표시
    best = {}
    for r in rows:
        key = (r["connected"], -(r["quietMin"] if r["quietMin"] is not None else 1 << 30))
        cur = best.get(r["hub"])
        if cur is None or key > cur[0]:
            best[r["hub"]] = (key, r, (cur[2] + 1) if cur else 1)
        else:
            best[r["hub"]] = (cur[0], cur[1], cur[2] + 1)
    rows = []
    for _, r, n in best.values():
        r["dup"] = n > 1
        rows.append(r)
    rows.sort(key=lambda r: (r["name"], r["quietMin"] if r["quietMin"] is not None else 1 << 30))
    counts = {k: sum(1 for r in rows if r["state"] == k) for k in ("busy", "approval", "idle", "unknown")}
    return {"rows": rows, "counts": counts, "truncated": terminals_truncated(get)}


# ---- 원료: 결정 대기 ---------------------------------------------------------------------------
def jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d, dict):
                        out.append(d)
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError):
        raise SourceError("io")
    return out


def card_state(s, reactions):
    """번호 카드의 답 상태 closed|hold|conflict, 답이 없으면 None. 폴러가 해석한 답(pick·approve·hold)만 봄.
    답이 하나로 모이고 보류가 아닐 때만 닫힘. 범위 밖·이름 그대로 반응은 답이 아님"""
    did = s.get("decision_id")
    if not isinstance(did, str) or not DECISION_ID_RE.fullmatch(did):
        return None
    ans = [d for d in reactions if d.get("kind") == "decide" and d.get("decision_id") == did and d.get("action") in ANSWER_ACTIONS]
    keys = []
    for d in ans:
        n = d.get("pick")
        k = "hold" if d["action"] == "hold" else str(n) if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 4 else None
        if k and k not in keys:
            keys.append(k)
    if len(keys) > 1 or any(d.get("conflict") is True for d in ans):
        return "conflict"
    if not keys:
        return None
    return "hold" if keys == ["hold"] else "closed"


def collect_pending(now):
    """slack_pending.sh 와 같은 판정. 대상(무엇이 사람이 정할 결정인가)은 pending_judge 한 곳을 같이 씀: 선택지 단 결정 카드만, 자동 알림 제외.
    패널은 재알림이 아니라 현황이라 오래된 결정도 그대로 보임(나이는 ageMin 으로 표시).
    옛 카드는 반응이 하나라도 있으면 닫힘, 번호 카드는 card_state 가 closed 일 때만 닫힘(보류·충돌은 대기). slack-done.txt 는 둘 다 닫음.
    같은 제목은 한 건(번호 카드는 메시지마다 따로). 메인 형식(번호 카드 없음)이면 옛 규칙과 같은 결과"""
    sent, inbox = jsonl(SENT), jsonl(INBOX)
    here = os.path.dirname(os.path.realpath(__file__))
    rules = pending_judge.load_rules([DIR, here, os.path.join(here, "..")])
    reactions = {}
    for d in inbox:
        if d.get("type") == "reaction" and isinstance(d.get("parent_ts"), str):
            reactions.setdefault(d["parent_ts"], []).append(d)
    # 결정 번호가 손상·누락된 기록은 번호 카드로 안 보고 옛 경로(반응 하나로 닫힘, 제목만 표시). slack_pending.sh 와 같음
    cards = {s["ts"]: card_state(s, reactions.get(s["ts"], [])) for s in sent
             if isinstance(s.get("ts"), str) and s.get("form_kind") == "decide" and "options" in s
             and isinstance(s.get("decision_id"), str) and DECISION_ID_RE.fullmatch(s["decision_id"])}
    done = {t for t in reactions if t not in cards} | {t for t, st in cards.items() if st == "closed"}
    # 다시 올린 결정의 앞 카드: 뒤 카드에서 답했으면 닫힘. 판정은 answer_store 한 곳(확인 목록과 같은 기준)
    done |= {c["ts"] for c in answer_store.AnswerStore(DIR).cards() if c["by"] == answer_store.SUPERSEDED}
    try:
        with open(DONE, encoding="utf-8") as f:
            done |= set(f.read().split())
    except FileNotFoundError:
        pass
    except (OSError, UnicodeDecodeError):
        raise SourceError("io")
    items, seen = [], set()
    for s in sent:
        ts, title = s.get("ts"), str(s.get("title", ""))
        card = isinstance(ts, str) and ts in cards
        # 번호가 손상돼도 선택지 단 결정 카드면 목록 대상(제목만 표시)
        if not isinstance(ts, str) or not pending_judge.is_decision(s) or pending_judge.is_auto(s, rules) or ts in done:
            continue
        key = ("card", ts) if card else title
        if key in seen:
            continue
        seen.add(key)
        at = s.get("at")
        items.append({"title": title.split("\n")[0][:TITLE_MAX],
                      "ageMin": int((now - at) // 60) if isinstance(at, (int, float)) else None,
                      "ts": ts, "channel": s.get("channel") if isinstance(s.get("channel"), str) else None,  # 카드 Slack 링크용
                      "id": s["decision_id"] if card else None,
                      "state": cards[ts] if card else None})
    return {"count": len(items), "items": items}


# ---- 원료: 최근 기록 ---------------------------------------------------------------------------
def collect_push():
    """slack-push.log 끝 줄의 시각·결과 코드·사유 코드만"""
    try:
        with open(PUSH_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - PUSH_TAIL))
            text = f.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return {"lines": []}
    except OSError:
        raise SourceError("io")
    out = []
    for line in text.split("\n"):
        m = PUSH_RE.match(line.strip())
        if m:
            r = REASON_RE.search(m.group(4))
            out.append({"at": f"{m.group(1)[5:]} {m.group(2)}", "event": m.group(3), "reason": r.group(1) if r else None})
    return {"lines": out[-PUSH_LINES:]}


def utc_epoch(text):
    try:
        return calendar.timegm(time.strptime(str(text), "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return None


def worker_budget():
    """쪽 넘기기 시간 상한(초). PANEL_WORKER_BUDGET 은 시험용으로 줄이기만 함(1~40, 그 밖의 값은 40)"""
    raw = os.environ.get("PANEL_WORKER_BUDGET", "")
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= WORKER_BUDGET else WORKER_BUDGET


def worker_pages(get):
    """worker-list 전 쪽. 한 쪽은 최신 100건뿐이라 nextCursor 로 넘김. 쪽 수·시간 상한에 걸리면 거기까지만(complete:false).
    중간 쪽 실패는 원료 실패(부분 숫자를 맞는 값처럼 보이지 않게). 쪽 사이에 새 Dispatch 가 끼면 겹친 행은 dispatchId 로 한 번만"""
    def fetch():
        rows, seen, cursor, start, budget = [], set(), None, time.monotonic(), worker_budget()
        total = counts = None
        for n in range(WORKER_PAGES_MAX):
            res = get("orchestration", "worker-list", "--full", "--limit", WORKER_PAGE, *(("--cursor", cursor) if cursor else ()))
            ws, page = res.get("workers"), res.get("page")
            if not isinstance(ws, list):
                raise SourceError("parse")
            page = page if isinstance(page, dict) else {}
            if n == 0:
                total = page.get("total") if isinstance(page.get("total"), int) else None
                c = res.get("counts")
                counts = {str(k)[:24]: v for k, v in c.items() if isinstance(v, int)} if isinstance(c, dict) else None
            for w in ws:
                if not isinstance(w, dict):
                    continue
                key = w.get("dispatchId")
                if isinstance(key, str) and key:
                    if key in seen:
                        continue
                    seen.add(key)
                rows.append(w)
            cursor = page.get("nextCursor")
            if not page.get("hasMore") or not isinstance(cursor, str) or not cursor:
                return {"rows": rows, "complete": True, "pages": n + 1, "total": total, "counts": counts}
            if time.monotonic() - start > budget:
                break
        return {"rows": rows, "complete": False, "pages": n + 1, "total": total, "counts": counts}
    return get.once(("worker-pages",), fetch)


def workers_raw(get):
    return worker_pages(get)["rows"]


def task_titles(get, runs):
    """Run 별 작업 제목. 실패한 Run 은 제목만 빠짐(상태·시각은 유지)"""
    titles = {}
    for run in list(dict.fromkeys(r for r in runs if r))[:RECENT_RUNS]:
        try:
            for t in get("orchestration", "task-list", "--run", run).get("tasks") or []:
                if isinstance(t, dict) and t.get("id"):
                    titles[t["id"]] = str(t.get("title") or "").split("\n")[0][:TITLE_MAX]
        except SourceError:
            continue
    return titles


def collect_workers(conf, get):
    """최근 종료된 워커(완료 보고)의 작업 제목·상태·시각. worker-list 는 최신이 앞. 제목은 task-list 에서만 얻음"""
    limit = conf_int(conf, "PANEL_RECENT", 5, 1, 20)
    ws = workers_raw(get)
    live, recent = 0, []
    for w in ws:
        proj = w.get("projection") if isinstance(w.get("projection"), dict) else {}
        verdict = (proj.get("liveness") or {}).get("verdict") if isinstance(proj.get("liveness"), dict) else None
        if verdict == "live":
            live += 1
        state = str(w.get("workerState") or "")
        if state in ("succeeded", "failed", "stopped") and len(recent) < limit:
            res = w.get("resource") if isinstance(w.get("resource"), dict) else {}
            recent.append({"task": str(w.get("taskId") or ""), "run": str(w.get("runId") or ""),
                           "status": state, "at": utc_epoch(res.get("releaseCompletedAt"))})
    titles = task_titles(get, [r["run"] for r in recent])
    items = [{"title": titles.get(r["task"]), "status": r["status"], "at": r["at"]} for r in recent]
    return {"live": live, "recent": items}


def utc_any(text):
    """Orca 시각 문자열(UTC) → epoch 초. 'YYYY-MM-DD HH:MM:SS' 와 ISO 'YYYY-MM-DDTHH:MM:SS(.fff)Z' 둘 다. 못 읽으면 None"""
    t = str(text or "").strip()
    if not t:
        return None
    t = re.sub(r"\.\d+", "", t.replace("T", " ").rstrip("Z"))
    return utc_epoch(t)


def ws_path(w):
    """워커 행의 작업 공간 경로. worktreeId 는 '<저장소 id>::<경로>'"""
    res = w.get("resource") if isinstance(w.get("resource"), dict) else {}
    proj = w.get("projection") if isinstance(w.get("projection"), dict) else {}
    wid = res.get("worktreeId") or ((proj.get("workspace") or {}).get("id") if isinstance(proj.get("workspace"), dict) else None)
    return str(wid).split("::")[-1] if wid else ""


def collect_agents(get, now):
    """AI 진행 칸의 워커 줄: 지금 도는 워커(liveness live·아직 안 끝남)와 AGENT_WINDOW_MIN 분 안에 끝난 워커.
    작업 공간 표시 이름·허브는 worktree list, 시작·종료 시각·모델은 worker-show(상한 AGENT_SHOW_MAX). 조회 실패한 칸만 비움"""
    rows = workers_raw(get)
    wts = get("worktree", "list", "--limit", LIST_LIMIT).get("worktrees")
    if not isinstance(wts, list):
        raise SourceError("parse")
    by_path = {str(w.get("path") or ""): w for w in wts if isinstance(w, dict)}
    by_id = {str(w.get("id") or ""): w for w in wts if isinstance(w, dict)}
    import progress_collect  # 지연 가져오기(순환 방지)
    slugs = progress_collect.load_slugs()
    shown = [0]

    def show(d):
        """worker-show --full 결과(dict). 상한·실패면 빈 dict"""
        if not d or shown[0] >= AGENT_SHOW_MAX:
            return {}
        shown[0] += 1
        try:
            return get("orchestration", "worker-show", "--dispatch", d, "--full")
        except SourceError:
            return {}

    def place(w):
        path = ws_path(w)
        wt = by_path.get(path) or {}
        parent = by_id.get(str(wt.get("parentWorktreeId") or "")) or {}
        pbase = os.path.basename(str(parent.get("path") or "").rstrip("/"))
        hub = hub_name(pbase, slugs) if pbase.startswith("coord-") else (str(parent.get("displayName") or pbase) or None)
        return {"name": str(wt.get("displayName") or os.path.basename(path) or "?")[:TITLE_MAX], "hub": (hub or None) and hub[:24]}

    def launch(w, sh):
        proj = w.get("projection") if isinstance(w.get("projection"), dict) else {}
        prov = proj.get("provider") if isinstance(proj.get("provider"), dict) else {}
        eff = ((((sh.get("worker") or {}).get("startOptions") or {}).get("launch") or {}).get("effective") or {}) if isinstance(sh, dict) else {}
        eff = eff if isinstance(eff, dict) else {}
        agent, model = prov.get("id") or eff.get("agent"), prov.get("model") or eff.get("model")
        return {"agent": str(agent)[:16] if agent else None, "model": str(model)[:32] if model else None}

    def disp(sh):
        d = sh.get("dispatch") if isinstance(sh, dict) else None
        return d if isinstance(d, dict) else {}

    running, finished = [], []
    for w in rows:
        if not isinstance(w, dict):
            continue
        proj = w.get("projection") if isinstance(w.get("projection"), dict) else {}
        verdict = (proj.get("liveness") or {}).get("verdict") if isinstance(proj.get("liveness"), dict) else None
        if str(w.get("workerState") or "") not in ENDED and verdict == "live":
            running.append(w)
    run_items = []
    for w in running[:AGENT_LIST_MAX]:
        d = str(w.get("dispatchId") or "")
        sh = show(d)
        dd = disp(sh)
        start = utc_any(dd.get("dispatchedAt") or dd.get("createdAt") or (sh.get("worker") or {}).get("createdAt") if isinstance(sh, dict) else None)
        run_items.append({"dispatch": d[:24], **place(w), **launch(w, sh), "startedAt": start})
    cutoff = now - AGENT_WINDOW_MIN * 60
    for i, w in enumerate(rows):
        if not isinstance(w, dict) or str(w.get("workerState") or "") not in ENDED or len(finished) >= AGENT_LIST_MAX:
            continue
        res = w.get("resource") if isinstance(w.get("resource"), dict) else {}
        at = utc_epoch(res.get("releaseCompletedAt"))
        sh = {}
        if at is None:
            if i >= AGENT_SCAN_ROWS:
                continue
            sh = show(str(w.get("dispatchId") or ""))
            at = utc_any(disp(sh).get("completedAt"))
        if at is None or at < cutoff:
            continue
        if not sh:
            sh = show(str(w.get("dispatchId") or ""))
        finished.append({"dispatch": str(w.get("dispatchId") or "")[:24], **place(w), **launch(w, sh),
                         "status": str(w.get("workerState")), "finishedAt": at})
    finished.sort(key=lambda x: -x["finishedAt"])
    return {"running": run_items, "runningMore": max(0, len(running) - AGENT_LIST_MAX), "finished": finished,
            "windowMin": AGENT_WINDOW_MIN, "complete": worker_pages(get)["complete"]}


# ---- 원료: 쉬는 자원 --------------------------------------------------------------------------
def tilde(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def idle_workers(get):
    """워커 상태별 건수·종료 뒤 남은 터미널. 숫자는 worker-list 전 쪽 기준. terminalStates 는 Orca 가 준 터미널 상태별 총계(그대로)"""
    pages = worker_pages(get)
    ws = pages["rows"]
    counts = {"live": 0, **{k: 0 for k in ENDED}}
    left = []
    for w in ws:
        proj = w.get("projection") if isinstance(w.get("projection"), dict) else {}
        live = proj.get("liveness") if isinstance(proj.get("liveness"), dict) else {}
        if live.get("verdict") == "live":
            counts["live"] += 1
        state = str(w.get("workerState") or "")
        if state in ENDED:
            counts[state] += 1
            if str(w.get("terminalState") or "") in LEFT_TERMINAL:
                left.append(w)
    titles = task_titles(get, [str(w.get("runId") or "") for w in left[:IDLE_LIST_MAX]])
    items = [{"dispatch": str(w.get("dispatchId") or "")[:24], "title": titles.get(str(w.get("taskId") or "")),
              "status": str(w.get("workerState")), "terminal": str(w.get("terminalState"))} for w in left[:IDLE_LIST_MAX]]
    return {**counts, "leftover": len(left), "items": items, "more": max(0, len(left) - IDLE_LIST_MAX),
            "seen": len(ws), "total": pages["total"], "complete": pages["complete"], "terminalStates": pages["counts"]}


def merged(path, base):
    """브랜치 HEAD 가 기준 ref 에 들어갔는지. 기준이 없거나 git 이 답하지 못하면 None"""
    if not base:
        return None
    try:
        p = subprocess.run([os.environ.get("PANEL_GIT", "git"), "-C", path, "merge-base", "--is-ancestor", "HEAD", base],
                           capture_output=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return {0: True, 1: False}.get(p.returncode)


def last_active(w):
    """마지막 활동 시각(ms). 0·없음이면 만든 시각, 그것도 없으면 None"""
    for k in ("lastActivityAt", "createdAt"):
        v = w.get(k)
        if isinstance(v, (int, float)) and v > 0:
            return v
    return None


def idle_workspaces(get, now):
    """Orca 워크스페이스 중 열린 터미널이 0개인 것. 오래 쉰 것부터 최대 20개"""
    used = {str(t.get("worktreeId")) for t in terminals(get) if t.get("worktreeId")}
    res = get("worktree", "list", "--limit", LIST_LIMIT)
    rows = res.get("worktrees")
    if not isinstance(rows, list):
        raise SourceError("parse")
    rows = [w for w in rows if isinstance(w, dict) and not w.get("isMainWorktree")]
    quiet = [w for w in rows if str(w.get("id")) not in used]
    quiet.sort(key=lambda w: last_active(w) or float("inf"))  # 시각을 모르는 것은 뒤로
    items = []
    for w in quiet[:IDLE_LIST_MAX]:
        last = last_active(w)
        path = str(w.get("path") or "")
        items.append({
            "name": str(w.get("displayName") or os.path.basename(path))[:TITLE_MAX],
            "path": tilde(path),
            "branch": re.sub(r"^refs/heads/", "", str(w.get("branch") or ""))[:80],
            "ageDays": int((now * 1000 - last) // 86400000) if last is not None else None,
            "merged": merged(path, str(w.get("baseRef") or "")) if path else None,
        })
    return {"total": len(rows), "noTerminal": len(quiet), "items": items, "more": max(0, len(quiet) - IDLE_LIST_MAX),
            "truncated": bool(res.get("truncated")) or terminals_truncated(get)}


def idle_disk(conf):
    """홈 볼륨 여유. df -k 의 마지막 줄 4번째(가용 KB)·5번째(사용률) 칸"""
    min_gb = conf_int(conf, "PANEL_DISK_MIN_GB", 50, 1, 100000)
    lines = [ln for ln in run_text([os.environ.get("PANEL_DF", "df"), "-k", os.path.expanduser("~")], DF_TIMEOUT).splitlines() if ln.strip()]
    cols = lines[-1].split() if len(lines) >= 2 else []
    if len(cols) < 5 or not cols[3].isdigit() or not cols[4].rstrip("%").isdigit():
        raise SourceError("parse")
    free = round(int(cols[3]) / 1024 / 1024, 1)
    return {"freeGB": free, "usedPct": int(cols[4].rstrip("%")), "minGB": min_gb, "warn": free < min_gb}


def idle_wssize(conf, prev, now, mark):
    """워크스페이스 폴더 크기. du 는 느려 PANEL_DU_INTERVAL 마다만 재고 PANEL_DU_TIMEOUT 초에서 끊음.
    표식은 du 전에 갱신(시간 초과가 나도 다음 측정은 간격 뒤). 실패하면 직전 값 + err(timeout|exit|missing|parse), 간격 안이면 직전 값 그대로"""
    interval = conf_int(conf, "PANEL_DU_INTERVAL", 1800, 300, 86400)
    limit = conf_int(conf, "PANEL_DU_TIMEOUT", 120, 1, 600)
    folder = os.path.expanduser(conf.get("PANEL_WS_DIR") or "~/orca/workspaces")
    old = prev if isinstance(prev, dict) else {"gb": None, "at": None}
    old = {"err": None, **old, "dir": tilde(folder)}
    try:
        due = now - os.path.getmtime(DU_STAMP) >= interval
    except OSError:
        due = True
    if not due or not mark or not os.path.isdir(folder):
        return old
    touch(DU_STAMP)
    try:
        kb = run_text([os.environ.get("PANEL_DU", "du"), "-sk", folder], limit).split()[0]
        return {"gb": round(int(kb) / 1024 / 1024, 1), "at": now, "dir": tilde(folder), "err": None, "tried": now}
    except SourceError as e:
        return {**old, "err": e.code, "tried": now}
    except (IndexError, ValueError):
        return {**old, "err": "parse", "tried": now}


def collect_idle(conf, get, prev, now, mark):
    """부분마다 따로 실패. 실패한 부분은 직전 값을 두고 원료 전체는 ok:false·stale. 폴더 크기 실패는 건너뜀(경고 아님)"""
    old = prev if isinstance(prev, dict) else {}
    old_val = old.get("value") if isinstance(old.get("value"), dict) else {}
    value, errs = {}, []
    parts = (
        ("terminals", lambda: {"total": len(terminals(get)), "agents": sum(1 for t in terminals(get) if t.get("agentIdentity"))}),
        ("workers", lambda: idle_workers(get)),
        ("workspaces", lambda: idle_workspaces(get, now)),
        ("disk", lambda: idle_disk(conf)),
    )
    for name, fn in parts:
        try:
            value[name] = fn()
        except Exception as e:  # noqa: BLE001 — 부분 하나의 예상 밖 오류가 다른 부분·원료를 막지 않게 함
            errs.append(f"{name}:{error_code(e)}")
            value[name] = old_val.get(name)
    value["wsSize"] = idle_wssize(conf, old_val.get("wsSize"), now, mark)
    if errs:
        return {"ok": False, "err": ",".join(errs), "at": old.get("at"), "tried": now, "stale": True, "value": value}
    return {"ok": True, "err": None, "at": now, "tried": now, "stale": False, "value": value}


# ---- 원료: PR·CI ------------------------------------------------------------------------------
def collect_gh(repos):
    """저장소별 열린 PR·CI 실패 수. GH_PR_LIMIT 건이 꽉 차면 더 있을 수 있어 capped:true(숫자는 하한)"""
    out, total_open, total_fail = [], 0, 0
    for repo in repos:
        prs = run_json([os.environ.get("PANEL_GH", "gh"), "pr", "list", "--repo", repo, "--state", "open",
                        "--limit", str(GH_PR_LIMIT), "--json", "number,statusCheckRollup"], GH_TIMEOUT)
        if not isinstance(prs, list):
            raise SourceError("parse")
        fail = 0
        for pr in prs:
            checks = pr.get("statusCheckRollup") if isinstance(pr, dict) else None
            if any(isinstance(c, dict) and (c.get("conclusion") in CI_FAIL or c.get("state") in CI_FAIL) for c in checks or []):
                fail += 1
        out.append({"repo": repo, "open": len(prs), "ciFail": fail, "capped": len(prs) >= GH_PR_LIMIT})
        total_open += len(prs)
        total_fail += fail
    return {"repos": out, "open": total_open, "ciFail": total_fail, "capped": any(r["capped"] for r in out)}


def gh_due(interval, now):
    try:
        return now - os.path.getmtime(GH_STAMP) >= interval
    except OSError:
        return True


# ---- 조립·쓰기 --------------------------------------------------------------------------------
def load_prev():
    """이전 결과. 없거나 깨졌으면 빈 값(다음 쓰기가 복구)"""
    try:
        with open(OUT, encoding="utf-8") as f:
            d = json.load(f)
        return (d.get("sources") or {}) if isinstance(d, dict) and isinstance(d.get("sources"), dict) else {}, "ok"
    except FileNotFoundError:
        return {}, "none"
    except (OSError, ValueError, UnicodeDecodeError):
        return {}, "corrupt"


def error_code(e):
    """오류 종류만: SourceError 코드, 설정 오류는 config, 그 밖(예상 밖 JSON 모양 등)은 internal:<예외 이름>. 메시지는 쓰지 않음"""
    if isinstance(e, SourceError):
        return e.code
    if type(e) is ValueError:
        return "config"
    return f"internal:{type(e).__name__}"[:40]


def run_source(fn, prev, now):
    try:
        return {"ok": True, "err": None, "at": now, "tried": now, "stale": False, "value": fn()}
    except Exception as e:  # noqa: BLE001 — 원료 하나의 예상 밖 오류는 그 원료만 실패로 둠
        code = error_code(e)
    old = prev if isinstance(prev, dict) else {}
    return {"ok": False, "err": code, "at": old.get("at"), "tried": now, "stale": True, "value": old.get("value")}


BOARD_DIR = os.environ.get("PANEL_BOARD_DIR") or os.path.expanduser("~/orca/board")
BOARD_TIMEOUT, BOARD_DOING_MAX, BOARD_LIST_MAX, BOARD_RECENT = 10, 8, 10, 5
BOARD_STATUSES = ("in_progress", "open", "blocked")
# 사람 손이 필요한 카드 종류. 라벨 kind:<값>. 승인 성격은 결정 카드의 label gate:approval(배지), 옛 kind:approval 카드도 결정으로 읽음
BOARD_KINDS = {"decision": "decisions", "user-todo": "todos"}
# 모음 카드(board_notify 의 자동 알림·확인 카드)도 사용자가 읽고 처리할 것이라 '답할 것'(todos)에 띄움
LEGACY_KINDS = {"approval": "decision", "alert": "user-todo", "confirm": "user-todo"}
GATE_PREFIX = "gate:"
DESC_MAX = 600


def board_time(v):
    """bd 의 RFC3339(UTC, Z) → epoch 초. 모르는 모양은 None"""
    if not isinstance(v, str):
        return None
    try:
        return calendar.timegm(time.strptime(v[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def board_kind(r):
    for label in r.get("labels") or []:
        if isinstance(label, str) and label.startswith("kind:"):
            k = LEGACY_KINDS.get(label[5:], label[5:])
            if k in BOARD_KINDS:
                return k
    return None


def board_gate(r):
    """승인 성격 배지 이름. label gate:<값> 또는 옛 kind:approval 이면 'approval', 없으면 None"""
    for label in r.get("labels") or []:
        if isinstance(label, str):
            if label.startswith(GATE_PREFIX):
                return label[len(GATE_PREFIX):][:20] or None
            if label == "kind:approval":
                return "approval"
    return None


def beat_time(r):
    """마지막 생존 신호 = heartbeat_at 과 updated_at 중 늦은 쪽(heartbeat 는 updated_at 을 안 바꿈). 둘 다 없으면 None"""
    ts = [t for t in (board_time(r.get("heartbeat_at")), board_time(r.get("updated_at"))) if t is not None]
    return max(ts) if ts else None


def board_card(r, desc=False):
    out = {"id": str(r.get("id", ""))[:20], "title": str(r.get("title", ""))[:TITLE_MAX * 2],
           "p": r.get("priority") if isinstance(r.get("priority"), int) else 2,
           "who": str(r.get("assignee") or "")[:40] or None,
           "createdAt": board_time(r.get("created_at")), "beatAt": beat_time(r),
           "startedAt": board_time(r.get("started_at")), "comments": r.get("comment_count") or 0}
    if desc:
        out["desc"] = str(r.get("description") or "")[:DESC_MAX] or None
        out["gate"] = board_gate(r)
    return out


def board_headline(rows):
    """열린 epic 중 최우선(우선순위 → 오래된 순) 1개와 하위 진척(닫힌/전체)"""
    epics = [r for r in rows if r.get("issue_type") == "epic" and r.get("status") != "closed"]
    if not epics:
        return None
    e = min(epics, key=lambda r: (r.get("priority") if isinstance(r.get("priority"), int) else 9, str(r.get("created_at", ""))))
    kids = [r for r in rows if r.get("parent") == e.get("id")]
    return {"id": str(e.get("id", ""))[:20], "title": str(e.get("title", ""))[:TITLE_MAX * 2],
            "done": sum(1 for r in kids if r.get("status") == "closed"), "total": len(kids), "epics": len(epics)}


FEATURE_DONE_SEC = 24 * 3600   # 닫힌 기능 epic 을 이 시간까지 실어 줌. '안 봄' 표시 시간은 패널 설정(doneShowMin)이 정함
FEATURE_MAX, FEATURE_DOING_MAX = 20, 5
EPIC_KIDS_MAX = 30             # 에픽당 싣는 하위 카드 상한. 화면 줄 수 상한은 패널 설정(epicKidsMax)이 따로 정함
KID_STATE = {"closed": "done", "in_progress": "doing", "blocked": "blocked"}   # 그 밖(open 등)은 todo


EVIDENCE_PREFIX = "evidence_"   # board-beat 가 카드 metadata 에 남기는 칸 이름(board/lib/board_beat.py 와 같은 값)


def label_value(r, key):
    p = key + ":"
    return next((str(lb)[len(p):] for lb in reversed(r.get("labels") or []) if str(lb).startswith(p)), "")


def branch_tip(r, cache):
    """카드 label repo:·branch: 의 브랜치 끝 커밋. 같은 (저장소, 브랜치)는 한 번만 물음. 알 수 없으면 None"""
    repo, branch = os.path.expanduser(label_value(r, "repo")), label_value(r, "branch")
    if not repo or not branch:
        return None
    key = (repo, branch)
    if key not in cache:
        try:
            p = subprocess.run([os.environ.get("PANEL_GIT", "git"), "-C", repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                               capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
            cache[key] = p.stdout.strip() if p.returncode == 0 else None
        except (subprocess.TimeoutExpired, OSError):
            cache[key] = None
    return cache[key]


def load_evidence_parser():
    """board-done 이 쓰는 증거 줄 해석(board/lib/board_evidence.py)을 재사용. 못 찾으면 None(코멘트 증거는 '?' 처리).
    설치본은 링크라 실제 경로(저장소 hubs/scripts)에서 ../../board/lib 를 먼저 보고, 없으면 작업판 설치 위치를 봄"""
    here = os.path.dirname(os.path.realpath(__file__))
    for d in (os.path.join(here, "..", "..", "board", "lib"), os.path.expanduser("~/orca/board/lib")):
        if os.path.isfile(os.path.join(d, "board_evidence.py")):
            sys.path.insert(0, d)
            try:
                import board_evidence
                return board_evidence.parse
            except ImportError:
                return None
    return None


_FLOW = []  # board_flow 모듈 캐시(못 읽으면 None). 한 번 읽으면 프로세스 안에서 재사용


def load_flow():
    """단계 이름·순서·계획 승인 판정(board/lib/board_flow.py)을 재사용. 못 읽으면 None(단계·다음 차례만 null, 수집은 계속).
    경로는 load_evidence_parser 와 같은 순서. PANEL_BOARD_LIB 가 있으면 그곳만 봄(시험용)"""
    if _FLOW:
        return _FLOW[0]
    here = os.path.dirname(os.path.realpath(__file__))
    forced = os.environ.get("PANEL_BOARD_LIB")
    dirs = (forced,) if forced else (os.path.join(here, "..", "..", "board", "lib"), os.path.expanduser("~/orca/board/lib"))
    mod = None
    for d in dirs:
        if os.path.isfile(os.path.join(d, "board_flow.py")):
            sys.path.insert(0, d)
            try:
                import board_flow
                mod = board_flow
            except Exception:  # noqa: BLE001 — 가져오기 실패가 수집 전체를 막지 않게 함
                mod = None
            break
    _FLOW.append(mod)
    return mod


def feature_stage(e, flow):
    """기능 카드의 단계 {key,name,idx,total,names}. flow:v1 이 없거나 stage label 이 없거나 board_flow 를 못 읽으면 None.
    닫힌 기능은 단계가 board_flow.HAND_OFF(검수·반영)일 때만 냄"""
    if flow is None or flow.FLOW_LABEL not in flow.labels(e):
        return None
    st = flow.current(e)
    if st is None or (e.get("status") == "closed" and st.key not in flow.HAND_OFF):
        return None  # 닫힌 기능에 남은 구현·검증 label 은 낡은 값(자동 마무리). 검수·반영만 의미가 있음
    return {"key": st.key, "name": st.name, "idx": flow.order(st), "total": len(flow.STAGES), "names": [x.name for x in flow.STAGES]}


def feature_turn(e, stage, asks, flow):
    """다음 차례 {who: user|ai, why}. 사용자 차례: 계획 승인 대기·검수 대기(board_flow 규칙)·열린 결정 카드.
    단계도 없고 사용자 차례도 아니면 None. 계획 승인 판정은 집기 도구와 같은 board_flow.claim_block"""
    if flow is not None and stage is not None:
        try:
            if stage["key"] == "review":
                return {"who": "user", "why": "검수 통과 답 대기"}
            # 계획 카드를 올리기 전은 AI 가 계획서를 쓰는 중이라 사용자 차례가 아님
            if stage["key"] == "design" and flow.size_of(e) and flow.last_card(DIR, flow.plan_id(str(e.get("id", "")))) is not None:
                approved = flow.approval(DIR, e)
                if flow.claim_block({"id": "", "issue_type": "task", "status": "open"}, e, approved):
                    return {"who": "user", "why": "계획 승인 대기"}
        except Exception:  # noqa: BLE001 — 승인 기록을 못 읽어도 수집은 계속
            pass
    if asks > 0:
        return {"who": "user", "why": f"결정 카드 {asks}건 답 대기"}
    return {"who": "ai", "why": f"{stage['name']} 진행"} if stage is not None else None


def collect_comment_texts(ids):
    """진행 중 카드 notes·코멘트 본문. `bd export` 한 번(전체 목록 JSONL, 코멘트 포함)에서 ids 것만 추림 — 카드마다 bd 를 부르지 않음.
    실패하면 None(호출자가 '?' 로 처리)"""
    if not ids:
        return {}
    try:
        p = subprocess.run([os.environ.get("PANEL_BD", "bd"), "export"], cwd=BOARD_DIR, capture_output=True, text=True,
                           timeout=BOARD_TIMEOUT, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if p.returncode != 0:
        return None
    out = {}
    for line in p.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("id") in ids:
            out[d["id"]] = [str(d.get("notes") or "")] + [str(c.get("text") or "") for c in d.get("comments") or [] if isinstance(c, dict)]
    return out


def evidence_ctx(rows):
    """한 회차 증거 원료: 코멘트 본문(진행 중 카드만, bd 한 번)·해석 함수·브랜치 끝 캐시(회차 하나로 공유)"""
    ids = {r.get("id") for r in rows if r.get("status") == "in_progress"}
    return {"texts": collect_comment_texts(ids), "parse": load_evidence_parser(), "tips": {}}


def kid_evidence(r, ev):
    """진행 중 카드의 완료 증거 상태: none(없음)·ok(브랜치 끝과 맞음)·stale(커밋이 달라짐)·unk(있으나 비교 불가, 또는 코멘트를 못 읽음).
    증거 원료 둘: ① board-run --card 가 남긴 metadata evidence_<종류>=<커밋> ② 코멘트의 `evidence:<종류>=… commit=<해시>` 줄
    (board-done 이 보는 쪽, 종류별 마지막 줄만). ev 는 evidence_ctx 결과. 코멘트 줄에 commit= 이 없으면 비교할 수 없어 unk"""
    cache, texts, parse = ev["tips"], ev["texts"], ev["parse"]
    meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
    commits = [str(v).lower() for k, v in meta.items() if str(k).startswith(EVIDENCE_PREFIX) and isinstance(v, str) and v]
    bare = False
    if texts is not None and parse is not None:
        for entries in parse(texts.get(r.get("id"), [])).values():
            sha = entries[-1][1]
            if sha:
                commits.append(sha.lower())
            else:
                bare = True
    if not commits:
        return "unk" if bare or texts is None or parse is None else "none"
    tip = branch_tip(r, cache)
    if not tip:
        return "unk"
    return "ok" if any(tip.startswith(c) or c.startswith(tip) for c in commits) else "stale"


def board_kids(work, rows_kids, now, ev):
    """에픽 하위 카드 1단 목록(진행 중 → 막힘 → 열림 → 닫힘, 최근 갱신 먼저). 그 아래는 개수(subs)만.
    진행 중 카드는 마지막 heartbeat(beatAt)와 증거 상태(ev)도 실음. 오래됨 판정은 화면(PANEL_CONFIG.beatStaleMin)이 함"""
    order = {"doing": 0, "blocked": 1, "todo": 2, "done": 3}
    out = [{"id": str(k.get("id", ""))[:20], "title": str(k.get("title", ""))[:TITLE_MAX * 2],
            "st": KID_STATE.get(k.get("status"), "todo"), "who": str(k.get("assignee") or "")[:40] or None,
            "at": board_time(k.get("updated_at")), "subs": len(rows_kids.get(k.get("id"), [])),
            **({"beatAt": beat_time(k), "ev": kid_evidence(k, ev)}
               if k.get("status") == "in_progress" else {})} for k in work]
    out.sort(key=lambda x: (order[x["st"]], -(x["at"] or 0)))
    return out[:EPIC_KIDS_MAX]


def board_features(rows, now, ev):
    """기능(epic)별 한 줄 원료: 진척·진행 카드·막힘·답 대기·마지막 변화. 열린 epic + 최근 닫힌 epic"""
    kids = {}
    for r in rows:
        if r.get("parent"):
            kids.setdefault(r["parent"], []).append(r)
    out = []
    flow = load_flow()
    for e in rows:
        if e.get("issue_type") != "epic":
            continue
        closed_at = board_time(e.get("closed_at"))
        if e.get("status") == "closed" and (closed_at is None or now - closed_at > FEATURE_DONE_SEC):
            continue
        ks = kids.get(e.get("id"), [])
        work = [k for k in ks if board_kind(k) is None]
        stamps = [t for t in (board_time(x.get("updated_at")) for x in [e, *ks]) if t is not None]
        doing = [k for k in work if k.get("status") == "in_progress"]
        slug = next((lb[len("feature:"):] for lb in e.get("labels") or [] if str(lb).startswith("feature:")), None)
        asks = sum(1 for k in ks if board_kind(k) == "decision" and k.get("status") != "closed")
        stage = feature_stage(e, flow)
        out.append({"id": str(e.get("id", ""))[:20], "title": str(e.get("title", ""))[:TITLE_MAX * 2], "slug": slug,
                    "stage": stage,
                    "next": None if e.get("status") == "closed" and stage is None else feature_turn(e, stage, asks, flow),
                    "done": sum(1 for k in work if k.get("status") == "closed"), "total": len(work),
                    "doing": [{"title": str(k.get("title", ""))[:TITLE_MAX * 2], "who": str(k.get("assignee") or "")[:40] or None,
                               "beatAt": beat_time(k)} for k in doing[:FEATURE_DOING_MAX]],
                    "doingCount": len(doing), "kids": board_kids(work, kids, now, ev) if e.get("status") != "closed" else [],
                    "blocked": sum(1 for k in work if k.get("status") == "blocked"),
                    "asks": asks,
                    "lastAt": max(stamps) if stamps else None, "closedAt": closed_at if e.get("status") == "closed" else None,
                    "p": e.get("priority") if isinstance(e.get("priority"), int) else 2})
    out.sort(key=lambda f: (f["closedAt"] is not None, f["p"], -(f["lastAt"] or 0)))
    return out[:FEATURE_MAX]


def collect_board():
    """작업판(beads) = 패널의 정본(11-16). 결정·할 일은 kind 라벨(승인은 결정 + gate 배지), 진행·막힘은 상태, 헤드라인은 열린 epic"""
    if not os.path.isdir(BOARD_DIR):
        raise SourceError("missing")
    try:
        p = subprocess.run([os.environ.get("PANEL_BD", "bd"), "list", "--all", "--json", "--limit", "0"], cwd=BOARD_DIR,
                           capture_output=True, text=True, timeout=BOARD_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise SourceError("timeout")
    except OSError:
        raise SourceError("missing")
    if p.returncode != 0:
        raise SourceError("exit")
    try:
        rows = json.loads(p.stdout or "[]")
    except ValueError:
        raise SourceError("parse")
    if not isinstance(rows, list):
        raise SourceError("parse")
    rows = [r for r in rows if isinstance(r, dict)]
    counts = {k: 0 for k in BOARD_STATUSES}
    lists = {v: [] for v in BOARD_KINDS.values()}
    doing, blocked, closed = [], [], []
    for r in rows:
        st = r.get("status")
        if st in counts:
            counts[st] += 1
        if st == "closed":
            closed.append(r)
            continue
        kind = board_kind(r)
        if kind is not None:
            c = board_card(r, desc=True)
            c["parent"] = str(r.get("parent") or "")[:20] or None
            c["waiting"] = sum(1 for k in rows if r.get("parent") and k.get("parent") == r.get("parent")
                               and k.get("status") == "in_progress" and board_kind(k) is None) if kind == "decision" else 0
            lists[BOARD_KINDS[kind]].append(c)
        elif st == "in_progress":
            doing.append(board_card(r))
        elif st == "blocked":
            blocked.append(board_card(r))
    for v in lists.values():
        v.sort(key=lambda c: (c["p"], c["createdAt"] or 0))
    closed.sort(key=lambda r: str(r.get("closed_at") or ""), reverse=True)
    recent = [{"id": str(r.get("id", ""))[:20], "title": str(r.get("title", ""))[:TITLE_MAX * 2],
               "at": board_time(r.get("closed_at")), "reason": str(r.get("close_reason") or "")[:TITLE_MAX * 2] or None}
              for r in closed[:BOARD_RECENT]]
    out = {"counts": counts, "doing": doing[:BOARD_DOING_MAX], "more": max(0, len(doing) - BOARD_DOING_MAX),
           "blocked": blocked[:BOARD_LIST_MAX], "headline": board_headline(rows), "recent": recent,
           "features": board_features(rows, time.time(), evidence_ctx(rows))}
    for k, v in lists.items():
        out[k] = v[:BOARD_LIST_MAX]
    return out


AI_STATE_DIR = os.environ.get("PANEL_AI_STATE_DIR") or os.path.join(os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs"), "ai-state")
AI_STATE_MAX_AGE, AI_STATE_MAX = 12 * 3600, 60
AI_STATES = ("working", "needs_input", "idle")
GH_STATE = os.environ.get("PANEL_GH_STATE") or os.path.join(os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs"), "gh-state.json")


def collect_ai(now):
    """세션 훅(claude/hooks/ai-state.sh)이 쓰는 세션별 상태 파일. 화면 글자 판별보다 이 값을 먼저 씀(11-17)"""
    if not os.path.isdir(AI_STATE_DIR):
        raise SourceError("missing")
    out = []
    for name in sorted(os.listdir(AI_STATE_DIR)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(AI_STATE_DIR, name), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        at = d.get("at") if isinstance(d, dict) and isinstance(d.get("at"), (int, float)) else None
        if at is None or now - at > AI_STATE_MAX_AGE or d.get("state") not in AI_STATES:
            continue
        out.append({"cwd": str(d.get("cwd") or "")[:200], "state": d["state"], "kind": str(d.get("kind") or "")[:40] or None, "at": at})
    out.sort(key=lambda x: -x["at"])
    return {"sessions": out[:AI_STATE_MAX]}


def collect_gh_state(now):
    """PR·CI 감시기(feat/gh-watch)가 쓰는 gh-state.json 의 읽는 자리. 스키마 확정 전이라 있는지·시각만 싣음"""
    try:
        st = os.stat(GH_STATE)
    except OSError:
        raise SourceError("missing")
    return {"present": True, "mtime": int(st.st_mtime)}


def collect(conf, repos, interval, prev, now, mark_gh):
    """(결과, gh 처리 off|run|skip). mark_gh 가 거짓(--print)이면 gh·du 간격 표식을 쓰지 않고 du 도 재지 않음"""
    get = Fetch()
    src = {
        "hubs": run_source(lambda: collect_hubs(conf, now, get), prev.get("hubs"), now),
        "pending": run_source(lambda: collect_pending(now), prev.get("pending"), now),
        "push": run_source(collect_push, prev.get("push"), now),
        "workers": run_source(lambda: collect_workers(conf, get), prev.get("workers"), now),
        "agents": run_source(lambda: collect_agents(get, now), prev.get("agents"), now),
        "idle": collect_idle(conf, get, prev.get("idle"), now, mark_gh),
        "board": run_source(collect_board, prev.get("board"), now),
        "ai": run_source(lambda: collect_ai(now), prev.get("ai"), now),
        "ghState": run_source(lambda: collect_gh_state(now), prev.get("ghState"), now),
    }
    src["progress"] = run_source(lambda: collect_progress(src, repos, mark_gh, get), prev.get("progress"), now)
    src["confirm"] = run_source(lambda: collect_confirm(src, now), prev.get("confirm"), now)
    gh = "off" if not repos else "run" if gh_due(interval, now) else "skip"
    if gh == "off":
        src["gh"] = {"ok": True, "err": None, "at": now, "tried": now, "stale": False, "value": None, "off": True}
    elif gh == "run":
        if mark_gh:
            touch(GH_STAMP)
        src["gh"] = run_source(lambda: collect_gh(repos), prev.get("gh"), now)
    else:
        old = prev.get("gh")
        if isinstance(old, dict) and not old.get("off"):
            src["gh"] = old  # 간격 안: gh 호출 없이 직전 결과 유지
        else:
            src["gh"] = {"ok": False, "err": "interval", "at": None, "tried": None, "stale": True, "value": None}
    return {"version": VERSION, "updatedAt": now, "updatedAtText": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
            "sources": src}, gh


def collect_progress(src, repos, write, get):
    """진행 스냅샷(progress_collect.py)을 만들어 패널용 값으로 싣음. write 면 progress.json 도 원자 교체(쓰는 쪽은 이 회차 하나).
    결정 대기·워커 수는 앞서 모은 원료를 재사용. PR 은 PANEL_GH_REPOS 가 있을 때만(실행 위치에 기대지 않음)"""
    import progress_collect  # 지연 가져오기: 실패해도 다른 원료는 그대로
    conf = progress_collect.conf_from_env()
    conf["gh"], conf["repos"] = os.environ.get("PANEL_GH", "gh"), repos
    workers = (src["workers"].get("value") or {})
    listing = progress_collect.once(lambda: terminal_list(get))  # 하위 작업 공간 수·허브 세션 판정이 같은 응답을 씀
    slugs = progress_collect.load_slugs()
    snap = progress_collect.refresh(pending=src["pending"].get("value"), workers={"live": workers["live"]} if "live" in workers else None,
                                    write=write, use_pr=bool(repos), conf=conf,
                                    workspaces=lambda: progress_collect.workspace_counts(get("worktree", "list", "--limit", LIST_LIMIT).get("worktrees"), listing().get("terminals"), slugs),
                                    sessions=lambda: progress_collect.live_hubs(listing(), slugs))
    return {"counts": snap["counts"], "items": snap["items"], "notes": snap["notes"], "groups": snap["groups"]}


CONFIRM_FIELDS = ("key", "kind", "kind_label", "title", "hub", "urgency", "how")


def collect_confirm(src, now, facts=None, store=None):
    """확인 목록(confirm_items)의 안 함 항목. 문서 사이트·Slack 할 일 목록과 같은 원천이라 '내가 승인할 것' 칸이 세 화면에서 일치함.
    진행 스냅샷이 원료. PR 은 gh 를 다시 부르지 않음(스냅샷이 열린 PR 만 담음). 명부는 읽기만 하고 쓰는 쪽은 문서 사이트 서버 하나"""
    import confirm_items
    import todo_facts
    snap = src["progress"].get("value")
    if not isinstance(snap, dict):
        raise SourceError("no_progress")
    raw = [(i["key"], i["bucket"], i["title"], i["since"] if isinstance(i.get("since"), (int, float)) else 0.0) for i in snap["items"]]
    facts = facts or todo_facts.make_facts([r[0] for r in raw], {}, now, False)
    items = confirm_items.build(raw, now, facts, store or confirm_items.Store(DIR), persist=False)
    todo = [i.public() for i in items if not i.done]
    return {"todo": len(todo), "done": len(items) - len(todo), "items": [{k: d[k] for k in CONFIRM_FIELDS} for d in todo]}


def touch(path):
    try:
        with open(path, "a", encoding="utf-8"):
            pass
        os.utime(path, None)
    except OSError:
        pass


def write_atomic(data):
    """같은 폴더 임시 파일에 다 쓴 뒤 rename. 읽는 쪽(mod)은 언제나 온전한 이전 판이나 새 판만 봄"""
    fd, tmp = tempfile.mkstemp(dir=DIR, prefix=".panel-auto.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)  # 작업 폴더 규칙. 읽는 mod 는 같은 사용자
        os.replace(tmp, OUT)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def log(text):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} collect {text}\n")
    except OSError:
        pass


def summary(data, gh, prev_state):
    parts = []
    for k, v in data["sources"].items():
        if k == "gh" and gh != "run":
            parts.append(f"gh={gh}")
        else:
            parts.append(f"{k}=ok" if v.get("ok") else f"{k}=fail:{v.get('err')}")
    ws = ((data["sources"].get("idle") or {}).get("value") or {}).get("wsSize")
    if isinstance(ws, dict) and ws.get("err") and ws.get("tried") == data["updatedAt"]:  # 이번 회차에 잰 것만
        parts.append(f"du={ws['err']}")
    rows = ((data["sources"].get("hubs") or {}).get("value") or {}).get("rows")
    names = [r.get("name") for r in rows if isinstance(r, dict) and r.get("askHere")] if isinstance(rows, list) else []
    if names:
        parts.append("WARN ask-here=" + ",".join(str(n) for n in names) + " (허브가 창에서 답하라고 함: hub_report.py decide 카드로 올릴 것)")
    if prev_state == "corrupt":
        parts.append("prev=corrupt")
    return " ".join(parts)


def acquire():
    """mkdir 잠금. 오래된 잠금은 회수 후 한 번 더 시도. 얻으면 잠금 주인 값(lock_owner), 못 얻으면 None"""
    for _ in range(2):
        try:
            os.mkdir(LOCK)
            return lock_owner() or ("?",)
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(LOCK) > LOCK_STALE:
                    os.rmdir(LOCK)
                    log("lock reclaimed")
                    continue
            except OSError:
                pass
            return None
    return None


def lock_owner():
    """잠금 폴더의 (장치, inode). 회수된 뒤 다른 실행이 다시 만든 잠금은 값이 달라 자기 잠금과 구분됨(폴더 안에 파일을 두지 않음)"""
    try:
        st = os.stat(LOCK)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def keep_lock(stop, mine):
    """실행 중 잠금 시각을 LOCK_BEAT 초마다 갱신. 느린 회차(gh 여러 저장소·du)가 LOCK_STALE 을 넘겨도 다른 실행이 회수하지 않게 함.
    LOCK_BEAT_MAX 를 넘기면 갱신을 멈춰, 멈춘 실행의 잠금은 그 뒤 LOCK_STALE 이 지나면 회수됨"""
    start = time.monotonic()
    while not stop.wait(LOCK_BEAT) and time.monotonic() - start < LOCK_BEAT_MAX:
        if lock_owner() != mine:  # 회수돼 남의 잠금이 됨 → 갱신하지 않음
            return
        try:
            os.utime(LOCK, None)
        except OSError:
            pass


def main(argv):
    if argv in (["-h"], ["--help"]):
        print(usage())
        return 0
    if argv not in (["--once"], ["--print"]):
        print("인자는 --once | --print | --help 중 하나 — --help 참고", file=sys.stderr)
        return 2
    conf = load_conf()
    try:
        repos = gh_repos(conf)
        interval = conf_int(conf, "PANEL_GH_INTERVAL", 300, 60, 86400)
        conf_int(conf, "PANEL_RECENT", 5, 1, 20)
        conf_int(conf, "PANEL_DISK_MIN_GB", 50, 1, 100000)
        conf_int(conf, "PANEL_DU_INTERVAL", 1800, 300, 86400)
        conf_int(conf, "PANEL_DU_TIMEOUT", 120, 1, 600)
    except ValueError as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 2
    if argv == ["--print"]:
        prev, _ = load_prev()
        print(json.dumps(collect(conf, repos, interval, prev, int(time.time()), False)[0], ensure_ascii=False, indent=1))
        return 0
    try:
        os.makedirs(DIR, exist_ok=True)
    except OSError:
        print(f"작업 폴더를 만들 수 없음: {DIR}", file=sys.stderr)
        return 2
    mine = acquire()
    if mine is None:
        log("skip reason=locked")
        return 0
    stop = threading.Event()
    threading.Thread(target=keep_lock, args=(stop, mine), daemon=True).start()
    try:
        prev, prev_state = load_prev()
        data, gh = collect(conf, repos, interval, prev, int(time.time()), True)
        data["writtenAt"] = int(time.time())  # 회차가 길면 updatedAt(시작 시각)보다 늦음. 패널 나이는 이 값 기준
        try:
            write_atomic(data)
        except OSError:
            log("write fail")
            return 0
        log("ok " + summary(data, gh, prev_state))
    finally:
        stop.set()
        # 회수된 뒤 다른 실행이 만든 잠금이면 지우지 않음(지우면 셋째 실행이 그 실행과 겹침). 대조와 rmdir 사이 경쟁은 남음
        if lock_owner() == mine:
            try:
                os.rmdir(LOCK)
            except OSError:
                pass
        else:
            log("lock lost")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
