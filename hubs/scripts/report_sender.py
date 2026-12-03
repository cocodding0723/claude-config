#!/usr/bin/env python3
"""허브 보고 전송기: hub_report.py 가 outbox 에 남긴 미전송 보고를 Slack 주제 스레드에 올림. 토큰은 slack_notify.sh 만 가짐.

작업 번호마다 주제 스레드 1개(없으면 시작 메시지를 만들고 ts 저장). 보고 본문은 그 스레드의 답글이고,
진행 스레드(ledger_sync.py 가 만든 부모)에는 한 줄 + 주제 스레드 링크만 올림. 진행 스레드 부모가 아직 없으면 줄은 생략.
kind=decide 는 스레드 답글이 아니라 slack_notify.sh --kind decide --options 버튼 카드 그대로 올림(카드 ts 로 링크).
상태 파일(전송 단계·ts·실패 횟수)은 이 프로세스만 씀. 단계마다 바로 저장해 중간에 죽어도 같은 글을 두 번 올리지 않음.
전송 성공한 것만 전송됨 표시. 실패는 영구(입력·형식 오류 = 알림 스크립트 종료 코드 2)와 일시(네트워크·429·5xx·시간 초과)로 나눔.
영구 실패는 재시도 없이 바로, 일시 실패는 지수 대기(BACKOFF)로 FAIL_LIMIT 회까지 재시도한 뒤 같은 방식으로 중단함:
상태 bad 에 보고 id 를 기록해 재시도 대상에서 빼고, 원래 주제 스레드(없으면 DM)에 원인·조치 경고를 1건만 보냄.
카드 주제 보고에서 카드 설명의 무엇·왜 칸이 비면(원료 폴백으로도) 영구 중단이 아니라 보류: 회차마다 카드를 다시 읽고, 고쳐지면 그대로 나감.
보류 중에는 카드당 하루 1회 DM 경고(원인 + 조치).
동시 실행은 상태 파일 옆 .lock 비차단 flock 으로 1개. 다른 회차가 진행 중이면 busy 로 건너뜀.

첨부: 보고의 files(--file)는 본문 뒤에 Slack 파일로 올림. 올리는 곳은 일반 보고 = 주제 스레드, 지정 스레드 보고 = 그 스레드,
결정 카드 = 카드 스레드(카드를 먼저 올림. 파일 업로드 메시지에는 버튼을 달 수 없음). 파일 전부를 알림 스크립트 1회 호출로 메시지 하나에 묶음(업로드 방식은 거기에 있음).
접수 때 복사본(staged)이 있으면 그걸 올리고, 보고가 끝나면(전송·중단) 복사본을 지움. 못 지운 것은 STAGE_KEEP_S 뒤 회차 시작에 정리함.
복사본이 없는 옛 기록은 원본을 읽는데, launchd 에서는 macOS 개인정보 보호(TCC)가 ~/Documents 등 읽기를 막아 curl 이 종료 코드 26 으로 실패함.
올리기 전에 직접 열어 보고 막히면 재시도 없이 'UNREADABLE' 한 줄만 스레드에 남김(다시 hub_report.py add 로 보고하면 접수 때 복사됨).
없는 파일·폴더·크기 초과는 입력 문제라 재시도 없이 스레드에 '첨부 실패: 이유' 한 줄만 남기고 보고는 계속함. 네트워크 등 일시 실패는 보고 재시도 규칙(BACKOFF)을 따르고 올린 파일은 다시 올리지 않음.
HTML 이 있는 보고는 첨부를 여기서 올리지 않고 derived 표시만 남김. report_derived.py 가 따로 돌며 PDF(html_pdf.sh)·390폭 미리보기(html_preview.sh)를 만들어 전부 메시지 하나로 올림.
본문에 로컬 경로만 있고 첨부가 없으면 로그에 경고(접수 경고와 같은 판정 hub_report.unattached_paths).

환경: LRM_HUB_DIR 작업 폴더 · LRM_REPORT_OUTBOX outbox · LRM_REPORT_STATE 상태 파일 · LRM_REPORT_NOTIFY 전송 스크립트(기본 같은 폴더 slack_notify.sh) · LRM_REPORT_PREVIEW HTML 미리보기 스크립트(기본 같은 폴더 html_preview.sh) · LRM_REPORT_PDF HTML→PDF 스크립트(기본 같은 폴더 html_pdf.sh)
      LRM_LEDGER 장부(주제 제목용) · LRM_LEDGER_STATE ledger_sync 상태(진행 스레드 부모 ts) · LRM_REPORT_SENT 전송 기록(채널 조회) · LRM_REPORT_BUDGET_S 회차 시간 예산
종료 코드: 0 성공(처리할 것 없음·busy 포함), 1 일부 전송 실패(재시도 대상), 2 설정·입력 오류·상태 파일 손상(전송 중단, 복구 안내 출력)
"""
from __future__ import annotations
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import alert_dedup  # noqa: E402
import ask_open  # noqa: E402
import board_cards  # noqa: E402
import feature_board  # noqa: E402
import hub_report  # noqa: E402
import main_inbox  # noqa: E402
import hub_status  # noqa: E402
import ledger  # noqa: E402
import request_origin  # noqa: E402

HUB_DIR = hub_report.HUB_DIR
FAIL_LIMIT = 6  # 일시 실패 재시도 상한. 이 횟수째 실패에 중단·경고 1건
BACKOFF_BASE_S, BACKOFF_MAX_S = 60, 1800  # 일시 실패 뒤 대기 = BASE·2^(실패-1), 상한 MAX. 1시간 안팎에서 상한 도달
PERMANENT_RC = 2  # 알림 스크립트 종료 코드: 설정·인자·양식 오류 = 재시도해도 같은 결과
# 종료 코드 2 지만 사용자가 파일을 만들면 풀리는 환경 문제 = 일시. stderr 전체가 이 줄과 같을 때만 인정(입력값이 섞인 메시지를 부분 일치로 분류하지 않음)
USER_FIX_LINES = ("slack-bot.env 없음 — 사용자 설정 필요",)
NOTIFY_TIMEOUT_S = 30
GROUP_TRIES = 2  # 묶음 업로드 시도 상한. 그 뒤는 하나씩 올림
UPLOAD_TIMEOUT_S = 120  # 파일 업로드는 본문 전송보다 오래 걸릴 수 있음
PREVIEW_SUFFIX = "#preview:"  # 미리보기 단계 키 = 원본 경로 + 이 접미사 + 원본 내용 해시(att_done). 임시 경로에 기대지 않아 회차가 바뀌어도 같은 키
PDF_SUFFIX = "#pdf:"  # PDF 단계 키. 미리보기와 같은 규칙(원본 경로 + 접미사 + 내용 해시)
HTML_EXTS = (".html", ".htm")
# HTML 한 개에 딸려 올라가는 파일(올리는 순서대로): 키 접미사 → (Conf 의 스크립트 칸, 로그·안내에 쓰는 이름)
DERIVED = {PDF_SUFFIX: ("pdf", "PDF"), PREVIEW_SUFFIX: ("preview", "미리보기")}
DEFAULT_BUDGET_S = 40.0  # 회차 시간 예산. 넘기면 새 전송을 시작하지 않고 다음 회차로 넘김
MAX_PER_RUN = 10
LINE_MAX = 60
ERR_MAX = 100
STAGE_KEEP_S = 24 * 3600  # 남은 복사본 보관 기간
# 카드 주제 부모 메시지(양식 ①~⑥). 양식 문구는 이 블록 한 곳. 버전을 올리면 열린 스레드 부모가 새 양식으로 다시 고쳐짐
CARD_RE = re.compile(r"[a-z][a-z0-9]{1,15}-[a-z0-9]{1,12}(\.[0-9]{1,3})*")  # slack_notify.sh CARD_ID_RE 와 같은 카드 id
PARENT_FORMAT = "1"
BOARD_FORMAT = "2"
BOARD_BUDGET_S = 15
BOARD_SAVE_S = 0.05
BOARD_BD_SHARE = 3  # bd 조회 1건은 예산의 1/3 까지. 내보내기 파일로 바꾼 뒤 본문 생성·전송할 시간을 남김
BOARD_COST_WEIGHT = 0.75
PARENT_TITLE_MAX = 38  # 양식 A 제목 40자 한도에서 이모지 여유
PARENT_FIELD_MAX = 200
CARD_FIELDS = ("쉬운 이름", "무엇", "왜")
CARD_REQUIRED = ("무엇",)  # 왜는 비어도 보냄(WHY_MISSING). 무엇은 제목 폴백까지 비는 경우만 보류
CARD_FIELD_RE = re.compile(r"^\s*(?:[-•*]\s*)?(" + "|".join(CARD_FIELDS) + r")\s*:\s*(.*\S)\s*$", re.M)
CARD_META_KEYS = ("순서", "우선순위", "라벨", "의존")  # 설명 머리의 메타 줄. 무엇 폴백 문장에서 제외
CARD_SKIP_RE = re.compile(r"\b[a-z]{2,8}-[a-z0-9]*\d[a-z0-9]*(\.\d{1,3})*\b|`")  # 폴백 문장에서 뺄 내부 기호(카드 id·백틱)
CARD_QUOTE_RE = re.compile(r"원문\(.*?\)\s*:\s*[\"“]?(.+?)[\"”]?\s*$")  # '원문(날짜…): "사용자 말"' 줄
CARD_ASK_HEAD_RE = re.compile(r"^#+\s*지시")
CARD_WARN_INTERVAL_S = 24 * 3600  # 같은 카드 칸 경고 간격
REDECIDE_S = 30 * 60  # 같은 결정 번호 카드가 이 시간 안에 다시 오면 새 카드 대신 기존 카드 자리에 보강(12-02: 작업판 자동 카드와 작업자 카드가 5초 차로 두 장)
REDECIDE_HEAD = "보강 · 결정 {did}: 같은 결정 카드가 이미 있어 본문·첨부만 덧붙임"
HOLD_MAX_S = 6 * 3600  # 칸이 비어 보고를 보류하는 최대 시간(접수 시각 기준). 넘으면 있는 칸만으로 보냄(환경 LRM_HOLD_MAX_S)
WHY_MISSING = "카드에 이유가 안 적혀 있음 — 담당 허브가 채울 예정"  # 왜 칸 끝내 빈 카드의 표시 줄(보류하지 않고 이 줄로 보냄)
TITLE_TAG_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")  # 카드 제목 머리표([impl] 등)
TITLE_CARD_RE = re.compile(r"^\s*카드\s*[:：-]?\s*")  # 머리표·번호를 뺀 뒤 남는 '카드' 머리말
UPDATE_DEAD_ERRORS = ("message_not_found", "cant_update_message")  # 다시 시도해도 같은 결과인 고쳐 쓰기 실패
PARENT_HOW_TO = "이 스레드에 진행·질문·결과가 올라옴. 답은 이 스레드에 달면 작업 카드로 감"
CARD_GAP_FIX = "카드 설명에 '무엇:'·'왜:' 줄 추가(bd update {card} -d ...). 추가하면 다음 회차에 자동 전송"
WHY_GAP_FIX = "카드 설명에 '왜:' 줄 추가(bd update {card} -d ...). 보고는 이미 '이유 미기재' 표시로 나갔고, 추가하면 스레드 첫 메시지가 고쳐짐"
BD_FALLBACK = "/opt/homebrew/bin/bd"  # launchd 의 짧은 PATH 에서 bd 를 못 찾을 때
BD_TIMEOUT_S = 10
BD_ROUND_S = 12  # 회차당 전송 전 bd 조회 시간 합. 넘으면 내보내기 파일로 읽어 전송할 시간을 남김
ATTACH_RESCUE_S = 300
BD_MIN_S = 1  # 남은 시간이 이보다 짧으면 bd 를 부르지 않음
STOP_TELL = "보고 거부 알림: {label} 보고 {id} 이 Slack 에 안 올라감. 원인: {why}. 조치: 고쳐서 hub_report.py add 로 다시 올림. 이 줄은 승인이 아님"
TELL_S = 10  # 통보 1회가 회차를 붙잡는 상한
LATE_LIMIT = 2  # TELL_S 를 넘긴 통보의 총 시도 상한. 이미 시작된 전송은 끝까지 가므로 같은 줄이 이 수만큼 들어갈 수 있음
UNREADABLE = "백그라운드에서 읽을 수 없는 폴더 — 다시 보고"
WS_THREAD_MAX = 10  # 기능 하나가 동시에 여는 작업 공간 스레드 상한. 넘으면 새 작업 공간 보고는 기능 스레드 답글로 감(환경 LRM_WS_THREAD_MAX)


