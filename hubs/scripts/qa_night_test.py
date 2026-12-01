#!/usr/bin/env python3
"""QA 야간 전체 시험: 가짜 제보 하나를 발급→큐→착수(dry)→draft PR 까지 흘려 보고, 단계별 결과를 아침 보고로 남김.

모드 파일(기본 작업 폴더 qa-night-test.mode): off | dry | on. 파일이 없거나 값이 이상하면 off.
  off  아무것도 안 함(정책 표도 읽지 않음).
  dry  Jira·PR·보고를 부르지 않고 가짜 키로 큐·착수 판정만 돌림. 보고 문장은 기록 파일에만 남김.
  on   Jira 발급(시험 라벨)·draft PR·hub_report 아침 보고를 실제로 부름. 정리는 닫기만(병합 없음).
착수 단계는 실제 수정 큐·기록을 건드리지 않게 임시 폴더에서 qa_fix 를 dry 로 1회 돌려 판정만 확인함(허용 범위 판정 포함).
값(창·라벨·문구·채널·저장소)은 qa-night-test.tsv 한 곳. Jira·PR·보고는 Ports 주입점(시험은 가짜).
기록: <작업 폴더>/qa/night-test.jsonl 한 줄 = 회차 1번.

환경: LRM_HUB_DIR 작업 폴더 · LRM_QA_NIGHT_MODE 모드 파일 · LRM_QA_NIGHT_POLICY 정책 표 · LRM_QA_FIX_POLICY 수정 정책 표 · LRM_QA_NIGHT_NOW 현재 시각 epoch 초(시험용)
종료 코드: 0 회차 끝(단계 실패·창 밖·off 포함), 1 정책 표·기록 파일 실패, 2 인자 오류
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_fix  # noqa: E402
import qa_policy  # noqa: E402

OFF, DRY, ON = "off", "dry", "on"
STAGES = ("report", "issue", "queue", "start", "pr")
STAGE_NAMES = {"report": "가짜 제보", "issue": "발급", "queue": "큐 기록", "start": "착수 판정", "pr": "draft PR"}
TEXT_KEYS = ("window", "ticket_label", "ticket_title", "ticket_body", "ticket_priority", "ticket_close_transition", "report_area",
             "report_symptom", "report_channel", "report_hub", "pr_title_prefix", "pr_base", "pr_branch_tpl", "pr_marker")
LOG = "night-test.jsonl"
DRY_KEY = "DRY-1"


class Policy:
    def __init__(self, path: str) -> None:
        raw = qa_policy.Policy(path)
        self.t = {k: raw.text(k) for k in TEXT_KEYS}
        self.t["pr_repo"] = (raw.items("pr_repo") or [""])[0]
        self.close_after = raw.num("pr_close_after_report") == 1
        try:
            start, end = (int(x) for x in self.t["window"].split("-"))
        except ValueError:
            raise qa_policy.PolicyError("정책 표 window 형식 오류(시작시-끝시)") from None
        self.start, self.end = start, end

    def in_window(self, now: float) -> bool:
        hour = datetime.datetime.fromtimestamp(now).hour
        return self.start <= hour < self.end if self.start <= self.end else (hour >= self.start or hour < self.end)


class Ports:
    """외부 호출 묶음. jira.create(title, body, priority, labels)→키 · jira.close(키) · pr.open(title, body, day)→url ·
    pr.close(url) · report(text)→None. dry 와 시험은 가짜를 넣음"""

    def __init__(self, jira=None, pr=None, report=None) -> None:
        self.jira, self.pr, self.report = jira, pr, report


class Night:
    def __init__(self, policy: Policy, fix_policy: str, ports: Ports, mode: str, now: float) -> None:
        self.p, self.fix_policy, self.ports, self.mode, self.now = policy, fix_policy, ports, mode, now
        self.day = datetime.date.fromtimestamp(now).isoformat()
        self.res = {s: None for s in STAGES}
        self.detail = {}
        self.key, self.url = "", ""

    def step(self, name: str, fn) -> bool:
        """앞 단계가 실패했으면 건너뜀(None 유지). 예외는 종류만 남김(응답 본문에 비밀 값이 섞일 수 있음)"""
        if any(self.res[s] is False for s in STAGES[:STAGES.index(name)]):
            return False
        try:
            self.detail[name] = fn() or ""
            self.res[name] = True
        except Exception as err:
            self.res[name] = False
            self.detail[name] = str(err) if isinstance(err, (qa_policy.PolicyError, RuntimeError)) else type(err).__name__
        return self.res[name]

    def row(self) -> dict:
        return {"key": self.key, "symptoms": [self.p.t["report_symptom"]], "area": self.p.t["report_area"],
                "reporter": self.p.t["ticket_label"], "qid": 0, "ts": "", "channel": "", "at": int(self.now)}

    def issue(self) -> str:
        if self.mode == DRY:
            self.key = DRY_KEY
            return "dry: 발급 안 함"
        t = self.p.t
        self.key = self.ports.jira.create(t["ticket_title"], t["ticket_body"], t["ticket_priority"], [t["ticket_label"]])
        return self.key

    def queue_and_start(self, root: str) -> None:
        os.makedirs(os.path.join(root, "qa"), exist_ok=True)
        with open(os.path.join(root, "qa", qa_fix.QUEUE), "a", encoding="utf-8") as f:
            f.write(json.dumps(self.row(), ensure_ascii=False) + "\n")
        mode = os.path.join(root, "qa-fix.mode")
        with open(mode, "w", encoding="utf-8") as f:
            f.write(qa_fix.DRY)
        self._fix = qa_fix.run(root, mode, self.fix_policy, self.now)

    def start(self) -> str:
        items = [i for i in self._fix["items"] if i.get("key") == self.key]
        if not any(i["event"] == "would_send" for i in items):
            why = next((i.get("reason") for i in items if i.get("reason")), self._fix.get("stopped") or "판정 결과 없음")
            raise RuntimeError(f"착수 안 됨({why})")
        return "would_send"

    def pr(self) -> str:
        if self.mode == DRY:
            return "dry: PR 안 엶"
        t = self.p.t
        self.url = self.ports.pr.open(f"{t['pr_title_prefix']} {self.key}", f"{t['ticket_body']}\n\n{self.key}", self.day)
        return self.url

    def run(self) -> dict:
        with tempfile.TemporaryDirectory(prefix="qa-night-") as root:
            self.step("report", lambda: f"{self.p.t['report_area']}·{self.p.t['report_symptom']}")
            self.step("issue", self.issue)
            self.step("queue", lambda: self.queue_and_start(root))
            self.step("start", self.start)
            self.step("pr", self.pr)
        text = self.morning()
        sent = self.send(text)
        cleanup = self.cleanup() if self.p.close_after else []
        return {"mode": self.mode, "day": self.day, "key": self.key, "url": self.url, "stages": self.res, "detail": self.detail,
                "report": text, "report_sent": sent, "cleanup": cleanup}

    def morning(self) -> str:
        ok = all(self.res[s] for s in STAGES)
        head = f"QA 야간 전체 시험 {self.day} ({self.mode}): {'성공' if ok else '실패'}"
        marks = {True: "성공", False: "실패", None: "건너뜀"}
        lines = [f"- {STAGE_NAMES[s]}: {marks[self.res[s]]}{' — ' + self.detail[s] if self.detail.get(s) else ''}" for s in STAGES]
        return "\n".join([head, *lines])

    def send(self, text: str) -> str:
        if self.mode == DRY:
            return "dry"
        try:
            self.ports.report(text)
            return "ok"
        except Exception as err:
            return type(err).__name__

    def cleanup(self) -> list:
        """닫기만 함. dry 는 만든 것이 없어 무동작"""
        out = []
        if self.mode == DRY:
            return out
        if self.url:
            out.append(self._try("pr", lambda: self.ports.pr.close(self.url)))
        if self.key:
            out.append(self._try("issue", lambda: self.ports.jira.close(self.key)))
        return out

    @staticmethod
    def _try(name: str, fn) -> dict:
        try:
            fn()
            return {"target": name, "ok": True}
        except Exception as err:
            return {"target": name, "ok": False, "reason": type(err).__name__}


def run(root: str, mode_path: str, policy_path: str, fix_policy: str, now: float, ports: Ports, ignore_window: bool = False) -> dict:
    mode = qa_fix.read_mode(mode_path)
    if mode == OFF:
        return {"mode": OFF}
    pol = Policy(policy_path)
    if not ignore_window and not pol.in_window(now):
        return {"mode": mode, "result": "outside_window"}
    res = Night(pol, fix_policy, ports, mode, now).run()
    os.makedirs(os.path.join(root, "qa"), exist_ok=True)
    with open(os.path.join(root, "qa", LOG), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": int(now), **res}, ensure_ascii=False) + "\n")
    return res


# ---- on 모드 실제 어댑터. 시험은 가짜 Ports 를 넣어 여기까지 오지 않음 ----

class JiraPort:
    def __init__(self, jira, transition: str) -> None:
        self.jira, self.transition = jira, transition

    def create(self, title, body, priority, labels):
        return self.jira.create(title, body, priority, labels=labels)

    def close(self, key):
        self.jira.transition(key, self.transition)


class GhPr:
    """시험 전용 저장소에 표지 파일 1개를 바꾼 브랜치를 올리고 draft PR 을 엶. 닫을 때 원격 브랜치도 지움(병합 없음)"""

    def __init__(self, t: dict) -> None:
        self.t, self.repo = t, os.path.expanduser(t["pr_repo"])

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True, timeout=120).stdout

    def open(self, title, body, day):
        if not self.t["pr_repo"]:
            raise RuntimeError("pr_repo 미설정")
        branch = self.t["pr_branch_tpl"].format(day=day)
        self.git("fetch", "origin", self.t["pr_base"])
        self.git("switch", "-C", branch, f"origin/{self.t['pr_base']}")
        with open(os.path.join(self.repo, self.t["pr_marker"]), "w", encoding="utf-8") as f:
            f.write(f"{day}\n")
        self.git("add", self.t["pr_marker"])
        self.git("commit", "-m", title)
        self.git("push", "-u", "origin", branch)
        out = subprocess.run(["gh", "pr", "create", "--draft", "--base", self.t["pr_base"], "--head", branch, "--title", title, "--body", body],
                             cwd=self.repo, check=True, capture_output=True, text=True, timeout=120).stdout
        return out.strip().splitlines()[-1]

    def close(self, url):
        subprocess.run(["gh", "pr", "close", url, "--delete-branch"], cwd=self.repo, check=True, capture_output=True, text=True, timeout=120)


def report_kind(root: str, channel: str) -> str:
    """slack-channels.json 에서 그 채널로 가는 보고 종류를 찾음(채널 이름을 코드에 두지 않음)"""
    with open(os.path.join(root, "slack-channels.json"), encoding="utf-8") as f:
        kinds = json.load(f).get("kinds") or {}
    kind = next((k for k, v in kinds.items() if v == channel), "")
    if not kind:
        raise qa_policy.PolicyError(f"채널 {channel} 로 가는 보고 종류 없음 — slack-channels.json kinds 확인")
    return kind


def real_ports(root: str, pol: Policy) -> Ports:
    import qa_jira
    import qa_notify
    env = qa_notify.load_env(os.path.join(root, "slack-bot.env"))
    with open(os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json")), encoding="utf-8") as f:
        jconf = json.load(f).get("jira") or {}
    os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")
    jira = JiraPort(qa_jira.Jira(jconf, env.get("JIRA_EMAIL", ""), env.get("JIRA_TOKEN", "")), pol.t["ticket_close_transition"])
    kind = report_kind(root, pol.t["report_channel"])

    def report(text):
        subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(os.path.realpath(__file__)), "hub_report.py"), "add",
                        "--hub", pol.t["report_hub"], "--task", "없음", "--kind", kind, "--text", text, "--auto"],
                       check=True, capture_output=True, text=True, timeout=60)
    return Ports(jira, GhPr(pol.t), report)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QA 야간 전체 시험(모드 파일 off|dry|on). 환경 변수는 파일 머리말 참고")
    ap.add_argument("--ignore-window", action="store_true", help="시각 창 밖에서도 실행(수동 시험용)")
    args = ap.parse_args(argv)
    root = qa_fix.hub_dir()
    mode_path = os.environ.get("LRM_QA_NIGHT_MODE") or os.path.join(root, "qa-night-test.mode")
    policy_path = os.environ.get("LRM_QA_NIGHT_POLICY") or os.path.join(root, "qa-night-test.tsv")
    now = float(os.environ.get("LRM_QA_NIGHT_NOW") or time.time())
    try:
        ports = Ports()
        if qa_fix.read_mode(mode_path) == ON:
            ports = real_ports(root, Policy(policy_path))
        res = run(root, mode_path, policy_path, qa_policy.default_path(root), now, ports, args.ignore_window)
    except (qa_policy.PolicyError, OSError, ValueError) as err:
        print(f"야간 시험 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
