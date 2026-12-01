#!/usr/bin/env python3
"""QA 야간 전체 시험: 가짜 제보 하나를 발급→큐→착수(dry)→draft PR 까지 흘려 보고, 단계별 결과를 아침 보고로 남김.

모드 파일(기본 작업 폴더 qa-night-test.mode): off | dry | on. 파일이 없거나 값이 이상하면 off.
  off  아무것도 안 함(정책 표도 읽지 않음).
  dry  Jira·PR·보고를 부르지 않고 가짜 키로 큐·착수 판정만 돌림. 보고 문장은 기록 파일에만 남김.
  on   Jira 발급(시험 라벨)·draft PR·hub_report 아침 보고를 실제로 부름. 정리는 닫기만(병합 없음).
착수 단계는 실제 수정 큐·기록을 건드리지 않게 임시 폴더에서 qa_fix 를 dry 로 1회 돌려 판정만 확인함(허용 범위 판정 포함).
값(창·라벨·문구·채널·저장소)은 qa-night-test.tsv 한 곳. Jira·PR·보고는 Ports 주입점(시험은 가짜).
기록: <작업 폴더>/qa/night-test.jsonl 한 줄 = 회차 1번.

SIGTERM(launchd 종료·사용자 중단)은 Terminated(BaseException)로 바꿔 진행 중 단계를 실패(stage_terminated)로 처리하고 정리·기록·보고까지 한 뒤
종료 코드 128+신호로 끝냄. 단계 사이·정리·보고 중 신호도 회차에서 한 번 받아 남은 정리를 끝까지 함.
BaseException 이라 Jira·정리·보고의 except Exception 이 삼키지 않음. 두 번째 SIGTERM 은 무시(정리 중 끊기지 않게).
정리 시간은 plist ExitTimeOut 안이어야 함(시험이 검사).
아침 보고는 hub_report 상한(3줄·400자) 안의 3줄: 결과 · 단계 · 정리. 정리(닫기)는 보고 전에 해 결과를 보고에 실음.
시작 시각 기준은 정책 표 window 시작시 하나. plist Hour 는 그 값과 같아야 함(시험이 검사). 창 밖 회차도 기록에 한 줄 남김.

환경: LRM_HUB_DIR 작업 폴더 · LRM_QA_NIGHT_MODE 모드 파일 · LRM_QA_NIGHT_POLICY 정책 표 · LRM_QA_FIX_POLICY 수정 정책 표 · LRM_QA_NIGHT_NOW 현재 시각 epoch 초(시험용)
종료 코드: 0 회차 끝(단계 실패·창 밖·off 포함), 1 정책 표·기록 파일 실패, 2 인자 오류, 3 아침 보고 전송 실패(기록에는 남김), 143 SIGTERM 중단(정리·기록 뒤)
"""
import argparse
import datetime
import json
import os
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import hub_report  # noqa: E402
import qa_fix  # noqa: E402
import qa_policy  # noqa: E402

OFF, DRY, ON = "off", "dry", "on"
STAGES = ("report", "issue", "queue", "start", "pr")  # 단계 id. 보고 이름은 정책 표 stage_name_<id>
TEXT_KEYS = ("window", "ticket_label", "ticket_title", "ticket_body", "ticket_priority", "ticket_close_transition", "report_area",
             "report_symptom", "report_channel", "report_hub", "pr_title_prefix", "pr_base", "pr_branch_tpl", "pr_marker", "dry_key",
             "report_head", "report_stages", "report_cleanup", "result_ok", "result_fail", "mark_ok", "mark_fail", "mark_skip",
             "cleanup_dry", "cleanup_keep", "cleanup_none", "cleanup_target_pr", "cleanup_target_issue", "dry_issue", "dry_pr",
             "start_fail", "start_no_result", "pr_repo_missing", "stage_terminated",
             *(f"stage_name_{s}" for s in STAGES))
NUM_KEYS = ("pr_close_after_report", "detail_max", "git_timeout", "gh_timeout", "report_timeout")
LOG = "night-test.jsonl"
EXIT_REPORT = 3


class Terminated(BaseException):
    """SIGTERM. except Exception 에 안 잡혀 다른 오류로 바뀌지 않음. Night 가 직접 받아 단계 실패·정리·보고까지 진행함"""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.code = 128 + signum


