#!/usr/bin/env python3
"""QA 수정 실행기: 수정 큐(qa/fix-queue.jsonl)에서 티켓을 하나씩 꺼내 기능 코디네이터(feature_open.sh)로 수정 작업을 엶.

모드 파일(기본 작업 폴더 qa-fix.mode): off | dry | on. 파일이 없거나 값이 이상하면 off.
  off  아무것도 안 함(정책 표도 읽지 않음).
  dry  실행 없이 '보냈다면'(would_send, 만들었을 인자 포함)만 qa/fix-log.jsonl 에 기록. 스크립트·Jira·Slack 은 건드리지 않음.
  on   feature_open.sh 를 --json 으로 호출(launch 주입점). 성공이면 started 로 기록하고 QA 스레드에 '수정 담당 배정' 알림(notify 주입점).
인자는 티켓 키와 정책 표의 고정 문구뿐이라 제보 본문이 들어가지 않음(코디네이터가 Jira 에서 읽음). --skip 은 주지 않아 이해·계획 문서와 검수를 그대로 거침.
상한·제한 시간·동시 허브 수·프로젝트·기준 브랜치·문구는 qa-fix-policy.tsv 한 곳(코드에 숫자 없음).
판정 순서(항목마다): 티켓 키 형식 → 제외 조건 → 허용 범위(영역·증상·파일 수) → 이미 처리·재시도 상한 → 동시 허브 상한 → 하루 상한 → dry 기록 | on 실행.
큐는 추가만 하고 지우지 않음. 처리 여부는 기록 파일로 판단함(같은 모드의 기록만 봄: dry 의 would_send·excluded 가 on 의 착수·재판정·알림을 막지 않음).
파일 수(allow_max_files) 한계: qa_bot 큐에는 바꿀 파일 수가 없음(제보 시점엔 모름. 제보의 files 는 Slack 첨부라 다른 값).
  큐 항목에 files 가 있으면 0 이상 정수만 판정하고 그 밖의 형은 excluded. 없으면 통과시키고 착수 지시(goal_tpl {max_files})의 상한으로 막음.
허브가 끝나면 `qa_fix.py --close <티켓>` 으로 closed 를 기록해 동시 허브 수에서 뺌.
제한 시간 초과는 허브가 이미 생겼을 수 있어 failed 에 허브 이름(lib/hub_name.tpl, feature_open·close 와 같은 틀)을 남기고 closed 전까지 동시 허브 수에 셈.
  단 timeout_hold_hours 가 지났고 허브 작업 공간(<ws_root>/<허브 이름>)이 실제로 없을 때만 빼냄. 작업 공간 상위를 못 찾으면 빼지 않음(상한 쪽으로 안전).
  ws_root 는 feature_open.sh 와 같은 순서로 찾음: 환경 WS_ROOT → feature_projects.tsv(LRM_FEATURE_PROJECTS) 의 project 행. 알림에 닫는 방법(timeout_note)을 실음.
상한 정지 때 닫을 대상(open)은 이번 회차 기록까지 합친 현재 열린 허브 집합. stop_notify=on 이면 기다리는 티켓 스레드에 정지 사유·닫을 대상을 알림(같은 사유 하루 1회).
열린 허브 판정: 티켓별 마지막 사건(시각 → 기록 순서)이 started·허브 남긴 failed 면 열림, closed 면 닫힘.
feature_close.sh 는 `--close-hub <허브 폴더 이름>` 을 부름: started 기록의 hub 로 티켓을 찾고, 없으면 파일을 건드리지 않음.

환경: LRM_HUB_DIR 작업 폴더 · LRM_QA_FIX_MODE 모드 파일 · LRM_QA_FIX_POLICY 정책 표 · LRM_QA_FIX_NOW 현재 시각 epoch 초(시험용)
종료 코드: 0 성공(off·상한 정지 포함), 1 정책 표·파일 읽기 쓰기 실패, 2 인자 오류
"""
import argparse
import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_core  # noqa: E402
import qa_policy  # noqa: E402
import qa_relay  # noqa: E402

OFF, DRY, ON = "off", "dry", "on"
MODES = (OFF, DRY, ON)
KEY_RE = qa_core.KEY_RE
QUEUE, LOG = "fix-queue.jsonl", "fix-log.jsonl"
NUMBER_KEYS = ("daily_max", "retry_max", "timeout_min", "summary_max", "images_max", "hubs_open_max", "allow_max_files",
               "timeout_hold_hours")