@dataclass
class Conf:
    outbox: str = ""
    state: str = ""
    notify: str = ""
    preview: str = ""
    pdf: str = ""
    ledger: str = ""
    sync_state: str = ""
    sent: str = ""
    log: str = ""
    budget_s: float = DEFAULT_BUDGET_S
    max_per_run: int = MAX_PER_RUN
    fail_limit: int = FAIL_LIMIT
    backoff_s: float = BACKOFF_BASE_S
    ws_thread_max: int = WS_THREAD_MAX
    hold_max_s: float = HOLD_MAX_S
    bd: str = ""
    board: str = ""
    bd_left: float = BD_ROUND_S
    channels: str = ""  # 채널 표 경로. 옛 DM 주제를 채널로 옮길 때 씀
    tell: "Callable[[str, str], str] | None" = None  # (허브, 한 줄) → card_actions 전송 상태
    cards: dict = field(default_factory=dict)  # 한 Conf(회차) 안의 카드 조회 캐시
    batch: str = ""  # 진행 알림 묶음 주기 표(report_batch.tsv). 빈 값 = 묶지 않음(시험 기본). main 이 batch_table() 로 채움

    def __post_init__(self) -> None:
        env = os.environ.get
        join = lambda n: os.path.join(HUB_DIR, n)  # noqa: E731
        self.outbox = self.outbox or hub_report.outbox_path()
        self.state = self.state or env("LRM_REPORT_STATE") or join("report-sender.state.json")
        self.notify = self.notify or env("LRM_REPORT_NOTIFY") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "slack_notify.sh")
        self.preview = self.preview or env("LRM_REPORT_PREVIEW") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "html_preview.sh")
        self.pdf = self.pdf or env("LRM_REPORT_PDF") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "html_pdf.sh")
        self.ledger = self.ledger or env("LRM_LEDGER") or join("feedback-ledger.tsv")  # intake.py 와 같은 기본 경로
        self.sync_state = self.sync_state or env("LRM_LEDGER_STATE") or join("ledger-sync.state.json")
        self.sent = self.sent or env("LRM_REPORT_SENT") or join("slack-sent.jsonl")
        self.channels = self.channels or env("LRM_CHANNELS") or join("slack-channels.json")
        self.log = self.log or env("LRM_REPORT_LOG") or join("report-sender.log")
        self.bd = self.bd or env("LRM_REPORT_BD") or shutil.which("bd") or BD_FALLBACK
        self.board = self.board or env("BOARD_DIR") or os.path.expanduser("~/orca/board")
        try:
            self.budget_s = float(env("LRM_REPORT_BUDGET_S", self.budget_s))
        except ValueError:
            pass
        try:
            self.ws_thread_max = int(env("LRM_WS_THREAD_MAX", self.ws_thread_max))
        except ValueError:
            pass
        try:
            self.hold_max_s = float(env("LRM_HOLD_MAX_S", self.hold_max_s))
        except ValueError:
            pass


class NotifyError(Exception):
    """permanent: 재시도해도 같은 결과. counts: 실패 횟수에 셈(회차 예산 초과는 전송을 시도하지 않았으므로 세지 않음)"""

    def __init__(self, msg: str, permanent: bool = False, counts: bool = True) -> None:
        super().__init__(msg)
        self.permanent, self.counts = permanent, counts


PACE_S = float(os.environ.get("LRM_REPORT_PACE_S", "1.1"))  # 연속 게시 최소 간격(초). Slack 게시 한도가 채널당 초당 약 1건이라 몰아 보내면 429
_last_call = [0.0]


def pace(deadline: float) -> None:
    """직전 호출에서 PACE_S 가 안 지났으면 기다림. 회차 예산은 넘기지 않음"""
    wait = _last_call[0] + PACE_S - time.monotonic()
    if wait > 0:
        time.sleep(max(0.0, min(wait, deadline - time.monotonic())))
    _last_call[0] = time.monotonic()


def run_notify(conf: Conf, args: list, deadline: float, upload: bool = False) -> str:
    """전송 스크립트 1회 호출 → 새 메시지 ts. 실패는 NotifyError(사유 한 줄, 비밀 값 가림).
    upload=True 는 파일 업로드 호출: 알림 스크립트가 'ok file_id=<id>'(ts 없음)를 출력하므로 file_id 를 돌려줌"""
    left = deadline - time.monotonic()
    if left <= 0:
        raise NotifyError("회차 시간 예산 초과", counts=False)
    if "--update" not in args:  # 고쳐 쓰기(현황판 갱신)는 새 글이 아니라 간격 대상에서 뺌. 회차 예산이 짧아 기다리면 갱신이 밀림
        pace(deadline)
    try:
        p = subprocess.run([conf.notify, *args], capture_output=True, text=True, timeout=min(UPLOAD_TIMEOUT_S if upload else NOTIFY_TIMEOUT_S, left))
    except subprocess.TimeoutExpired:
        if time.monotonic() >= deadline:
            raise NotifyError("회차 시간 예산 초과", counts=False)
        raise NotifyError("전송 시간 초과")
    except OSError as err:
        raise NotifyError(f"전송 스크립트 실행 실패({err.strerror})")
    last = (p.stdout.strip().splitlines() or [""])[-1]
    if upload and p.returncode == 0 and (m := re.fullmatch(r"ok(?:\s+file_id=(\S*))?", last)):
        return m.group(1) or ""
    if p.returncode == 0 and (last == "suppressed" or last.startswith("auto ")):  # 하루 1회 판정이 막음, 또는 결정 등급 auto 로 카드 없이 기록함. 실패 아님
        return ""
    if p.returncode == 0 and last.startswith("ok ") and last[3:].strip():
        return last[3:].strip()
    why = " ".join((p.stderr.strip() or p.stdout.strip() or f"종료 코드 {p.returncode}").split())[:ERR_MAX]
    perm = p.returncode == PERMANENT_RC and p.stderr.strip() not in USER_FIX_LINES
    raise NotifyError("비밀 값 포함 오류 숨김" if hub_status.SECRET_RE.search(why) else why, permanent=perm)


class StateCorrupt(Exception):
    """상태 파일이 있는데 못 읽음(손상·권한). 빈 상태로 보면 이미 올린 보고를 다시 올리므로 전송을 멈춤"""


STATE_KEYS = ("topics", "reports", "warned", "bad", "card_warn", "boards", "origins", "batches")  # batches: 허브별 직전 진행 묶음 줄 지문  # origins: 출처 줄을 이미 올린 스레드 ts
REQUIRED_KEYS = STATE_KEYS[:3]  # bad·card_warn 은 뒤에 생긴 키라 옛 상태 파일에는 없을 수 있음


def load_state(path: str) -> dict:
    """파일이 없을 때만 초기 상태. 읽기 실패·JSON 손상·모양 오류는 StateCorrupt"""
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        return {k: {} for k in STATE_KEYS}
    except OSError as err:
        raise StateCorrupt(f"읽기 실패({err.strerror})")
    except ValueError:
        raise StateCorrupt("JSON 손상")
    if not isinstance(st, dict) or any(not isinstance(st.get(k), dict) for k in REQUIRED_KEYS) or not isinstance(st.get("bad", {}), dict) or not isinstance(st.get("boards", {}), dict):
        raise StateCorrupt("필수 항목(topics·reports·warned) 없음 또는 모양 오류")  # {} 로 비워진 파일을 새 상태로 보면 보고를 다시 올림
    if (any(not isinstance(v, dict) or not is_ts(v.get("ts")) for v in st["topics"].values())
            or any(not report_state_ok(v) for v in st["reports"].values())
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in st["warned"].values())):
        raise StateCorrupt("항목 내용 모양 오류")
    return {k: st.get(k, {}) for k in STATE_KEYS}


def is_ts(v) -> bool:
    """비어 있지 않은 Slack ts(숫자.숫자)인가"""
    return isinstance(v, str) and bool(hub_report.TS_RE.match(v))


def report_state_ok(v) -> bool:
    """보고 1건의 전송 단계 기록이 일관된가. body_ts 는 있으면 ts 형식, line_ts 는 ts 형식이거나 빈 문자열(진행 줄 생략),
    전송됨(sent)이면 body_ts·line_ts 가 모두 있어야 함. 아니면 손상(빈 body_ts 로 본문을 건너뛴 채 전송됨 처리되는 것을 막음)"""
    if not isinstance(v, dict):
        return False
    sent, fails = v.get("sent", 0), v.get("fails", 0)
    if isinstance(sent, bool) or not isinstance(sent, (int, float)) or isinstance(fails, bool) or not isinstance(fails, int):
        return False
    if "error" in v and not isinstance(v["error"], str):
        return False
    if "body_ts" in v and not is_ts(v["body_ts"]):
        return False
    if "line_ts" in v and not (v["line_ts"] == "" or is_ts(v["line_ts"])):
        return False
    return not sent or v.get("batched") is True or ("body_ts" in v and "line_ts" in v)


def check_consistency(st: dict, reports: list) -> None:
    """상태와 outbox 의 교차 검증: 전송됨인 주제 보고는 그 주제의 ts 가 상태에 있어야 함(없으면 상태가 잘렸거나 손으로 고쳐진 것)"""
    for r in reports:
        rs = st["reports"].get(r["id"], {})
        if rs.get("sent") and not rs.get("batched") and r["kind"] != "decide" and not r.get("thread") and topic_key(r) not in st["topics"]:
            raise StateCorrupt(f"전송됨 보고 {r['id']} 의 주제 스레드 기록 없음")


def state_signature(path: str) -> str:
    """손상 경고 1회 판정용 지문. 같은 손상 상태에는 같은 값"""
    try:
        s = os.stat(path)
        return f"{s.st_mtime_ns}:{s.st_size}"
    except OSError as err:
        return f"oserror:{err.errno}"