class Policy:
    def __init__(self, path: str) -> None:
        raw = qa_policy.Policy(path)
        self.t = {k: raw.text(k) for k in TEXT_KEYS}
        self.t["pr_repo"] = (raw.items("pr_repo") or [""])[0]
        self.n = {k: raw.num(k) for k in NUM_KEYS}
        self.close_after = self.n["pr_close_after_report"] == 1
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
        self.terminated = 0  # 받은 신호의 종료 코드. 0 이면 정상

    def step(self, name: str, fn) -> bool:
        """앞 단계가 실패했으면 건너뜀(None 유지). 예외는 종류만 남김(응답 본문에 비밀 값이 섞일 수 있음)"""
        if any(self.res[s] is False for s in STAGES[:STAGES.index(name)]):
            return False
        try:
            self.detail[name] = fn() or ""
            self.res[name] = True
        except Terminated as err:
            self.res[name], self.terminated = False, err.code
            self.detail[name] = self.p.t["stage_terminated"]
        except Exception as err:
            self.res[name] = False
            self.detail[name] = str(err) if isinstance(err, (qa_policy.PolicyError, RuntimeError)) else type(err).__name__
        return self.res[name]

    def row(self) -> dict:
        return {"key": self.key, "symptoms": [self.p.t["report_symptom"]], "area": self.p.t["report_area"],
                "reporter": self.p.t["ticket_label"], "qid": 0, "ts": "", "channel": "", "at": int(self.now)}

    def issue(self) -> str:
        if self.mode == DRY:
            self.key = self.p.t["dry_key"]
            return self.p.t["dry_issue"]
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
            why = next((i.get("reason") for i in items if i.get("reason")), self._fix.get("stopped") or self.p.t["start_no_result"])
            raise RuntimeError(self.p.t["start_fail"].format(why=why))
        return "would_send"

    def pr(self) -> str:
        if self.mode == DRY:
            return self.p.t["dry_pr"]
        t = self.p.t
        self.url = self.ports.pr.open(f"{t['pr_title_prefix']} {self.key}", f"{t['ticket_body']}\n\n{self.key}", self.day)
        return self.url

    def run(self) -> dict:
        try:
            with tempfile.TemporaryDirectory(prefix="qa-night-") as root:
                self.step("report", lambda: f"{self.p.t['report_area']}·{self.p.t['report_symptom']}")
                self.step("issue", self.issue)
                self.step("queue", lambda: self.queue_and_start(root))
                self.step("start", self.start)
                self.step("pr", self.pr)
        except Terminated as err:  # 단계 사이 신호. 남은 단계는 건너뜀(None)
            self.terminated = err.code
        cleanup = self.cleanup() if self.p.close_after else []
        text = self.morning(cleanup)
        sent = self.send(text)
        return {"mode": self.mode, "day": self.day, "key": self.key, "url": self.url, "stages": self.res, "detail": self.detail,
                "report": text, "report_sent": sent, "cleanup": cleanup, "terminated": self.terminated}

    def morning(self, cleanup: list) -> str:
        """hub_report 상한 안의 3줄. 상세(오류 이유)는 detail_max 자로 자름. 전체 상세는 기록 파일"""
        t, cut = self.p.t, self.p.n["detail_max"]
        ok = all(self.res[s] for s in STAGES)
        marks = {True: t["mark_ok"], False: t["mark_fail"], None: t["mark_skip"]}
        stages = " · ".join(f"{t['stage_name_' + s]} {marks[self.res[s]]}"
                            + (f"({self.detail[s][:cut]})" if self.res[s] is False and self.detail.get(s) else "") for s in STAGES)
        if self.mode == DRY:
            done = t["cleanup_dry"]
        elif not self.p.close_after:
            done = t["cleanup_keep"]
        else:
            done = " · ".join(f"{t['cleanup_target_' + c['target']]} {t['mark_ok'] if c['ok'] else t['mark_fail'] + '(' + c['reason'] + ')'}"
                              for c in cleanup) or t["cleanup_none"]
        lines = [t["report_head"].format(day=self.day, mode=self.mode, result=t["result_ok"] if ok else t["result_fail"]),
                 t["report_stages"].format(stages=stages), t["report_cleanup"].format(cleanup=done)]
        return "\n".join(lines)[:hub_report.MAX_CHARS]

    def send(self, text: str) -> str:
        """실패는 삼키지 않고 이유를 돌려줌. 호출부가 기록·종료 코드에 반영"""
        if self.mode == DRY:
            return "dry"
        try:
            self.ports.report(text)
            return "ok"
        except Terminated as err:
            self.terminated = err.code
            return type(err).__name__
        except subprocess.CalledProcessError as err:
            why = (err.stderr or "").strip().splitlines()
            return f"{type(err).__name__}({err.returncode}): {why[-1][:self.p.n['detail_max']] if why else ''}"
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

    def _try(self, name: str, fn) -> dict:
        """정리 1건. 신호는 기록만 하고 다음 정리를 이어 감(두 번째 신호는 무시되므로 여기서 한 번만 옴)"""
        try:
            fn()
            return {"target": name, "ok": True}
        except Terminated as err:
            self.terminated = err.code
            return {"target": name, "ok": False, "reason": type(err).__name__}
        except Exception as err:
            return {"target": name, "ok": False, "reason": type(err).__name__}