TEXT_KEYS = ("feature_script", "project", "base", "type", "name_tpl", "slug_tpl", "goal_tpl", "verify_tpl", "out_tpl",
             "timeout_note", "timeout_reason", "bad_files_reason", "stop_notify", "stop_note")
OPTIONAL_KEYS = {"ticket_tpl": "{key}", "repo": ""}  # GitHub 트래커: 키(AA-12)를 feature_open.sh 형식(#12)으로, REPO 로 게임 저장소 지정
STARTED, FAILED = "started", "failed"
FAILED_KIND = "수정 작업 실패"
HUB_TPL = os.path.join(os.path.dirname(os.path.realpath(__file__)), "lib", "hub_name.tpl")
PROJECTS = os.environ.get("LRM_FEATURE_PROJECTS") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "feature_projects.tsv")
EXIT_KINDS = {1: "단계 실패", 2: "인자 오류", 3: "환경 오류"}  # feature_open.sh 종료 코드 → 사유 종류. 상세는 기록에 안 남김


@dataclass
class Outcome:
    """feature_open.sh --json 결과 요약. 허브 이름·브랜치는 기록용, 실패는 사유 종류(kind)만"""
    status: str
    kind: str = ""
    hub: str = ""  # 허브 폴더 이름(경로 아님)
    branch: str = ""
    state: str = ""  # 기능 카드가 새로 생겼는지 재사용인지(epic_state)

    @property
    def ok(self) -> bool:
        return self.status == STARTED

    @classmethod
    def from_run(cls, rc: int, stdout: str) -> "Outcome":
        if rc != 0:
            return cls(FAILED, EXIT_KINDS.get(rc, f"종료 {rc}"))
        for ln in reversed((stdout or "").strip().splitlines()):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if isinstance(d, dict) and "hub" in d:
                return cls(STARTED, hub=os.path.basename(str(d.get("hub") or "").rstrip("/")),
                           branch=str(d.get("branch") or ""), state=str(d.get("epic_state") or ""))
        return cls(FAILED, "결과 형식 오류")


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def read_mode(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            mode = f.read().strip().lower()
    except OSError:
        return OFF
    return mode if mode in MODES else OFF


def build_args(pol: "Policy", key: str, row: dict = None) -> list:
    """feature_open.sh 인자. 티켓 키·QA 스레드 ID·정책 표 문구만 쓰고 --skip 은 주지 않음"""
    v = {"key": key, "key_lower": key.lower(), "num": key.rpartition("-")[2], "thread": str((row or {}).get("channel", "")),
         "max_files": pol.n["allow_max_files"]}
    t = pol.t
    project = [] if t["project"] == "-" else ["--project", t["project"]]  # '-': 표 없는 이전 feature_open.sh(REPO 환경으로 저장소 지정)
    return [os.path.expanduser(t["feature_script"]), *project, "--ticket", t["ticket_tpl"].format(**v), "--base", t["base"], "--type", t["type"],
            "--name", t["name_tpl"].format(**v), "--slug", t["slug_tpl"].format(**v), "--goal", t["goal_tpl"].format(**v),
            "--verify", t["verify_tpl"].format(**v), "--out", t["out_tpl"].format(**v), "--json"]


def hub_name(pol: "Policy", key: str) -> str:
    """feature_open.sh 가 만드는 허브 폴더 이름(slug_tpl → lib/hub_name.tpl)"""
    return pol.hub_tpl.format(slug=pol.t["slug_tpl"].format(key=key, key_lower=key.lower()))


def run_feature(job: dict) -> Outcome:
    """launch 기본 구현. 인자 목록으로 직접 실행(셸 없음). 시간 초과는 TimeoutExpired 로 올림"""
    env = dict(os.environ, REPO=os.path.expanduser(job["repo"])) if job.get("repo") else None
    res = subprocess.run(job["args"], capture_output=True, text=True, timeout=job["timeout_s"], env=env)
    return Outcome.from_run(res.returncode, res.stdout)


class Policy:
    def __init__(self, path: str) -> None:
        raw = qa_policy.Policy(path)
        self.n = {k: raw.num(k) for k in NUMBER_KEYS}
        self.t = {k: raw.text(k) for k in TEXT_KEYS}
        try:
            with open(HUB_TPL, encoding="utf-8") as f:
                self.hub_tpl = f.read().strip()
        except OSError as err:
            raise qa_policy.PolicyError(f"허브 이름 틀 읽기 실패({err.strerror}) — {HUB_TPL}") from None
        self.t.update({k: (raw.items(k) or [d])[0] for k, d in OPTIONAL_KEYS.items()})
        self.bad_symptoms, self.bad_areas = set(raw.items("exclude_symptom")), set(raw.items("exclude_area"))
        self.ok_symptoms, self.ok_areas = set(raw.items("allow_symptom")), set(raw.items("allow_area"))

    def ws_root(self) -> str:
        """허브 작업 공간 상위 폴더. feature_open.sh 와 같은 순서(WS_ROOT → 프로젝트 표). 못 찾으면 빈 문자열"""
        if os.environ.get("WS_ROOT"):
            return os.environ["WS_ROOT"]
        try:
            with open(PROJECTS, encoding="utf-8") as f:
                for ln in f:
                    cells = ln.rstrip("\n").split("\t")
                    if not ln.startswith("#") and len(cells) >= 7 and cells[0] == self.t["project"]:
                        return os.path.expanduser(cells[2])
        except OSError:
            pass
        return ""

    def hub_gone(self, key: str) -> bool:
        """허브 작업 공간이 확실히 없을 때만 True. 상위 폴더를 못 찾거나 없으면 False(만료하지 않음)"""
        root = self.ws_root()
        return bool(root) and os.path.isdir(root) and not os.path.lexists(os.path.join(root, hub_name(self, key)))

    def excluded(self, row: dict) -> str:
        """제외 조건 먼저, 다음 허용 범위. 허용 목록은 빈 목록이면 전부 막음(좁은 범위만 자동 착수)"""
        syms = set(row.get("symptoms") or [])
        sym = sorted(self.bad_symptoms & syms)
        if sym:
            return f"증상 {','.join(sym)}"
        if row.get("area") in self.bad_areas:
            return f"영역 {row['area']}"
        if row.get("area") not in self.ok_areas:
            return f"허용 밖 영역 {row.get('area') or '없음'}"
        out = sorted(syms - self.ok_symptoms)
        if out or not syms:
            return f"허용 밖 증상 {','.join(out) or '없음'}"
        if "files" not in row:
            return ""
        files = row["files"]
        if type(files) is not int or files < 0:  # bool·"12"·12.0·목록이 상한 검사를 건너뛰지 않게
            return self.t["bad_files_reason"]
        if files > self.n["allow_max_files"]:
            return f"파일 {files}개 상한 초과"
        return ""


class Round:
    """회차 1번. 큐·기록 파일을 읽고 항목별로 판정함. launch(job)→Outcome·notify(Notifier)는 on 모드의 주입점"""

    def __init__(self, root: str, policy: Policy, mode: str, now: float, launch=None, notify=None) -> None:
        self.dir = os.path.join(root, "qa")
        self.queue, self.log = os.path.join(self.dir, QUEUE), os.path.join(self.dir, LOG)
        self.policy, self.mode, self.now, self.launch, self.notify = policy, mode, now, launch, notify
        self.day = datetime.date.fromtimestamp(now).isoformat()
        self.out = {"mode": mode, "items": [], "stopped": ""}
        self.new = []  # 이번 회차 기록. 열린 허브 집합을 현재 기준으로 다시 셈

    def rows(self, path: str) -> list:
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def write(self, event: str, key: str = "", **kw) -> None:
        row = {"event": event, "key": key, "mode": self.mode, "day": self.day, "at": int(self.now), **kw}
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.new.append(row)
        self.out["items"].append({k: v for k, v in row.items() if k in ("event", "key", "reason")})

    def pending(self, key: str, past: list) -> bool:
        mine = [r for r in past if r.get("key") == key and r.get("mode") == self.mode]
        if self.mode == DRY:
            return not any(r["event"] == "would_send" for r in mine)
        if any(r["event"] == STARTED for r in mine):  # 이미 열린 티켓은 다시 시도로 세지 않음
            return False
        return sum(r["event"] == "send" for r in mine) < 1 + self.policy.n["retry_max"]

    def run(self) -> dict:
        os.makedirs(self.dir, exist_ok=True)
        with open(self.log + ".lock", "w") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.out["stopped"] = "다른 실행기가 실행 중"
                return self.out
            self.loop()
        return self.out

    def loop(self) -> None:
        past, seen = self.rows(self.log), set()
        sent_today = sum(r["event"] in ("would_send", "send") and r.get("mode") == self.mode and r.get("day") == self.day for r in past)
        skipped = {r["key"] for r in past if r["event"] in ("excluded", "invalid") and r.get("mode") == self.mode}
        for row in self.rows(self.queue):
            key = str(row.get("key", ""))
            if key in seen or key in skipped:
                continue
            seen.add(key)
            if not KEY_RE.match(key):
                self.write("invalid", key[:40], reason="티켓 키 형식 아님")
                continue
            why = self.policy.excluded(row)
            if why:
                self.write("excluded", key, reason=why)
                self.tell("excluded", row, why)
                continue
            if not self.pending(key, past):
                continue
            hubs = self.open_now(past) if self.mode == ON else []
            if len(hubs) >= self.policy.n["hubs_open_max"]:
                self.out["open"] = hubs  # 닫을 대상(--close <티켓>)
                return self.stop("동시 허브 상한 도달", row, past, hubs)
            if sent_today >= self.policy.n["daily_max"]:
                return self.stop("하루 상한 도달", row, past, hubs)
            args = build_args(self.policy, key, row)
            if self.mode == DRY:
                self.write("would_send", key, args=args[1:], timeout_min=self.policy.n["timeout_min"],
                           symptoms=row.get("symptoms"), area=row.get("area"))
                sent_today += 1
            elif self.launch is None:
                self.out["stopped"] = "실행기 없음"
                return
            else:
                sent_today += 1
                self.execute(key, args, row)

    def open_now(self, past: list) -> list:
        """지난 기록 + 이번 회차 기록 기준 열린 허브(같은 회차 재시도 성공도 한 티켓 1개)"""
        return open_hubs(past + self.new, self.now, self.policy.n["timeout_hold_hours"] * 3600, self.policy.hub_gone)

    def stop(self, why: str, row: dict, past: list, hubs: list) -> None:
        """정지 사유 기록. stop_notify=on 이면 기다리는 티켓 스레드에 같은 사유 하루 1회 알림"""
        self.out["stopped"] = why
        if self.mode != ON or self.notify is None or self.policy.t["stop_notify"] != ON:
            return
        if any(r.get("event") == "stop_notified" and r.get("reason") == why and r.get("day") == self.day for r in past + self.new):
            return
        self.write("stop_notified", str(row.get("key", "")), reason=why)
        note = self.policy.t["stop_note"].format(reason=why, keys=", ".join(hubs) or "없음")
        try:
            self.notify.stopped(row, why, note)
        except Exception as err:
            self.write("notify_failed", str(row.get("key", "")), reason=type(err).__name__)

    def execute(self, key: str, args: list, row: dict) -> None:
        """시도 1회를 send 로 먼저 기록하고 결과(started·failed)를 기록"""
        self.write("send", key)
        try:
            res = self.launch({"key": key, "args": args, "timeout_s": self.policy.n["timeout_min"] * 60, "repo": self.policy.t["repo"]})
        except (subprocess.TimeoutExpired, TimeoutError):
            why = self.policy.t["timeout_reason"]
            self.write("failed", key, reason=why, hub=hub_name(self.policy, key))
            self.tell("failed", row, why, self.policy.t["timeout_note"].format(key=key, hours=self.policy.n["timeout_hold_hours"]))
            return
        except Exception as err:  # 한 항목 실패가 회차 전체를 멈추지 않게. 종류만 기록
            self.write("failed", key, reason=type(err).__name__)
            self.tell("failed", row, type(err).__name__)
            return
        if res.ok:
            self.write(STARTED, key, hub=res.hub, branch=res.branch, epic_state=res.state)
            if row.get("chat") == "discord" and row.get("channel"):  # 스레드 답글을 이 허브로 전달(qa_relay)
                qa_relay.Routes(os.path.dirname(self.dir)).set(str(row["channel"]), res.hub, key)
            self.tell("started", row, res)
            return
        self.write("failed", key, reason=res.kind or FAILED_KIND)
        self.tell("failed", row, res.kind or FAILED_KIND)

    def tell(self, event: str, row: dict, arg, note: str = "") -> None:
        """알림은 on 모드에서만(dry 는 부작용 없음). 알림 오류가 회차를 멈추지 않게 함"""
        if self.mode != ON or self.notify is None:
            return
        try:
            if event == "started":
                self.notify.started(row)
            elif event == "failed":
                self.notify.failed(row, arg, note)
            else:
                self.notify.excluded(row, arg)
        except Exception as err:
            self.write("notify_failed", str(row.get("key", "")), reason=type(err).__name__)


def is_hub(r: dict) -> bool:
    """허브가 열렸거나 열렸을 수 있는 기록: started, 또는 허브 이름을 남긴 시간 초과 failed"""
    return r.get("event") == STARTED or (r.get("event") == FAILED and bool(r.get("hub")))


def open_hubs(past: list, now: float, hold_s: float, gone=lambda key: True) -> list:
    """열린 수정 허브의 티켓 키. 티켓별 마지막 사건으로 판정(먼저 찍힌 closed 가 나중 started 를 지우지 않게).
    시간 초과는 hold_s 가 지나고 gone(키)이 True 일 때만 빠짐"""
    last = {}
    for _, _, r in sorted((at(r), i, r) for i, r in enumerate(past)):
        if r.get("event") == "closed":
            last[r.get("key")] = None
        elif is_hub(r) and r.get("mode") == ON:
            last[r.get("key")] = r
    return sorted(k for k, r in last.items() if r and (r["event"] == STARTED or now - at(r) < hold_s or not gone(k)))


def at(r: dict) -> float:
    v = r.get("at")
    return v if type(v) in (int, float) else 0  # 깨진 기록이 정렬을 멈추지 않게


def run(root: str, mode_path: str, policy_path: str, now: float, launch=None, notify=None) -> dict:
    mode = read_mode(mode_path)
    if mode == OFF:
        return {"mode": OFF, "items": [], "stopped": ""}
    return Round(root, Policy(policy_path), mode, now, launch, notify).run()


def close(root: str, key: str, now: float) -> dict:
    if not KEY_RE.match(key):
        raise qa_policy.PolicyError("티켓 키 형식 아님")
    rnd = Round(root, None, ON, now)
    os.makedirs(rnd.dir, exist_ok=True)
    with open(rnd.log + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        rnd.write("closed", key)
    return rnd.out


def close_hub(root: str, hub: str, now: float) -> dict:
    """허브 이름으로 열린 수정 티켓을 찾아 closed 기록. 일치 없으면 읽기만 함(일반 기능 허브 종료에 부작용 없음)"""
    rnd = Round(root, None, ON, now)
    past = rnd.rows(rnd.log)
    hubs = {r["key"]: r.get("hub") for r in past if is_hub(r)}
    keys = [k for k in open_hubs(past, now, float("inf")) if hub and hubs.get(k) == hub]  # 점유 만료된 시간 초과도 닫음
    if not keys:
        return rnd.out
    with open(rnd.log + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        for key in keys:
            rnd.write("closed", key, hub=hub)
    return rnd.out


def make_notifier(root: str, mode_path: str):
    """on 모드에서만 토큰을 읽어 알림기를 만듦. 실패하면 알림 없이 진행(허브 열기가 알림 설정에 막히지 않게)"""
    if read_mode(mode_path) != ON:
        return None
    import qa_notify  # 알림 모듈은 slack_sdk 를 지연 import 하므로 off·dry 에는 영향 없음
    try:
        return qa_notify.build(root, lambda m: print(f"qa_fix: {m}", file=sys.stderr))
    except qa_notify.NotifyError as err:
        print(f"qa_fix: 알림 없이 진행 — {err}", file=sys.stderr)
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QA 수정 실행기(모드 파일 off|dry|on). 환경 변수는 파일 머리말 참고")
    ap.add_argument("--close", metavar="티켓", help="수정 허브가 끝난 티켓을 closed 로 기록(동시 허브 수에서 뺌)")
    ap.add_argument("--close-hub", metavar="허브", help="허브 폴더 이름으로 열린 수정 티켓을 찾아 closed 로 기록(feature_close.sh 가 부름)")
    args = ap.parse_args(argv)
    root = hub_dir()
    mode_path = os.environ.get("LRM_QA_FIX_MODE") or os.path.join(root, "qa-fix.mode")
    now = float(os.environ.get("LRM_QA_FIX_NOW") or time.time())
    try:
        if args.close:
            res = close(root, args.close, now)
        elif args.close_hub:
            res = close_hub(root, os.path.basename(args.close_hub.rstrip("/")), now)
        else:
            res = run(root, mode_path, qa_policy.default_path(root), now, launch=run_feature, notify=make_notifier(root, mode_path))
    except (qa_policy.PolicyError, OSError) as err:
        print(f"수정 실행기 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