def save_state(path: str, st: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".report-sender-", suffix=".tmp", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def exclusive(state_path: str):
    """상태 파일 옆 .lock 비차단 배타 잠금. 잡으면 True, 다른 프로세스가 쥐면 False"""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
        lock = open(state_path + ".lock", "a")
    except OSError as err:
        raise hub_report.ReportError(f"전송 잠금 실패({err.strerror}) — 작업 폴더 권한 확인", hub_report.EXIT_IO)
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def read_json_file(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def channel_of(conf: Conf, ts: str) -> str:
    """메시지 ts 의 채널. 전송 기록에서 찾고, 없으면 진행 스레드 상태의 채널"""
    try:
        with open(conf.sent, encoding="utf-8") as f:
            for ln in reversed(f.read().splitlines()):
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("ts") == ts and d.get("channel"):
                    return d["channel"]
    except OSError:
        pass
    return read_json_file(conf.sync_state).get("channel", "")


def request_of(conf: Conf, task: str) -> str:
    """주제 시작 메시지에 쓸 장부 요청 한 줄. 장부에 없으면 빈 문자열"""
    try:
        return next((ledger.clean(r["request"]) for r in ledger.read_rows(conf.ledger) if r["id"] == task), "")
    except ledger.LedgerError:
        return ""


def topic_key(rep: dict) -> str:
    if rep.get("thread"):
        return f"thread:{rep['thread']}"  # 지정 스레드별로 순서 유지. 주제 스레드는 만들지 않음
    if rep.get("card"):
        return f"card:{rep['card']}"  # 작업판 카드 하나 = 스레드 하나
    return rep["task"] if rep["task"] != hub_report.NO_TASK else f"hub:{rep['hub']}"


def card_of(rep: dict) -> str:
    """주제 부모 양식을 읽을 카드. 작업 공간 보고는 그 카드, 아니면 작업(task) 카드"""
    return rep.get("card") or rep["task"]


def is_card_topic(rep: dict) -> bool:
    return not rep.get("thread") and card_of(rep) != hub_report.NO_TASK and bool(CARD_RE.fullmatch(card_of(rep)))


def bd_json(conf: Conf, *args: str) -> "list | None":
    """작업판 bd 조회 → JSON 목록. 실패·JSON 아님은 None(stderr 경고 줄은 무시).
    시간 초과·회차 조회 시간 소진은 bd 내보내기 파일로 대신 읽음(몇십 초 늦을 수 있음). 파일도 없으면 None"""
    if conf.bd_left < BD_MIN_S:
        return exported_rows(conf, args)
    start = time.monotonic()
    try:
        p = subprocess.run([conf.bd, "-C", conf.board, *args, "--json"], capture_output=True, text=True, timeout=min(BD_TIMEOUT_S, conf.bd_left))
        d = json.loads(p.stdout) if p.returncode == 0 else None
    except subprocess.TimeoutExpired:
        conf.bd_left = 0  # 한 번 초과한 회차는 작업판이 느린 상태라 더 기다리지 않음
        return exported_rows(conf, args)
    except (OSError, ValueError):
        return None
    finally:
        conf.bd_left -= time.monotonic() - start
    return d if isinstance(d, list) else None


def export_path(conf: Conf) -> str:
    return os.path.join(conf.board, ".beads", "issues.jsonl")


def exported_rows(conf: Conf, args: tuple) -> "list | None":
    """bd_json·현황판이 쓰는 조회(show <id…> · list [--parent <id>] [-l <label> -t <종류>])를 내보내기 파일(.beads/issues.jsonl)로 흉내.
    list 는 bd 처럼 --all 이 없으면 닫힌 카드 제외. 모르는 조회·파일 없음·깨진 줄은 None"""
    opt = lambda name: args[args.index(name) + 1] if name in args else ""  # noqa: E731
    if args[0] not in ("show", "list"):
        return None
    try:
        with open(export_path(conf), encoding="utf-8") as f:
            rows = [r for r in map(json.loads, f) if r.get("_type", "issue") == "issue"]
    except (OSError, ValueError):
        return None
    if args[0] == "show":
        ids = [a for a in args[1:] if not a.startswith("-")]
        return [r for r in rows if r.get("id") in ids] or None
    if "--all" not in args:
        rows = [r for r in rows if r.get("status") != "closed"]
    parent, label, kind = opt("--parent"), opt("-l"), opt("-t")
    if parent:
        rows = [r for r in rows if any(d.get("type") == "parent-child" and d.get("depends_on_id") == parent for d in r.get("dependencies") or [])]
    if label:
        rows = [r for r in rows if label in (r.get("labels") or [])]
    return [r for r in rows if r.get("issue_type") == (kind or r.get("issue_type"))]


def first_sentence(line: str) -> str:
    line = CARD_SKIP_RE.sub("", re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", line))
    m = re.match(r"(.+?[.!?。](?=\s|$)|.+?다\.?(?=\s|$))", line.strip())
    return " ".join((m.group(1) if m else line).split()).strip(" ,;:·()")


def what_fallback(desc: str) -> str:
    """'무엇:' 줄이 없을 때 설명 첫 문장. 머리줄(#)·메타 줄·빈 줄·내부 기호만 남는 줄은 건너뛰고 '## 지시' 앞에서 멈춤"""
    for ln in desc.splitlines():
        if CARD_ASK_HEAD_RE.match(ln.strip()):
            break  # 지시 칸은 사용자 원문이라 무엇(작업 설명)이 아님
        if not ln.strip() or CARD_FIELD_RE.match(ln) or ln.lstrip().startswith("#") or ln.split(":", 1)[0].strip(" -•*") in CARD_META_KEYS:
            continue
        got = first_sentence(ln)
        if got:
            return got
    return ""


def why_fallback(desc: str) -> str:
    """'왜:' 줄이 없을 때 사용자 원문('원문(…): "…"')의 첫 줄, 없으면 '## 지시' 칸 첫 내용 줄"""
    lines = desc.splitlines()
    for ln in lines:
        m = CARD_QUOTE_RE.search(ln)
        if m:
            return m.group(1).strip()
    for i, ln in enumerate(lines):
        if CARD_ASK_HEAD_RE.match(ln.strip()):
            for nxt in lines[i + 1:]:
                if nxt.lstrip().startswith("#"):
                    break
                got = first_sentence(nxt)
                if got:
                    return got
    return ""


def title_what(title: str) -> str:
    """'무엇' 마지막 폴백: 카드 제목에서 머리표([impl])·카드 번호·'카드' 머리말을 뺀 것"""
    t = TITLE_TAG_RE.sub("", title)
    t = TITLE_CARD_RE.sub("", CARD_SKIP_RE.sub("", t))
    t = TITLE_CARD_RE.sub("", " ".join(t.split()).lstrip(" :：-·"))
    return t.strip(" :：-·")


def card_info(conf: Conf, card: str) -> "dict | None":
    """카드 제목·설명 줄(쉬운 이름·무엇·왜)·하위 카드 진행률. 카드를 못 읽으면 None. 회차 안에서는 한 번만 조회"""
    if card not in conf.cards:
        conf.cards[card] = None
        shown = bd_json(conf, "show", card)
        kids = bd_json(conf, "list", "--parent", card, "--all", "-n", "0", "--brief")
        if shown and isinstance(shown[0], dict):
            desc = shown[0].get("description") or ""
            fields = {m.group(1): m.group(2) for m in reversed(list(CARD_FIELD_RE.finditer(desc)))}  # 같은 칸이 여럿이면 앞 줄
            for name, fallback in (("무엇", what_fallback), ("왜", why_fallback)):
                fields[name] = fields.get(name) or fallback(desc)
            fields["무엇"] = fields["무엇"] or title_what(str(shown[0].get("title") or ""))
            why_missing = not fields["왜"]
            fields["왜"] = fields["왜"] or WHY_MISSING  # 이유가 없어도 보고는 보냄(경고는 별도)
            conf.cards[card] = {"id": card, "title": str(shown[0].get("title") or ""), "fields": fields, "why_missing": why_missing,
                                "issue_type": shown[0].get("issue_type"),
                                "labels": shown[0].get("labels") or [],
                                "closed": sum(1 for k in kids or [] if isinstance(k, dict) and k.get("status") == "closed"),
                                "total": len(kids) if kids is not None else None}  # None = 하위 조회 실패(0개와 구분)
    return conf.cards[card]


def card_gaps(info: dict) -> list:
    """양식 필수 칸 중 빈 것. 비어 있으면 부모를 보내지 않음(순수 판정)"""
    return [f for f in CARD_REQUIRED if not info["fields"].get(f)]


def card_gap_error(info: dict) -> str:
    return f"카드 {info['id']} 설명 칸 비어 있음({'·'.join(card_gaps(info))}) — " + CARD_GAP_FIX.format(card=info["id"])


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def split_slash(label: str, value: str) -> list:
    """카드 설명의 ' / ' 로 이은 값을 항목 줄로 나눔(알림 스크립트 줄 검사가 거부하는 모양이라 조립 쪽에서 풀어 줌)"""
    parts = [clip(p.strip(), PARENT_FIELD_MAX) for p in board_cards.DOC_SLASH_JOIN.split(value) if p.strip()] or [""]
    return [f"- {label}: {parts[0]}"] + [f"- {p}" for p in parts[1:]]


def card_parent_text(info: dict, hub: str) -> str:
    """부모 양식 ①~⑥: 제목(쉬운 이름) · 무엇 · 왜 · 진행률 · 답하는 법 · 참고(카드 번호·허브 이름은 여기에만)"""
    f = info["fields"]
    title = clip(f.get("쉬운 이름") or title_what(info["title"]) or info["title"], PARENT_TITLE_MAX)
    rows = split_slash("무엇", f["무엇"]) + split_slash("왜", f["왜"])
    if info["total"] is not None:  # 하위 조회 실패면 거짓 '없음' 대신 줄을 뺌
        rows.append(f"- 지금: 하위 작업 {info['closed']}/{info['total']} 완료" if info["total"] else "- 지금: 하위 작업 없음")
    return "\n".join([title, "", *rows, f"- 답하는 법: {PARENT_HOW_TO}", "", f"참고: {info['id']} · 허브 {hub}"])


def parent_stamp(text: str) -> str:
    """상태에 남기는 양식 버전 + 내용 해시. 달라졌을 때만 부모를 고쳐 씀"""
    return f"{PARENT_FORMAT}:{hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]}"


def card_problem(conf: Conf, rep: dict, st: dict) -> str:
    """주제 스레드를 새로 열어야 하는 카드 보고의 양식 칸 검사(폴백 반영). 문제 없으면 빈 문자열(카드를 못 읽는 경우 포함: 옛 양식으로 보냄).
    문제는 입력 오류가 아니라 보류 사유: 카드가 고쳐지면 다음 회차에 나감. 보류가 hold_max_s 를 넘으면 문제 없음으로 보고 있는 칸만으로 보냄"""
    if rep["kind"] == "decide" or not is_card_topic(rep) or topic_key(rep) in st["topics"]:
        return ""
    if time.time() - rep.get("at", time.time()) > conf.hold_max_s:
        return ""
    info = card_info(conf, card_of(rep))
    return card_gap_error(info) if info and card_gaps(info) else ""


def why_notice(conf: Conf, rep: dict, st: dict) -> str:
    """왜 칸이 끝내 빈 카드의 새 스레드 보고: 보내되 허브에 알릴 사유(보류 아님). 없으면 빈 문자열"""
    if rep["kind"] == "decide" or not is_card_topic(rep) or topic_key(rep) in st["topics"]:
        return ""
    info = card_info(conf, card_of(rep))
    return f"카드 {info['id']} 설명 칸 비어 있음(왜) — " + WHY_GAP_FIX.format(card=info["id"]) if info and info.get("why_missing") else ""


def topic_text(conf: Conf, rep: dict) -> str:
    key = topic_key(rep)
    info = card_info(conf, card_of(rep)) if is_card_topic(rep) else None
    if info and not card_gaps(info):
        return card_parent_text(info, rep["hub"])
    title = f"{rep['task']} 보고 스레드" if rep["task"] != hub_report.NO_TASK else f"{rep['hub']} 보고 스레드"
    lines = [title, "", f"- 허브: {rep['hub']}"]
    ask = request_of(conf, rep["task"]) if not key.startswith("hub:") else ""
    if ask:
        lines.append(f"- 요청: {ask[:LINE_MAX]}")
    elif not key.startswith("hub:"):
        log(conf, f"경고: 주제 {key} 시작 메시지에 '무엇' 줄 없음(장부·카드에 요청이 비어 있음)")
    return "\n".join(lines)


def refresh_parent(conf: Conf, rep: dict, st: dict, deadline: float) -> None:
    """열린 카드 주제 스레드의 부모를 현재 양식·진행률로 고쳐 씀. 칸이 비었거나 카드를 못 읽으면 건너뜀. 전송 실패는 보고를 막지 않고 다음 보고에서 다시 시도"""
    key = topic_key(rep)
    topic = st["topics"].get(key)
    if rep["kind"] == "decide" or not topic or not is_card_topic(rep) or topic.get("update_dead") or topic.get("shared"):  # 공유 스레드 부모는 기능 카드 몫
        return
    info = card_info(conf, card_of(rep))
    if not info:
        return
    if info.get("issue_type") == "epic" and "flow:v1" in info.get("labels", []):
        return
    if card_gaps(info):
        log(conf, f"경고: 열린 스레드 {key} 부모를 고치지 못함 — {card_gap_error(info)}")
        return
    text = card_parent_text(info, rep["hub"])
    stamp = parent_stamp(text)
    if topic.get("fmt") == stamp:
        return
    try:
        run_notify(conf, ["--tag", rep["hub"], "--kind", "progress", "--update", topic["ts"], text], deadline)
    except NotifyError as err:
        if any(code in str(err) for code in UPDATE_DEAD_ERRORS):  # 부모가 지워진 스레드는 보고마다 재시도하지 않음
            topic["update_dead"] = True
            save_state(conf.state, st)
        log(conf, f"경고: 스레드 {key} 부모 고쳐 쓰기 실패 — {err}")
        return
    topic["fmt"] = stamp
    save_state(conf.state, st)
    log(conf, f"부모 고쳐 씀 {key} {topic['ts']} {stamp}")


def board_signal(epic, cards, child_ids, decisions, thread):
    related = [c for c in cards if c["id"] == epic["id"] or c["id"] in child_ids
               or c["id"].startswith(epic["id"] + ".")]
    waiting = decisions.waiting(epic, related, thread)
    signal = feature_board.summary(json.dumps([BOARD_FORMAT, [
        {k: c.get(k) for k in ("id", "updated_at", "status", "comment_count")}
        for c in sorted(related, key=lambda c: c["id"])], sorted(child_ids), waiting], sort_keys=True))
    return signal, waiting


def refresh_boards(conf: Conf, st: dict, deadline: float, dry=False) -> list:
    """폴러 전용 순환 갱신. 잔여 예산 절반·최대 15초, dry는 전송·상태 저장 없이 변경 예정 본문 반환."""
    started = time.monotonic()
    budget = min(BOARD_BUDGET_S, max(0, deadline - started) / 2)
    deadline = started + budget - min(BOARD_SAVE_S, budget / 10)
    lines = []
    wait = budget / BOARD_BD_SHARE if os.path.exists(export_path(conf)) else budget  # 대신 읽을 파일이 없으면 bd 를 예산 끝까지 기다림
    reader = feature_board.BdReader(conf.board, conf.bd, timeout=wait, deadline=deadline,
                                    fallback=lambda args: exported_rows(conf, args), slow=conf.bd_left < BD_MIN_S)
    candidates = sorted(key for key, topic in st["topics"].items() if key.startswith("card:")
                        and not any(topic.get(k) for k in ("shared", "update_dead"))
                        and topic.get("board_next", 0) <= time.time())
    if not candidates or started >= deadline:
        return lines
    cursor = st.setdefault("boards", {}).get("cursor", "")
    candidates = [k for k in candidates if k > cursor] + [k for k in candidates if k <= cursor]
    try:
        cards = reader.query("list", "--limit", "0", "--brief")
        by_id = {card["id"]: card for card in cards}
        decisions = feature_board.Decisions(conf.sent)
    except (RuntimeError, OSError, ValueError) as err:
        log(conf, f"경고: 현황판 변경 조회 실패 — {err}")
        return lines
    attempted = False
    for key in candidates:
        if time.monotonic() >= deadline:
            break
        topic = st["topics"][key]
        before = None
        cached_cost = 0
        try:
            epic = by_id.get(key[5:])
            labels = epic.get("labels", []) if epic else []
            reason = ("열린 목록에 없음" if not epic else "에픽 아님" if epic.get("issue_type") != "epic" else
                      next((name + " 없음" for name in ("flow:v1", "feature:", "slack-thread:")
                            if not any(l == name if name == "flow:v1" else l.startswith(name) for l in labels)), ""))
            if reason:
                if topic.get("board_skip") != reason:
                    log(conf, f"현황판 건너뜀: {key[5:]} {reason}")
                topic["board_skip"] = reason
                st["boards"]["cursor"] = key
                continue
            topic.pop("board_skip", None)
            if topic.get("board_next", 0) > time.time():
                continue
            signal, waiting = board_signal(epic, cards, topic.get("board_children", []), decisions, topic["ts"])
            if topic.get("board_signal") == signal:
                st["boards"]["cursor"] = key
                continue
            pending = topic.get("board_pending", {})
            if pending.get("signal") != signal:
                topic.pop("board_pending", None)
                pending = {}
            estimate = topic.get("board_cost", min(2.0, BOARD_BUDGET_S / 3))
            if attempted and time.monotonic() + estimate >= deadline:
                log(conf, f"현황판 건너뜀: {epic['id']} 예상 {estimate:.3f}초 > 남은 {max(0, deadline - time.monotonic()):.3f}초")
                break
            attempted = True
            before = time.monotonic()
            cached_cost = pending.get("cost", 0)
            text = pending.get("text")
            if not text:
                all_children = reader.query("list", "--parent", epic["id"], "--all", "--limit", "0", "--brief")
                all_children = [c for c in all_children if c["id"] != epic["id"]]
                topic["board_children"] = [c["id"] for c in all_children]
                signal, waiting = board_signal(epic, cards, topic["board_children"], decisions, topic["ts"])
                snapshot = reader.snapshot(epic, all_children)
                text = feature_board.compose(snapshot, snapshot.epic, snapshot.cards[1:], waiting)
            topic["board_pending"] = dict(signal=signal, text=text, cost=cached_cost or time.monotonic() - before)
            stamp = f"{BOARD_FORMAT}:{feature_board.summary(text)}"
            if topic.get("fmt") == stamp:
                topic["board_signal"] = signal
                topic.pop("board_pending", None)
                st["boards"]["cursor"] = key
                continue
            if dry:
                lines.append(f"현황판 {key} --update {topic['ts']} fmt={stamp}\n{text}")
                continue
            hub = next(("feat-" + l[len("feature:"):] for l in epic["labels"] if l.startswith("feature:")), "report-sender")
            # 상태 이모지는 본문 소유. --kind의 종류 이모지 자동 추가 방지.
            run_notify(conf, ["--tag", hub, "--update", topic["ts"], text], deadline)
            topic["fmt"] = stamp
            topic.update(board_signal=signal, board_fails=0, board_next=0)
            topic.pop("board_pending", None)
            st["boards"]["cursor"] = key
        except feature_board.BudgetExpired:
            st["boards"]["cursor"] = key
            log(conf, f"현황판 건너뜀: {key[5:]} 읽기 {time.monotonic() - before:.3f}초 > 상한 {deadline - before:.3f}초 (회차 {budget:.3f}초)")
        except NotifyError as err:
            if not err.counts:
                st["boards"]["cursor"] = key
                log(conf, f"현황판 건너뜀: {key[5:]} 읽기 {time.monotonic() - before:.3f}초 > 상한 {deadline - before:.3f}초 (회차 {budget:.3f}초)")
                continue
            if any(code in str(err) for code in UPDATE_DEAD_ERRORS):
                topic["update_dead"] = True
            topic["board_fails"] = min(topic.get("board_fails", 0) + 1, conf.fail_limit)
            topic["board_next"] = time.time() + min(conf.backoff_s * 2 ** (topic["board_fails"] - 1), BACKOFF_MAX_S)
            st["boards"]["cursor"] = key
            log(conf, f"경고: 현황판 {key} 고쳐 쓰기 실패 — {err}")
        except (RuntimeError, ImportError, OSError, ValueError) as err:
            st["boards"]["cursor"] = key
            log(conf, f"경고: 현황판 {key} 조회 실패 — {err}")
        finally:
            if not dry:
                save_state(conf.state, st)
            if before is not None:
                elapsed = cached_cost + time.monotonic() - before
                topic["board_cost"] = topic.get("board_cost", elapsed) * (1 - BOARD_COST_WEIGHT) + elapsed * BOARD_COST_WEIGHT
    if not dry:
        save_state(conf.state, st)
    return lines


def ask_waiting(conf: Conf, thread: str) -> list:
    """이 스레드에 답글을 기다리는 직접 입력 질문의 결정 번호. 조회가 실패하면 빈 목록 — 안내 줄만 빠지고 보고 전송은 그대로"""
    try:
        import answer_store  # 함수 안 import: 터미널 전송 모듈까지 딸려 와 질문이 있는 스레드에서만 읽음
        store = answer_store.AnswerStore(HUB_DIR)
        return ask_open.waiting(HUB_DIR, thread, lambda did, card: bool(store.first_answer(did, card)))
    except Exception as err:  # noqa: BLE001
        log(conf, f"질문 대기 기록 조회 실패({type(err).__name__}) — 버튼 안내 줄 생략")
        return []


def body_text(rep: dict, shared: bool = False, asks: tuple = (), origin: str = "") -> str:
    """shared: 기능 스레드를 같이 쓰는 작업 공간 카드의 보고. 어느 카드 글인지 머리에 카드 id 를 붙임.
    asks: 이 글이 답이 되는 직접 입력 질문의 결정 번호. 번호마다 버튼 안내 항목을 덧붙임(결정 카드 본문에는 안 붙임).
    origin: 출처 줄('📌 요청: …'). 맨 위에 둠. 결정 카드는 첫 줄이 제목이라 제목 바로 아래"""
    label = hub_report.KINDS[rep["kind"]][1]
    lines = [ln for ln in rep["text"].splitlines() if ln.strip()]
    if rep["kind"] != "decide":
        lines += [ask_open.REMIND.format(did=d) for d in asks]
    if rep["kind"] == "decide":  # 첫 줄이 제목, 나머지가 배경. 선택지·답 줄은 slack_notify.sh 가 붙임
        out = hub_report.bullet_body("\n".join(lines)).splitlines()
        if origin:
            out[1:1] = [origin]
    else:
        out = [f"{label} · {rep['hub']}" + (f" · {rep['card']}" if shared and rep.get("card") else ""), ""] + hub_report.bullet_items(lines)
        if origin:
            out[:0] = [origin]
    return "\n".join(out)


def origin_card(conf: Conf, rep: dict) -> "dict | None":
    """출처를 읽을 카드: 보고의 카드(--card), 기능 허브면 그 기능 epic. 못 읽으면 None"""
    ids = [rep["card"]] if rep.get("card") else []
    hub = str(rep.get("hub") or "")
    if hub.startswith(FEATURE_HUB):
        rows = bd_json(conf, "list", "-t", "epic", "-l", f"feature:{hub[len(FEATURE_HUB):]}", "--all", "--limit", "0") or []
        ids += [r["id"] for r in rows if isinstance(r, dict) and r.get("id")]
    for cid in ids:
        shown = bd_json(conf, "show", cid)
        if shown and isinstance(shown[0], dict):
            card = shown[0]
            if request_origin.card_request(str(card.get("description") or "")) or request_origin.card_ticket(card):
                return card
    return None


def origin_line(conf: Conf, rep: dict, st: dict, where: str) -> str:
    """이 보고에 붙일 출처 줄. 같은 스레드(where = 스레드 ts)에 이미 올렸으면 ''. 맨 위 결정 카드(where 빈 값)는 매번.
    순서: 작업 번호의 장부 원문 → 카드·기능 epic 의 티켓이 든 장부 원문 → 카드 '## 지시' 칸. 못 찾으면 ''"""
    if where and where in st.get("origins", {}):
        return ""
    rows = request_origin.load_tasks() or []
    row = request_origin.by_id(rows, rep["task"]) if rep["task"] != hub_report.NO_TASK else None
    if row:
        return request_origin.line(request_origin.from_task(row))
    memo = f"origin:{rep.get('card') or ''}:{rep.get('hub') or ''}"  # 회차 안 카드 조회 1번(못 찾은 기능 허브가 보고마다 bd 를 부르지 않게)
    cache = conf.cards if isinstance(conf.cards, dict) else {}
    if memo not in cache:
        cache[memo] = origin_card(conf, rep)
    card = cache[memo]
    found = request_origin.from_card(card, rows) if card else None
    return request_origin.line(found) if found else ""


def origin_shown(st: dict, where: str, text: str) -> None:
    if where and text:
        st.setdefault("origins", {})[where] = int(time.time())


def close_asks(conf: Conf, thread: str, asks: list) -> None:
    """안내를 붙인 질문을 닫음. 전송이 끝난 뒤에만 부름 — 전송 실패로 다시 보낼 때 안내가 빠지지 않게"""
    if not asks:
        return
    try:
        ask_open.close(HUB_DIR, thread, asks)
    except OSError as err:
        log(conf, f"질문 대기 기록 닫기 실패({type(err).__name__}) — 다음 답글에 버튼 안내가 한 번 더 붙음")


def progress_line(rep: dict) -> str:
    """진행 스레드 한 줄. 원본 링크는 알림 스크립트(--quote)가 chat.getPermalink 정식 주소로 붙임(손수 만든 주소 금지, 실패 시 '원본: 링크 없음')"""
    emoji, label, _ = hub_report.KINDS[rep["kind"]]
    first = rep["text"].splitlines()[0]
    first = first if len(first) <= LINE_MAX else first[: LINE_MAX - 1] + "…"
    out = [f"{emoji} {rep['hub']} {label}", f"- {first}"]
    return "\n".join(out)


def attached_args(rep: dict) -> list:
    """알림 스크립트에 '이 파일들은 같은 보고에서 따로 첨부함'을 알림(본문의 경로 검사용). 본문·진행 줄 호출에 붙임"""
    return [x for f in rep["files"] for x in ("--attached", f)]


def broadcast_args(rep: dict) -> list:
    """스레드 답글을 DM 목록에도 보이게 할 보고인가. 규칙은 hub_report.BROADCAST_KINDS 한 곳, 그 밖은 보고가 직접 요청(--broadcast)한 것만"""
    return ["--broadcast"] if rep.get("broadcast") or rep["kind"] in hub_report.BROADCAST_KINDS else []


def thread_args(ts: str) -> list:
    """보고 본문을 스레드 답글로 올릴 때의 인자. 사용자를 불러야 그 스레드가 사용자의 '스레드' 목록에 뜸(11-20 "어디 스레드인지 체크가 안 된다")"""
    return ["--thread", ts, "--mention"]


def decide_args(rep: dict) -> list:
    a = ["--tag", rep["hub"], "--kind", "decide", "--options", rep["options"], "--recommend", rep["recommend"], "--decision-id", rep["decision_id"]]
    a += ["--no-doc"] if rep.get("no_doc") and not rep["files"] else []
    a += ["--tier", rep["tier"]] if rep.get("tier") else []
    return a + (["--reversible", rep["reversible"]] if rep.get("reversible") else [])


def content_hash(path: str) -> str:
    """원본 내용 해시 앞 12자. 못 읽으면 빈 문자열(미리보기 생략)"""
    try:
        with open(os.path.expanduser(path), "rb") as f:
            return hashlib.sha1(f.read(hub_report.MAX_FILE_BYTES + 1)).hexdigest()[:12]
    except OSError:
        return ""


def source_of(rep: dict, path: str) -> str:
    """올릴 파일 경로: 접수 때 만든 복사본이 아직 있으면 복사본, 아니면 원본"""
    cp = (rep.get("staged") or {}).get(path)
    return cp if cp and os.path.isfile(cp) else path


def read_problem(path: str) -> str:
    """이 프로세스가 파일을 열 수 없으면(권한·TCC) UNREADABLE. 그 밖의 오류는 알림 스크립트·file_problem 판정에 맡김"""
    try:
        with open(os.path.expanduser(path), "rb") as f:
            f.read(1)
    except PermissionError:
        return UNREADABLE
    except OSError:
        pass
    return ""


def drop_staged(conf: Conf, rep: dict) -> None:
    """보고의 첨부 복사본 폴더 삭제. 접수 때 만든 폴더(<복사 폴더>/<id>)만 지움"""
    if re.fullmatch(r"[0-9a-f]{12}", rep["id"]):
        shutil.rmtree(os.path.join(hub_report.stage_dir(conf.outbox), rep["id"]), ignore_errors=True)


def gc_staged(conf: Conf) -> None:
    """STAGE_KEEP_S 보다 오래된 복사본 폴더 삭제(중단·예외로 못 지운 것)"""
    root = hub_report.stage_dir(conf.outbox)
    with contextlib.suppress(OSError):
        for name in os.listdir(root):
            d = os.path.join(root, name)
            if os.path.isdir(d) and time.time() - os.path.getmtime(d) > STAGE_KEEP_S:
                shutil.rmtree(d, ignore_errors=True)


def attach_failed(conf: Conf, rep: dict, target: str, name: str, why: str, deadline: float) -> None:
    """스레드에 '첨부 실패: 이유' 한 줄. 이 줄 전송이 실패해도 보고는 계속함(원인은 로그에 남음)"""
    line = f"첨부 실패: {name} — {why}"
    log(conf, f"{rep['id']} {line}")
    with contextlib.suppress(NotifyError):
        run_notify(conf, ["--tag", rep["hub"], "--thread", target, line], deadline)


def uploaded_id(conf: Conf, src: str, target: str, since: int) -> str:
    """응답이 유실돼 실패로 보였지만 알림 스크립트가 보낸 기록(slack-sent.jsonl, kind=file)에 남은 업로드의 file_id. 없으면 빈 문자열.
    같은 스레드에 같은 파일을 다른 보고가 올린 기록과 섞이지 않게 이 보고의 첫 업로드 시도 이후(since)만 봄"""
    try:
        with open(conf.sent, encoding="utf-8") as f:
            for ln in reversed(f.read().splitlines()):
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if (isinstance(d, dict) and d.get("kind") == "file" and d.get("path") == src and d.get("thread_ts") == target
                        and isinstance(d.get("at"), (int, float)) and d["at"] >= since and d.get("file_id")):
                    return d["file_id"]
    except OSError:
        pass
    return ""


def send_files(conf: Conf, rep: dict, rs: dict, st: dict, target: str, deadline: float) -> None:
    """첨부 파일을 target 스레드에 메시지 하나로 묶어 올림. HTML 이 있으면 PDF·미리보기와 한 메시지가 되도록 전부 report_derived.py 에 넘김.
    업로드 완료(file_id)를 att_done 에 저장해 재시도 때 건너뜀(응답 유실은 sent 기록으로 복구).
    입력 문제(파일 없음·크기 초과·민감 파일)는 한 줄 알리고 나머지만 묶음. 일시 실패는 NotifyError 로 올려 보고 재시도 규칙을 탐"""
    if (rs.get("derived") or {}).get("bundle"):
        return
    if not isinstance(rs.get("att_done"), dict):
        rs["att_done"] = {}
    done = rs["att_done"]
    since = rs.setdefault("att_start", int(time.time()))
    if any(is_html(p) and p not in done and not input_problem(source_of(rep, p)) for p in rep["files"]):
        rs["derived"] = {"target": target, "bundle": True}
        save_state(conf.state, st)
        return
    save_state(conf.state, st)  # 첫 시도 시각(att_start)을 업로드 전에 저장
    items = []
    for path in dict.fromkeys(rep["files"]):
        if path in done:
            continue
        src, name = source_of(rep, path), os.path.basename(path) or path
        if fid := uploaded_id(conf, src, target, since):
            done[path] = fid
        elif why := input_problem(src):
            attach_failed(conf, rep, target, name, why, deadline)
            done[path] = ""
        else:
            items.append((path, src, name))
        save_state(conf.state, st)
    upload_all(conf, rep, target, items, rs, done, lambda: save_state(conf.state, st), deadline)
    if any(is_html(p) and done.get(p) for p in rep["files"]):
        rs.setdefault("derived", {"target": target})  # 분리 전 방식으로 이미 올라간 HTML. PDF·미리보기만 report_derived.py 가 올림
        save_state(conf.state, st)


def is_html(path: str) -> bool:
    return path.lower().endswith(HTML_EXTS)


def input_problem(src: str) -> str:
    return hub_report.file_problem(src) or read_problem(src)


def upload_all(conf: Conf, rep: dict, target: str, items: list, rec: dict, done: dict, save, deadline: float) -> None:
    """(단계 키, 경로, 표시 이름) 목록을 메시지 하나로 올림. 묶음 시도가 GROUP_TRIES 회를 넘으면 하나씩 올림:
    합친 크기가 시간 예산을 넘거나 한 파일만 실패해도 나머지는 가게 함. 하나씩일 때의 일시 실패는 나머지를 올린 뒤 NotifyError"""
    if not items:
        return
    if deadline - time.monotonic() <= 0:
        raise NotifyError("회차 시간 예산 초과", counts=False)
    solo = rec.get("att_tries", 0) >= GROUP_TRIES
    if len(items) > 1 and not solo:
        rec["att_tries"] = rec.get("att_tries", 0) + 1  # 호출 전에 저장. 중간에 죽은 시도도 셈
        save()
    failed = None
    for group in ([[it] for it in items] if solo else [items]):
        try:
            upload_group(conf, rep, target, group, done, save, deadline)
        except NotifyError as err:
            failed = failed or err
    if failed:
        raise failed


def upload_group(conf: Conf, rep: dict, target: str, items: list, done: dict, save, deadline: float) -> None:
    """알림 스크립트 1회 호출. 영구 오류면 하나씩 다시 올려 문제 파일만 실패로 알림"""
    label = items[0][2] if len(items) == 1 else f"{len(items)}개"
    args = ["--tag", rep["hub"], "--thread", target] + attached_args(rep) + [f"첨부: {label}"] + [it[1] for it in items]
    try:
        fids = run_notify(conf, args, deadline, upload=True).split(",")
    except NotifyError as err:
        if not err.permanent:
            raise NotifyError(f"첨부 실패: {label} — {err}", counts=err.counts)
        if len(items) > 1:
            for it in items:
                upload_group(conf, rep, target, [it], done, save, deadline)
            return
        attach_failed(conf, rep, target, label, str(err), deadline)
        fids, done[items[0][0]] = [], ""
    else:
        fids += [""] * (len(items) - len(fids))
    for it, fid in zip(items, fids):
        done[it[0]] = fid or "uploaded"
    save()


def card_attach(conf: Conf, topic: dict) -> None:
    """카드에 스레드 ts(·작업 공간)를 붙임. 실패해도 보고는 계속하고 topic["attached"] 를 비워 둬 다음 회차에 다시 시도.
    같은 스레드가 다른 카드에 이미 붙어 있으면 feedback_route 가 거부하고 확인 카드를 만듦 → 재시도하지 않음('conflict')"""
    import board_cards
    import feedback_route
    try:
        feedback_route.attach(topic["card"], topic["ts"], topic.get("ws") or "")
        topic["attached"] = True
    except board_cards.Fail as err:
        topic["attached"] = "conflict" if err.code == feedback_route.EXIT_CONFLICT else False
        log(conf, f"카드 {topic['card']} 스레드 연결 {'거부' if topic['attached'] else '실패(다음 회차 재시도)'}: {err}")


def open_ws_threads(parent: str) -> int:
    """기능 epic 아래에서 지금 열려 있는 작업 공간 스레드 수(자기 스레드가 붙고 반납 전인 작업 공간 카드). 조회 실패는 0(상한을 못 재도 보고는 올림).
    bd 가 하위 카드에 물려준 부모의 slack-thread 는 자기 스레드가 아니므로 셈에서 뺌"""
    import board_cards
    import feedback_route
    try:
        rows = board_cards.bd_json("list", "--all", "--parent", parent, "--limit", "0") or []
        up = feedback_route.card_row(parent) or {}
    except board_cards.Fail:
        return 0
    inherited = {lb for lb in up.get("labels") or [] if lb.startswith(feedback_route.THREAD)}
    return sum(1 for r in rows if isinstance(r, dict) and feedback_route.ws_of(r) is not None and feedback_route.is_open(r)
               and any(lb.startswith(feedback_route.THREAD) and lb not in inherited for lb in r.get("labels") or []))


def parent_of(card: str) -> str:
    import board_cards
    import feedback_route
    try:
        row = feedback_route.card_row(card)
    except board_cards.Fail:
        return ""
    return (row or {}).get("parent") or ""


FEATURE_HUB = "feat-"  # feature_open.sh 가 만드는 기능 코디네이터 허브 이름 머리


def feature_thread(conf: Conf, rep: dict, st: dict) -> "tuple[str, str]":
    """기능 코디네이터 허브의 보고가 모일 기능 epic 과 그 스레드 ts. 기능 허브가 아니거나 스레드가 아직 없으면 ("", "").
    카드에 아직 안 붙은 스레드는 전송기 상태(topics)에서 찾음"""
    hub = rep.get("hub") or ""
    if not hub.startswith(FEATURE_HUB):
        return "", ""
    rows = bd_json(conf, "list", "-t", "epic", "-l", f"feature:{hub[len(FEATURE_HUB):]}", "--all", "--limit", "0") or []
    for row in rows:
        # 전송기 상태가 먼저: 채널로 옮긴 스레드는 카드에 옛 DM 라벨이 남아 있음
        ts = st["topics"].get(f"card:{row.get('id')}", {}).get("ts", "")
        if not ts:
            ts = next((lb.split(":", 1)[1] for lb in row.get("labels") or [] if lb.startswith("slack-thread:")), "")
        if ts:
            return row.get("id") or "", ts
    return "", ""


def in_thread(rep: dict, topic: dict) -> bool:
    """보고 본문을 주제 스레드 안에 올리는가(False 면 맨 위 글). 판정 경우는 tests/report_sender/test_feature_route.py 의 표.
    같이 쓰는 스레드(shared)의 결정은 기능 코디네이터 것만 안에 올림: 그 스레드의 글 답은 기능 코디네이터가 받으므로,
    다른 허브나 작업 공간 세션(하위 카드 + ws)의 결정을 넣으면 글 답이 올린 세션이 아닌 곳으로 감"""
    if rep["kind"] != "decide":
        return True
    if not topic.get("ts") or rep.get("top"):  # top: 사용자가 새 메시지로 올리라고 한 결정
        return False
    if not topic.get("shared"):
        return True
    return str(rep.get("hub") or "").startswith(FEATURE_HUB) and not (rep.get("card") and rep.get("ws"))


def progress_channel(conf: Conf) -> str:
    """새 주제 부모가 올라갈 채널. 표가 없거나 틀리면 빈 문자열(옮기지 않음)"""
    import channel_table
    try:
        return channel_table.ChannelTable.load(conf.channels).channel_for("progress")
    except channel_table.TableError:
        return ""


def move_off_dm(conf: Conf, rep: dict, st: dict, deadline: float) -> None:
    """옛 DM 에 있는 주제 스레드를 채널 표의 채널에 새로 열고, 같은 스레드를 쓰던 주제를 모두 새 스레드로 바꿈.
    11-30 채널 전환 전 스레드는 DM 에 남아 답글이 계속 DM 으로 감. 옛 글은 지우지 않음.
    상태에서 주제를 지우면 보낸 보고가 주제를 잃어 상태 검사가 멈추므로, 지우지 않고 ts·채널만 바꿈"""
    topic = st["topics"].get(topic_key(rep))
    if not topic or not str(topic.get("channel", "")).startswith("D"):
        return
    target = progress_channel(conf)
    if not target or target.startswith("D"):
        return
    root = f"card:{topic['shared']}" if topic.get("shared") else topic_key(rep)
    old = st["topics"].get(root, topic)
    if not str(old.get("channel", "")).startswith("D"):  # 부모는 이미 옮김. 이 주제만 따라감
        st["topics"][topic_key(rep)] = dict(topic, ts=old["ts"], channel=old["channel"])
        save_state(conf.state, st)
        return
    if root.startswith("card:"):
        root_rep = dict(rep, card=root[len("card:"):], ws=None, thread=None)
    else:
        root_rep = dict(rep, card=None, ws=None, thread=None)
    old_ts = old["ts"]
    st["topics"].pop(root, None)
    try:
        open_topic(conf, root_rep, st, deadline)
    finally:
        if root not in st["topics"]:  # 전송 실패: 옛 주제로 되돌려 다음 회차에 다시 시도
            st["topics"][root] = old
            save_state(conf.state, st)
    new = st["topics"][root]
    for k, v in st["topics"].items():
        if k != root and v.get("ts") == old_ts:
            st["topics"][k] = dict(v, ts=new["ts"], channel=new.get("channel", ""))
    save_state(conf.state, st)
    log(conf, f"DM 주제 {root} {old_ts} → 채널 {new.get('channel', '')} {new['ts']}")


def open_topic(conf: Conf, rep: dict, st: dict, deadline: float) -> None:
    """주제 스레드 시작 메시지를 올리고 상태에 저장. 카드 주제면 카드에 스레드를 붙임.
    작업 공간 카드가 기능당 스레드 상한(ws_thread_max)에 걸리면 자기 스레드를 열지 않고 부모 기능 epic 의 스레드를 같이 씀(스레드는 첫 보고 때만 열리므로 이 결정도 한 번만)"""
    key = topic_key(rep)
    card = rep.get("card")
    # 기능 허브 보고는 카드·티켓·허브 주제를 새로 열지 않고 기능 스레드 하나로 모음(11-19 스레드 흩어짐 지적)
    epic, ts = feature_thread(conf, rep, st)
    if ts and key != f"card:{epic}":
        st["topics"][key] = {"ts": ts, "channel": st["topics"].get(f"card:{epic}", {}).get("channel", ""), "shared": epic}
        save_state(conf.state, st)
        log(conf, f"기능 허브 {rep['hub']} 보고 {key} 는 기능 스레드({epic})로")
        return
    if card and rep.get("ws"):
        parent = parent_of(card)
        if parent and open_ws_threads(parent) >= conf.ws_thread_max:
            pkey = f"card:{parent}"
            if pkey not in st["topics"]:
                open_topic(conf, dict(rep, card=parent, ws=None), st, deadline)
            st["topics"][key] = {"ts": st["topics"][pkey]["ts"], "channel": st["topics"][pkey].get("channel", ""), "shared": parent}
            save_state(conf.state, st)
            log(conf, f"작업 공간 스레드 {conf.ws_thread_max}개 상한: 카드 {card} 보고는 기능 스레드({parent})로")
            return
    text = topic_text(conf, rep)
    ts = run_notify(conf, ["--tag", rep["hub"], "--kind", "progress", text], deadline)
    st["topics"][key] = {"ts": ts, "channel": channel_of(conf, ts)}
    if is_card_topic(rep) and text.endswith(f"참고: {card_of(rep)} · 허브 {rep['hub']}"):
        st["topics"][key]["fmt"] = parent_stamp(text)  # 새 양식으로 열림. 옛 양식 대체 문구는 기록하지 않아 나중에 고쳐 쓰기 대상으로 남음
    if card:
        st["topics"][key].update(card=card, ws=rep.get("ws") or "", attached=False)
    save_state(conf.state, st)
    if card and rep.get("ws"):  # 작업 공간 스레드 수 상한이 카드 라벨을 세므로 미루지 않음. 나머지 카드는 전송 뒤 retry_attach
        card_attach(conf, st["topics"][key])
        save_state(conf.state, st)


def retry_attach(conf: Conf, st: dict, deadline: float) -> None:
    """안 붙은 카드 스레드를 전송 뒤에 붙임(bd 가 느려도 보고를 막지 않게).
    예산이 끝났어도 ATTACH_RESCUE_S 마다 1건은 시도해 밀린 연결이 계속 굶지 않게 하고(bd 가 느리면 1건이 2분도 걸려 전송 잠금을 쥠), 시도한 것은 뒤로 돌려 한 카드의 실패가 나머지를 막지 않게 함"""
    waiting = [t for t in st["topics"].values() if t.get("card") and t.get("attached") is False]
    waiting.sort(key=lambda t: t.get("attach_at", 0))
    for t in waiting:
        if time.monotonic() >= deadline and time.time() - max(w.get("attach_at", 0) for w in waiting) < ATTACH_RESCUE_S:
            break
        t["attach_at"] = int(time.time())
        card_attach(conf, t)
        save_state(conf.state, st)


def card_waiting(rep: dict, st: dict) -> bool:
    """이번 회차에 올릴 수 있는데 아직 안 올린 결정 카드인가"""
    rs = st["reports"].get(rep["id"], {})
    return rep["kind"] == "decide" and "body_ts" not in rs and rs.get("next_at", 0) <= time.time()


def decisions_first(todo: list, st: dict) -> list:
    """안 올린 결정 카드가 있는 주제 → 카드는 올렸고 첨부가 남은 결정 → 나머지 순서(안정 정렬). 같은 주제의 앞 글은 결정과 함께 당겨 스레드 안 순서를 지킴"""
    last = {topic_key(r): i for i, r in enumerate(todo) if card_waiting(r, st)}

    def rank(i: int) -> int:
        rep = todo[i]
        if i <= last.get(topic_key(rep), -1):
            return 0
        return 1 if rep["kind"] == "decide" and "body_ts" in st["reports"].get(rep["id"], {}) else 2
    return [todo[i] for i in sorted(range(len(todo)), key=rank)]


def prior_card(st: dict, rep: dict, now: float) -> str:
    """같은 결정 번호 카드가 REDECIDE_S 안에 이미 나갔으면 그 카드가 있는 스레드(없으면 카드) ts"""
    did = rep.get("decision_id")
    for rid, v in st["reports"].items():
        if rid != rep["id"] and did and v.get("did") == did and v.get("sent") and now - v["sent"] < REDECIDE_S and v.get("card_at"):
            return v["card_at"]
    return ""


def deliver_extra(conf: Conf, rep: dict, rs: dict, st: dict, where: str, deadline: float) -> dict:
    """같은 결정의 둘째 카드: 새 카드 없이 기존 자리에 본문 줄·첨부만"""
    if "body_ts" not in rs:
        lines = [REDECIDE_HEAD.format(did=rep["decision_id"]), ""] + hub_report.bullet_items(rep["text"].splitlines()[1:] or rep["text"].splitlines())
        rs["body_ts"] = run_notify(conf, ["--tag", rep["hub"], "--kind", "progress"] + thread_args(where) + attached_args(rep) + ["\n".join(lines)], deadline)
        rs["extra_of"] = where
        save_state(conf.state, st)
    send_files(conf, rep, rs, st, where, deadline)
    rs["line_ts"] = ""
    rs["sent"] = int(time.time())
    save_state(conf.state, st)
    return {"topic_ts": where, "body_ts": rs["body_ts"], "line_ts": "", "pinned": True}


def deliver(conf: Conf, rep: dict, st: dict, deadline: float, defer_files: bool = False) -> dict:
    """보고 1건 전송. 단계(topic·body·line)마다 상태를 저장하고, 끝나면 결과 요약을 돌려줌. 실패는 NotifyError.
    defer_files: 본문만 올리고 첨부는 다음 회차로(보고당 1번만)"""
    rs = st["reports"].setdefault(rep["id"], {})
    rs.setdefault("task", rep["task"])  # 진행 목록이 작업별 첨부 메시지를 찾는 데 씀
    decide = rep["kind"] == "decide"
    if decide and (rs.get("extra_of") or ("body_ts" not in rs and (where := prior_card(st, rep, time.time())))):
        return deliver_extra(conf, rep, rs, st, rs.get("extra_of") or where, deadline)
    if decide and rep.get("decision_id"):
        rs["did"] = rep["decision_id"]
    key = topic_key(rep)
    if rep.get("thread"):  # 지정 스레드 답글. 진행 스레드 한 줄은 올리지 않음
        if "body_ts" not in rs:
            _, _, kind = hub_report.KINDS[rep["kind"]]
            warn_unattached(conf, rep)
            pinned = ["--broadcast"] if rep.get("broadcast") else []  # 지정 스레드는 질문에 답하는 자리라 요청한 것만
            asks = ask_waiting(conf, rep["thread"])
            origin = origin_line(conf, rep, st, rep["thread"])
            rs["body_ts"] = run_notify(conf, ["--tag", rep["hub"], "--kind", kind] + thread_args(rep["thread"]) + pinned + attached_args(rep) + [body_text(rep, asks=asks, origin=origin)], deadline)
            origin_shown(st, rep["thread"], origin)
            save_state(conf.state, st)
            close_asks(conf, rep["thread"], asks)
        send_files(conf, rep, rs, st, rep["thread"], deadline)
        rs["line_ts"] = ""
        rs["sent"] = int(time.time())
        save_state(conf.state, st)
        return {"topic_ts": rep["thread"], "body_ts": rs["body_ts"], "line_ts": "", "pinned": True}
    # 카드를 준 결정은 그 작업 스레드 안에. 기능 코디네이터의 결정은 카드 지정이 없어도 기능 스레드 안에(승인과 작업 이력을 한 스레드로). 그 밖의 결정은 맨 위 글
    threaded = not decide or bool(rep.get("card")) or bool(feature_thread(conf, rep, st)[1])
    if decide and rep.get("top"):
        threaded = False  # 사용자가 새 메시지로 올리라고 한 결정: 스레드를 열지도 찾지도 않음
    if threaded:
        move_off_dm(conf, rep, st, deadline)
    if threaded and key not in st["topics"]:
        open_topic(conf, rep, st, deadline)
    elif threaded:
        refresh_parent(conf, rep, st, deadline)
    topic = st["topics"].get(key, {})
    shared = bool(topic.get("shared"))
    threaded = threaded and in_thread(rep, topic)
    if "body_ts" not in rs:
        warn_unattached(conf, rep)
        spot = topic.get("ts", "") if threaded else ""
        origin = origin_line(conf, rep, st, spot)
        if decide:
            where = thread_args(topic["ts"]) + broadcast_args(rep) if threaded else []
            rs["body_ts"] = run_notify(conf, decide_args(rep) + where + attached_args(rep) + [body_text(rep, origin=origin)], deadline)
            rs["card_at"] = topic["ts"] if threaded else rs["body_ts"]
        else:
            _, _, kind = hub_report.KINDS[rep["kind"]]
            asks = ask_waiting(conf, topic["ts"])  # 카드 스레드(--card)로 답해도 같은 안내
            rs["body_ts"] = run_notify(conf, ["--tag", rep["hub"], "--kind", kind] + thread_args(topic["ts"]) + broadcast_args(rep) + attached_args(rep) + [body_text(rep, shared, asks, origin)], deadline)
            close_asks(conf, topic["ts"], asks)
        origin_shown(st, spot, origin)
        save_state(conf.state, st)
    if defer_files and rep["files"] and not rs.get("files_deferred"):
        rs["files_deferred"] = True  # 한 번만 미룸. 뒤 카드가 오래 못 나가도 첨부가 계속 밀리지 않음
        save_state(conf.state, st)
        raise NotifyError("기다리는 결정 카드를 먼저 올림", counts=False)
    send_files(conf, rep, rs, st, topic["ts"] if threaded else rs["body_ts"], deadline)
    if "line_ts" not in rs:
        parent = read_json_file(conf.sync_state).get("ts", "")
        if parent:
            target = rs["body_ts"] if decide else topic["ts"]
            rs["line_ts"] = run_notify(conf, ["--thread", parent, "--quote", target] + attached_args(rep) + [progress_line(rep)], deadline)
        else:
            rs["line_ts"] = ""  # 진행 스레드 부모가 아직 없음. 본문은 이미 올라가 있어 줄만 생략
        save_state(conf.state, st)
    rs["sent"] = int(time.time())
    save_state(conf.state, st)
    return {"topic_ts": topic.get("ts", ""), "body_ts": rs["body_ts"], "line_ts": rs["line_ts"]}


BATCH_TABLE = "report_batch.tsv"
BATCH_DEFAULT = "*"
BATCH_SEEN_MAX = 50  # 허브별로 기억하는 직전 묶음 줄 지문 수


def batch_table() -> str:
    """묶음 주기 표 경로. 환경 LRM_REPORT_BATCH(빈 값 = 끔) > 작업 폴더(links.tsv 가 복사). 없으면 빈 값(묶지 않음)"""
    env = os.environ.get("LRM_REPORT_BATCH")
    if env is not None:
        return env
    p = os.path.join(HUB_DIR, BATCH_TABLE)
    return p if os.path.isfile(p) else ""


def batch_windows(path: str) -> dict:
    """{허브: 주기(초)}. 읽기 실패·잘못된 줄은 무시(묶지 않는 쪽 = 알림을 잃지 않음)"""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                parts = ln.rstrip("\n").split("\t")
                if ln.startswith("#") or len(parts) < 2:
                    continue
                with contextlib.suppress(ValueError):
                    out[parts[0].strip()] = max(0.0, float(parts[1])) * 60
    except OSError:
        pass
    return out


def batch_window(hub: str, windows: dict) -> float:
    return windows.get(hub, windows.get(BATCH_DEFAULT, 0))


def batchable(rep: dict, windows: dict) -> bool:
    """묶어 보낼 진행 알림인가. 질문 답(thread)·강조(broadcast)·첨부·작업 공간 개설(ws)은 바로 보냄"""
    if rep["kind"] != "info" or rep.get("thread") or rep.get("broadcast") or rep.get("files") or rep.get("ws"):
        return False
    return batch_window(rep["hub"], windows) > 0


def batch_key(rep: dict) -> str:
    """중복 판정 지문: 작업 + 정규화 본문(이모지·시각 제외, alert_dedup 와 같은 규칙)"""
    norm = alert_dedup.norm_title(" ".join(rep["text"].split()))
    return hashlib.sha1(f"{rep['task']}|{norm}".encode()).hexdigest()[:12]


def batch_text(hub: str, reps: list, minutes: int) -> str:
    """묶음 한 글. 같은 지문은 1줄 ×N"""
    rows, count = {}, {}
    for r in reps:
        k = batch_key(r)
        count[k] = count.get(k, 0) + 1
        rows.setdefault(k, r)
    lines = []
    for k, r in rows.items():
        task = "" if r["task"] == hub_report.NO_TASK else f"[{r['task']}] "
        lines.append(f"{task}{clip(r['text'].splitlines()[0], 120)}" + (f" ×{count[k]}" if count[k] > 1 else ""))
    return "\n".join([f"진행 묶음 · {hub} · {len(reps)}건(최근 {minutes}분)", ""] + hub_report.bullet_items(lines))


def send_batches(conf: Conf, todo: list, st: dict, out: dict, dry: bool, deadline: float) -> list:
    """묶을 진행 알림을 todo 에서 빼고, 허브별 가장 오래된 알림이 주기를 넘기면 한 글로 보냄. 남은 todo 반환.
    직전 묶음과 같은 줄은 빼고 보내며, 전부 중복이면 글 없이 전송됨 처리"""
    windows = batch_windows(conf.batch) if conf.batch else {}
    if not windows:
        return todo
    groups, rest = {}, []
    for r in todo:
        (groups.setdefault(r["hub"], []) if batchable(r, windows) else rest).append(r)
    seen_all = st.setdefault("batches", {})
    now = time.time()
    for hub, reps in groups.items():
        win = batch_window(hub, windows)
        oldest = min(r.get("at", now) for r in reps)
        if now - oldest < win:
            out["lines"].append(f"묶음 대기 {hub} {len(reps)}건 · {int((win - (now - oldest)) // 60)}분 뒤")
            continue
        seen = seen_all.get(hub, [])
        fresh = [r for r in reps if batch_key(r) not in seen]
        if dry:
            out["lines"].append(f"묶음 예정 {hub} {len(fresh)}건(중복 {len(reps) - len(fresh)})")
            continue
        ts = ""
        if fresh:
            try:
                ts = run_notify(conf, ["--tag", hub, "--kind", "progress", batch_text(hub, fresh, int(win // 60))], deadline)
            except NotifyError as err:
                out["failed"] += 1
                line = f"묶음 실패 {hub} {len(fresh)}건: {err}"
                out["lines"].append(line)
                log(conf, line)
                continue
        for r in reps:
            st["reports"][r["id"]] = {**st["reports"].get(r["id"], {}), "task": r["task"], "batched": True, "batch_ts": ts,
                                      "line_ts": "", "sent": int(now)}
        seen_all[hub] = ([batch_key(r) for r in fresh] + seen)[:BATCH_SEEN_MAX]
        save_state(conf.state, st)
        out["sent"] += len(reps)
        line = f"묶음 전송 {hub} {len(fresh)}건(중복 {len(reps) - len(fresh)}) → {ts or '글 없음'}"
        out["lines"].append(line)
        log(conf, line)
    return rest


def warn_unattached(conf: Conf, rep: dict) -> None:
    """본문에 로컬 경로만 있고 첨부가 없는 보고를 로그로 경고(접수 시점 경고와 같은 판정). 본문 첫 전송 때 1번"""
    if found := hub_report.unattached_paths(rep["text"], rep["files"]):
        log(conf, f"경고: 보고 {rep['id']} 본문에 로컬 경로({', '.join(found[:3])})만 있고 첨부 없음 — hub_report.py --file 로 첨부")


def safe_text(text: str) -> str:
    """경고 문구의 로컬 경로를 확장자 없는 파일 이름으로 바꿈. 경로가 든 경고는 알림 스크립트의 경로 검사에 걸려 경고가 안 나감(검사 예외 없이 문구로 해결)"""
    for p in sorted(set(hub_report.local_paths(text)), key=len, reverse=True):
        text = text.replace(p, os.path.splitext(os.path.basename(p))[0] or "파일")
    return text


def warn_stop(conf: Conf, rep: dict, st: dict, why: str, permanent: "bool | None", deadline: float) -> None:
    """재시도 중단 경고 1건(원인 + 조치). 원래 주제 스레드가 있으면 그 답글, 없으면(결정 카드 등) DM 새 글"""
    label = hub_report.KINDS[rep["kind"]][1]
    thread = rep.get("thread") or st["topics"].get(topic_key(rep), {}).get("ts", "")
    if permanent is None:  # 분류를 저장하기 전 기록: 입력 오류로 단정하지 않음
        cause = "원인 미확인(이전 기록)" + (f" — {why}" if why else "")
    else:
        cause = f"입력 오류(재시도해도 같은 결과) — {why}" if permanent else f"{conf.fail_limit}회 연속 전송 실패 — {why}"
    cause = board_cards.DOC_SLASH_JOIN.sub("/", safe_text(cause))  # 원인에 섞인 ' / ' 가 경고 자신을 줄 검사에 걸리게 하지 않음
    msg = (f"허브 보고 전송 중단\n\n- 무엇: {rep['hub']} {label} 보고 {rep['id']} 재시도 중단\n"
           f"- 원인: {cause}\n- 조치: 보고를 고쳐 hub_report.py add 로 다시 기록")
    run_notify(conf, ["--tag", rep["hub"], "--kind", "warn", "--from", "report_sender", "--subject", rep["id"], "--state", "stopped"]
               + (["--thread", thread] if thread else []) + [msg], deadline)
    try:  # 보낸 허브가 채팅을 안 봐도 알게 그 허브 받은 편지함에도 남김(main_inbox.py read --box <허브>)
        main_inbox.append("other", msg, "report_sender", ref=rep["id"], box=rep["hub"])
    except (OSError, ValueError) as e:
        log(conf, f"전송 중단 허브 알림 실패 보고 {rep['id']}: {e}")


def incident(kind: str, cause: str, **fields) -> None:
    """사건 자동 기록(작업판 incidents.jsonl, 형식은 board/lib/incident.py). 작업판이 없거나 못 써도 전송 흐름은 그대로"""
    path = os.environ.get("BOARD_INCIDENTS") or ""
    tmp = os.path.realpath(tempfile.gettempdir()) + os.sep
    if not path and any(os.path.realpath(p).startswith(tmp) for p in (os.environ.get("LRM_HUB_DIR") or HUB_DIR, fields.get("state") or "/")):
        return  # 임시 작업 폴더 = 시험. unittest 를 run.sh 없이 돌리면 가짜 실패가 실제 사건 기록에 섞였음(12-02 83건)
    if not path:
        board = os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board")
        path = os.path.join(board, "incidents.jsonl") if os.path.isdir(board) else ""
    if not path:
        return
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), "kind": kind, "cause": safe_text(cause)[:500],
           "source": "report_sender", **fields}
    try:
        with open(path, "a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def stop_report(conf: Conf, rep: dict, st: dict, why: str, permanent: bool, deadline: float) -> None:
    """보고를 재시도 대상에서 빼고(bad) 경고 1건. 경고 전송이 실패하면 다음 회차에 경고만 다시 시도"""
    st["bad"][rep["id"]] = int(time.time())
    rs = st["reports"].setdefault(rep["id"], {})
    rs["error"], rs["stop_permanent"] = why, permanent  # 경고 재시도에도 같은 원인 분류를 쓰도록 저장
    if permanent:
        rs["tell"] = 0  # 코디네이터 통보 시도 횟수. 통보가 끝나면 지움
    save_state(conf.state, st)
    incident("report_stopped", ("입력 오류: " if permanent else f"{conf.fail_limit}회 연속 실패: ") + str(why),
             hub=rep.get("hub", ""), report=rep.get("id", ""), state=conf.state)
    warn_pending(conf, rep, st, deadline)


def tell_hub(hub: str, text: str) -> str:
    """보고를 올린 허브의 코디네이터 창에 한 줄 전송. 입력 칸에 쓰던 글·확인 창이 있으면 보내지 않음(다음 회차 재시도)"""
    import card_actions  # 함수 안 import: 통보할 거부가 있을 때만 터미널 전송 모듈을 읽음
    return card_actions.deliver(hub, text, hold=card_actions.screen_hold_of)[0]


def tell_within(tell: Callable, hub: str, text: str) -> str:
    """TELL_S 안에 끝난 전송 상태. 넘으면 'late' — 창 조회 단계에서 느린 것일 수 있어 LATE_LIMIT 회까지 재시도"""
    got = ["late"]

    def work():
        try:
            got[0] = tell(hub, text)
        except Exception as err:  # noqa: BLE001 — 통보 실패가 보고 전송 회차를 막지 않게
            got[0] = type(err).__name__
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(TELL_S)
    return got[0]


def tell_stops(conf: Conf) -> None:
    """영구 거부를 올린 코디네이터에게 통보. 회차당 1건, fail_limit 회까지. orca 가 시간 초과로 끝낸 전송(unknown)은 닿았을 수 있어 다시 안 보내고,
    TELL_S 안에 안 끝난 전송(late)은 LATE_LIMIT 회에서 그침.
    기본 outbox 가 아니면 tell 을 준 경우만 동작: 시험·복사 설치가 실제 창에 쓰지 않게"""
    live = os.path.realpath(conf.outbox) == os.path.realpath(os.path.expanduser(f"~/.config/lrm-hubs/{hub_report.OUTBOX_NAME}"))
    tell = conf.tell or (tell_hub if live else None)
    if not tell:
        return
    try:
        st = load_state(conf.state)
        reports = hub_report.read_outbox(conf.outbox)
    except (StateCorrupt, hub_report.ReportError):
        return
    rep = next((r for r in reports if "tell" in st["reports"].get(r["id"], {})), None)
    if not rep:
        return
    rs = st["reports"][rep["id"]]
    rs["tell"] += 1
    save_state(conf.state, st)  # 전송 중 죽어도 횟수가 남아 무한 반복하지 않음
    why = " ".join(safe_text(str(rs.get("error", ""))).split())
    status = tell_within(tell, rep["hub"], STOP_TELL.format(id=rep["id"], label=hub_report.KINDS[rep["kind"]][1], why=why))
    if status == "late":
        rs["tell_late"] = rs.get("tell_late", 0) + 1
    if status in ("sent", "unknown") or rs["tell"] >= conf.fail_limit or rs.get("tell_late", 0) >= LATE_LIMIT:
        del rs["tell"]
        rs.pop("tell_late", None)
    save_state(conf.state, st)
    log(conf, f"거부 통보 {rep['id']} {rep['hub']}: {status}")


def warn_pending(conf: Conf, rep: dict, st: dict, deadline: float) -> None:
    if rep["id"] in st["warned"]:
        return
    rs = st["reports"].get(rep["id"], {})
    try:
        warn_stop(conf, rep, st, rs.get("error", ""), rs.get("stop_permanent"), deadline)  # 키 없는 옛 상태는 분류 불명(None)
        st["warned"][rep["id"]] = int(time.time())
        save_state(conf.state, st)
    except NotifyError as e:
        log(conf, f"전송 중단 경고 실패(다음 회차에 재시도) 보고 {rep['id']}: {safe_text(str(e))[:200]}")


def hold_report(conf: Conf, rep: dict, st: dict, why: str, deadline: float, held: bool = True) -> None:
    """카드 칸이 비어 보고를 보류(held=False 면 보류 없이 보내면서 알림만). 카드당 하루 1회 그 허브에 원인·조치 경고(실패하면 다음 회차에 다시)"""
    card = card_of(rep)
    if time.time() - st["card_warn"].get(card, 0) < CARD_WARN_INTERVAL_S:
        return
    head, state = ("허브 보고 대기", "held") if held else ("허브 보고 카드 칸 안내", "sent")
    what = f"{rep['hub']} 보고 {rep['id']} 전송 대기(카드 {card})" if held else f"{rep['hub']} 보고 {rep['id']} 은 칸이 빈 채 전송됨(카드 {card})"
    msg = f"{head}\n\n- 무엇: {what}\n- 원인: {why.split(' — ')[0]}\n- 조치: {why.split(' — ', 1)[-1]}"
    try:
        run_notify(conf, ["--tag", rep["hub"], "--kind", "warn", "--from", "report_sender", "--subject", card, "--state", state, msg], deadline)
    except NotifyError:
        return
    st["card_warn"][card] = int(time.time())
    save_state(conf.state, st)


def input_error(rep: dict) -> str:
    """전송 전에 알 수 있는 영구 오류(접수 시점 검사와 같은 규칙). 없으면 빈 문자열"""
    if rep["kind"] == "decide" and not hub_report.DECISION_ID_RE.fullmatch(rep["decision_id"]):
        return hub_report.DECISION_ID_ERR
    if rep["kind"] == "decide" and not rep["files"] and not rep.get("no_doc"):
        return hub_report.NO_DOC_ERR  # 접수 규칙 이전에 쌓인 기록
    return hub_report.path_problem(rep["text"], rep["files"])


def log(conf: Conf, line: str) -> None:
    with contextlib.suppress(OSError):
        with open(conf.log, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")


def run(conf: Conf, dry: bool = False, boards: bool = False) -> dict:
    """한 회차. {'status': idle|done|partial|busy, 'sent': n, 'failed': n, 'pending': n, 'lines': [처리 로그]}"""
    out = {"status": "idle", "sent": 0, "failed": 0, "pending": 0, "lines": []}
    deadline = time.monotonic() + conf.budget_s  # 회차 공통 시간 예산. 경고·주제·본문·진행 줄 전송이 모두 이 안에서 끝남
    if dry:
        return _round(conf, out, True, deadline, boards)
    with exclusive(conf.state) as got:
        if not got:
            out["status"] = "busy"
            return out
        out = _round(conf, out, False, deadline, boards)
        tell_stops(conf)
        return out


def halt(conf: Conf, err: StateCorrupt, out: dict, dry: bool, deadline: float) -> dict:
    """상태 파일을 못 읽음. 전송을 멈추고 복구 안내를 돌려줌. 메인 경고는 같은 손상 상태에 1번만"""
    out.update(status="halted", error=f"상태 파일 {err} — {conf.state}",
               guide="내용을 확인해 고치거나, 이미 올라간 보고가 다시 올라가도 괜찮으면 파일을 지운 뒤 다시 실행")
    marker = conf.state + ".warned"
    sig = state_signature(conf.state)
    if dry or read_text(marker) == sig:
        return out
    incident("report_stopped", f"상태 파일 {err}", state=conf.state)
    msg = f"허브 보고 전송 중단\n\n- 원인: 상태 파일 {err}\n- 결과: 보고 전송 멈춤(같은 보고 재게시 방지)\n- 조치: {out['guide']}"
    try:
        run_notify(conf, ["--kind", "warn", "--from", "report_sender", "--state", "halted", msg], deadline)  # 회차 공통 deadline 을 지킴
        with open(marker, "w", encoding="utf-8") as f:
            f.write(sig)
    except (NotifyError, OSError):
        pass  # 경고가 안 나가면 다음 회차에 다시 시도
    return out


def read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def quarantine(conf: Conf, bad: list, st: dict, dry: bool) -> int:
    """형식이 깨진 outbox 줄을 <outbox>.corrupt 로 한 번만 옮겨 적고(상태에 해시 기록) 건수를 돌려줌. outbox 자체는 고치지 않음"""
    fresh = [ln for ln in bad if hashlib.sha1(ln.encode("utf-8")).hexdigest()[:12] not in st["bad"]]
    if fresh and not dry:
        with contextlib.suppress(OSError):
            fd = os.open(conf.outbox + ".corrupt", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("".join(ln + "\n" for ln in fresh))
            for ln in fresh:
                st["bad"][hashlib.sha1(ln.encode("utf-8")).hexdigest()[:12]] = int(time.time())
            save_state(conf.state, st)
            log(conf, f"불량 보고 {len(fresh)}건 격리 → {conf.outbox}.corrupt")
    return len(bad)


LOCK_POLL_S = 0.02


@contextlib.contextmanager
def try_lock(path: str, deadline: float):
    """배타 잠금을 deadline 안에서만 비차단으로 시도. 잡으면 True, 못 잡으면 False(대기 무기한 금지)"""
    lock = None
    try:
        lock = open(path + ".lock", "a")
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() + LOCK_POLL_S >= deadline:
                    yield False
                    return
                time.sleep(LOCK_POLL_S)
        yield True
    except OSError:
        yield False
    finally:
        if lock is not None:
            lock.close()


def repair_outbox(conf: Conf, deadline: float) -> None:
    """읽기 전에 잠금 아래에서 끝줄 개행 복구(정상 JSON 끝 개행 누락·잘린 줄 격리). 남은 예산 안에서 잠금을 못 잡거나 복구가 실패하면
    다음 회차로 미룸(개행 없는 끝줄은 읽지 않으므로 보고가 사라지지 않음)"""
    if not os.path.exists(conf.outbox):
        return
    with try_lock(conf.outbox, deadline) as got:
        if not got:
            log(conf, "outbox 끝줄 복구 보류: 잠금 대기 예산 초과")
            return
        try:
            hub_report.repair_tail(conf.outbox)
        except hub_report.ReportError as err:
            log(conf, f"outbox 끝줄 복구 실패: {err}")


def _round(conf: Conf, out: dict, dry: bool, deadline: float, boards=False) -> dict:
    if not dry:
        repair_outbox(conf, deadline)
    bad = []
    reports = hub_report.read_outbox(conf.outbox, bad)
    try:
        st = load_state(conf.state)
    except StateCorrupt as err:
        return halt(conf, err, out, dry, deadline)
    try:
        check_consistency(st, reports)
    except StateCorrupt as err:
        return halt(conf, err, out, dry, deadline)
    out["bad"] = quarantine(conf, bad, st, dry)
    if not dry:
        for r in reports:  # 중단됐지만 경고가 안 나간 보고
            if r["id"] in st["bad"] and r["id"] not in st["warned"] and not st["reports"].get(r["id"], {}).get("sent"):
                warn_pending(conf, r, st, deadline)
    if not dry:
        gc_staged(conf)
    todo = [r for r in reports if not st["reports"].get(r["id"], {}).get("sent") and r["id"] not in st["bad"]]
    out["pending"] = len(todo)
    todo = send_batches(conf, todo, st, out, dry, deadline)
    if not todo:
        if not dry:
            retry_attach(conf, st, deadline)
        if boards:
            out["lines"].extend(refresh_boards(conf, st, deadline, dry))
        return out
    if dry:
        out["status"] = "dry-run"
        out["lines"] = [f"전송 예정 {r['id']} {r['hub']} {r['kind']} → {'결정 카드' if r['kind'] == 'decide' else '주제 ' + topic_key(r)}" for r in todo]
        if boards:
            out["lines"].extend(refresh_boards(conf, st, deadline, True))
        return out
    blocked = set()  # 앞 보고가 실패한 주제는 순서가 바뀌지 않게 이번 회차에 건너뜀
    tried = 0
    ordered = decisions_first(todo, st)
    for pos, rep in enumerate(ordered):
        key = topic_key(rep)
        if key in blocked:
            continue  # 건너뛴 보고는 시도 건수에 세지 않음(막힌 주제가 다른 주제를 굶기지 않게)
        if tried >= conf.max_per_run or (tried and time.monotonic() >= deadline):
            break  # 예산이 끝난 뒤에는 조회만 하고 못 보내므로 다음 보고를 시작하지 않음
        fails = st["reports"].setdefault(rep["id"], {})
        if fails.get("next_at", 0) > time.time():
            blocked.add(key)  # 대기 중. 같은 주제의 뒤 보고도 순서 유지를 위해 함께 대기
            continue
        bad_input = input_error(rep)
        gap = "" if bad_input else card_problem(conf, rep, st)
        if gap:
            blocked.add(key)  # 순서 유지를 위해 같은 주제의 뒤 보고도 함께 보류
            out["held"] = out.get("held", 0) + 1
            hold_report(conf, rep, st, gap, deadline)
            line = f"보류 {rep['id']} {rep['hub']} {rep['kind']}: {gap}"
            out["lines"].append(line)
            log(conf, line)
            continue
        notice = "" if bad_input else why_notice(conf, rep, st)
        tried += 1
        if bad_input or fails.get("fails", 0) >= conf.fail_limit:  # 접수 전 쌓인 영구 오류·상한 초과 기록은 호출 없이 중단
            why = bad_input or fails.get("error", "재시도 상한 초과")
            stop_report(conf, rep, st, why, bool(bad_input), deadline)
            drop_staged(conf, rep)
            out["stopped"] = out.get("stopped", 0) + 1
            line = f"중단 {rep['id']} {rep['hub']} {rep['kind']}: {why}"
            out["lines"].append(line)
            log(conf, line)
            continue
        try:
            defer = rep["kind"] == "decide" and any(topic_key(r) != key and card_waiting(r, st) for r in ordered[pos + 1:])  # 첨부가 뒤 카드의 예산을 다 쓰지 않게
            res = deliver(conf, rep, st, deadline, defer)
            if "derived" not in fails:  # 딸린 파일을 만들 원본이 필요하면 그때까지 둠
                drop_staged(conf, rep)
        except NotifyError as err:
            if not err.counts:
                blocked.add(key)
                continue
            fails["fails"], fails["error"] = fails.get("fails", 0) + 1, str(err)
            fails["next_at"] = int(time.time() + min(conf.backoff_s * 2 ** (fails["fails"] - 1), BACKOFF_MAX_S))
            blocked.add(key)
            if err.permanent or fails["fails"] >= conf.fail_limit:
                stop_report(conf, rep, st, str(err), err.permanent, deadline)
                drop_staged(conf, rep)
                out["stopped"] = out.get("stopped", 0) + 1
                line = f"중단 {rep['id']} {rep['hub']} {rep['kind']} {fails['fails']}회째({'영구' if err.permanent else '상한'}): {err}"
            else:
                save_state(conf.state, st)
                out["failed"] += 1
                line = f"실패 {rep['id']} {rep['hub']} {rep['kind']} {fails['fails']}회째: {err}"
        else:
            out["sent"] += 1
            if notice:  # 전송이 성공한 뒤에만 안내(실패하면 안내만 먼저 나가는 일 없음. 다음 회차에 같은 조건이면 다시 판정)
                hold_report(conf, rep, st, notice, deadline, held=False)
            line = (f"전송 {rep['id']} {rep['hub']} {rep['kind']} → "
                    + (f"결정 카드 {res['body_ts']}" if rep["kind"] == "decide" else f"주제 {key} 스레드 {res['topic_ts']} 답글 {res['body_ts']}")
                    + (f" · 진행 줄 {res['line_ts']}" if res["line_ts"] else " · 진행 줄 없음(스레드 지정)" if res.get("pinned") else " · 진행 줄 생략"))
        out["lines"].append(line)
        log(conf, line)
    out["status"] = "partial" if out["failed"] else "done"
    retry_attach(conf, st, deadline)
    if boards:
        out["lines"].extend(refresh_boards(conf, st, deadline))
    return out


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"오류: {message} — --help 참고\n")
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    p = Parser(
        prog="report_sender.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="outbox 의 미전송 허브 보고를 Slack 주제 스레드에 올리고 진행 스레드에 한 줄 + 링크를 남김.",
        epilog="예:\n  report_sender.py --once --dry-run   # 보낼 보고만 출력(전송·상태 저장 없음)\n  report_sender.py --once             # 실제 전송(보통 slack_poll.sh 회차 끝에서 호출)\n"
               "환경: LRM_HUB_DIR, LRM_REPORT_OUTBOX, LRM_REPORT_STATE, LRM_REPORT_NOTIFY, LRM_LEDGER, LRM_LEDGER_STATE, LRM_REPORT_BUDGET_S\n"
               "종료 코드: 0 성공(처리할 것 없음·busy 포함), 1 일부 전송 실패(재시도 대상), 2 설정·인자 오류·상태 파일 손상(전송 중단)")
    p.add_argument("--once", action="store_true", required=True, help="한 회차 처리 후 종료(필수)")
    p.add_argument("--dry-run", action="store_true", help="전송·상태 저장 없이 보낼 보고만 출력")
    p.add_argument("--json", action="store_true", help="결과를 JSON 한 줄로 출력")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        res = run(Conf(batch=batch_table()), args.dry_run, boards=True)
    except hub_report.ReportError as err:
        sys.stderr.write(f"오류: {err}\n")
        return err.code
    if res["status"] == "halted":
        sys.stderr.write(f"오류: {res['error']} — {res['guide']}\n")
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        return 2
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for ln in res["lines"]:
            print(ln)
        print(f"전송기: {res['status']} · 전송 {res['sent']} · 실패 {res['failed']} · 중단 {res.get('stopped', 0)} · 보류 {res.get('held', 0)} · 대기 {res['pending']}")
    return 1 if res["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