def run(root: str, mode_path: str, policy_path: str, fix_policy: str, now: float, ports: Ports, ignore_window: bool = False) -> dict:
    mode = qa_fix.read_mode(mode_path)
    if mode == OFF:
        return {"mode": OFF}
    pol = Policy(policy_path)
    if not ignore_window and not pol.in_window(now):
        res = {"mode": mode, "result": "outside_window"}
    else:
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
    """시험 전용 저장소에 표지 파일 1개를 바꾼 브랜치를 올리고 draft PR 을 엶. 닫을 때 원격 브랜치도 지움(병합 없음).
    open 이 중간에 실패하거나 SIGTERM 으로 끊겨도 원래 브랜치로 돌아가고 시험 브랜치(로컬·원격)를 지움"""

    def __init__(self, t: dict, n: dict, run=subprocess.run) -> None:
        self.t, self.n, self.repo, self._run = t, n, os.path.expanduser(t["pr_repo"]), run

    def git(self, *args):
        return self._run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True, timeout=self.n["git_timeout"]).stdout

    def open(self, title, body, day):
        if not self.t["pr_repo"]:
            raise RuntimeError(self.t["pr_repo_missing"])
        branch = self.t["pr_branch_tpl"].format(day=day)
        home = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        pushed, url = False, ""
        try:
            self.git("fetch", "origin", self.t["pr_base"])
            self.git("switch", "-C", branch, f"origin/{self.t['pr_base']}")
            with open(os.path.join(self.repo, self.t["pr_marker"]), "w", encoding="utf-8") as f:
                f.write(f"{day}\n")
            self.git("add", self.t["pr_marker"])
            self.git("commit", "-m", title)
            pushed = True  # push 가 중간에 끊겨도 원격에 남았을 수 있어 지우기 대상
            self.git("push", "-u", "origin", branch)
            out = self._run(["gh", "pr", "create", "--draft", "--base", self.t["pr_base"], "--head", branch, "--title", title, "--body", body],
                            cwd=self.repo, check=True, capture_output=True, text=True, timeout=self.n["gh_timeout"]).stdout
            url = out.strip().splitlines()[-1]
            return url
        finally:
            self._restore(home, branch, pushed and not url)

    def _restore(self, home: str, branch: str, drop_remote: bool) -> None:
        """정리는 하나씩 시도. 실패해도 다음 정리를 계속함(원래 예외를 가리지 않음). 정리 중 신호는 끝까지 정리한 뒤 다시 올림"""
        steps = [("switch", "--force", home), ("branch", "-D", branch)]
        if drop_remote:
            steps.append(("push", "origin", "--delete", branch))
        term = None
        for step in steps:
            try:
                self.git(*step)
            except (subprocess.SubprocessError, OSError):
                pass
            except Terminated as err:
                term = err
        if term:
            raise term

    def close(self, url):
        self._run(["gh", "pr", "close", url, "--delete-branch"], cwd=self.repo, check=True, capture_output=True, text=True, timeout=self.n["gh_timeout"])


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
                        "--hub", pol.t["report_hub"], "--task", hub_report.NO_TASK, "--kind", kind, "--text", text, "--auto"],
                       check=True, capture_output=True, text=True, timeout=pol.n["report_timeout"])
    return Ports(jira, GhPr(pol.t, pol.n), report)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QA 야간 전체 시험(모드 파일 off|dry|on). 환경 변수는 파일 머리말 참고")
    ap.add_argument("--ignore-window", action="store_true", help="시각 창 밖에서도 실행(수동 시험용)")
    args = ap.parse_args(argv)
    root = qa_fix.hub_dir()
    mode_path = os.environ.get("LRM_QA_NIGHT_MODE") or os.path.join(root, "qa-night-test.mode")
    policy_path = os.environ.get("LRM_QA_NIGHT_POLICY") or os.path.join(root, "qa-night-test.tsv")
    now = float(os.environ.get("LRM_QA_NIGHT_NOW") or time.time())
    signal.signal(signal.SIGTERM, _on_term)
    try:
        ports = Ports()
        if qa_fix.read_mode(mode_path) == ON:
            ports = real_ports(root, Policy(policy_path))
        res = run(root, mode_path, policy_path, qa_policy.default_path(root), now, ports, args.ignore_window)
    except (qa_policy.PolicyError, OSError, ValueError) as err:
        print(f"야간 시험 실패: {err}", file=sys.stderr)
        return 1
    except Terminated as err:  # 단계 밖(준비·기록 중) 신호. 만든 것이 없거나 기록만 빠짐
        print("야간 시험 중단(SIGTERM): 단계 밖에서 받음", file=sys.stderr)
        return err.code
    print(json.dumps(res, ensure_ascii=False))
    if res.get("terminated"):
        print(f"야간 시험 중단(SIGTERM): 정리·기록 뒤 종료 — {LOG} 확인", file=sys.stderr)
        return res["terminated"]
    if res.get("report_sent") not in (None, "ok", "dry"):
        print(f"야간 시험 아침 보고 전송 실패: {res['report_sent']}", file=sys.stderr)
        return EXIT_REPORT
    return 0


def _on_term(signum, frame):
    """SIGTERM 을 Terminated 로 바꿈. GhPr.open 의 finally 정리와 회차 정리·보고가 이어서 돎"""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # 정리 중 두 번째 신호로 끊기지 않게
    raise Terminated(signum)


if __name__ == "__main__":
    sys.exit(main())
