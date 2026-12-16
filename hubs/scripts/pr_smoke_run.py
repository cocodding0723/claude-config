#!/usr/bin/env python3
"""PR 스모크 2단계(실행): scenarios.json 의 PR마다 기기 2대에서 앱을 띄워 그 화면을 조작하고 녹화·logcat·exit-info 를 남김.

기기마다 한 스레드: 잠금(device_test lock) → 개발 APK 설치 1회 → PR 순서대로 [녹화 시작 → 앱 재시작 → 조작 → 스크린샷 → 녹화 끝 → logcat·exit-info] → 반납.
  조작: route entry 면 entry_cmd(LRM-1134 입구)로 그 화면에 들어간 뒤 run_seconds 대기,
        explore 면 입구가 없어 monkey 무작위 조작(앱 안 한정, 시스템 키 0%, seed = PR 번호라 재현 가능),
        skip 은 기기를 쓰지 않음.
  설치 서명 충돌·버전 하향이면 device 가 wipe 인 기기(S24)만 .dev 앱을 데이터째 지우고 다시 설치. keep 기기는 실패로 남김.
  설치 APK 는 CI 개발 빌드(device_test fetch, apk_branch 가 비면 가장 최근). PR 병합 커밋이 빌드 소스 커밋에 없으면 빌드 미포함(not_in_build)으로 기록하고 기기를 쓰지 않음.
기기 명령은 Tool 주입점(기본 device_test.py CLI + 전용 adb 서버). 시험은 가짜 Tool.
점검 항목(체크리스트)은 사람 말이라 이 단계는 조작하지 않음. 판정 단계가 로그·화면으로 볼 수 있는 것만 판정하고 나머지는 확인 불가로 남김.

사용: pr_smoke_run.py [--day D] [--pr N ...] [--device 이름 ...]
종료: 0 회차 끝(기기·PR 실패 포함, run.json 에 기록) · 1 정책 표·시나리오·도구 없음 · 2 인자 오류 · 143 SIGTERM(잠금 반납 뒤)
"""
import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import datetime

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import pr_smoke_core as core  # noqa: E402
import qa_policy  # noqa: E402

# wipe 기기만 지우고 다시 설치하는 설치 실패: 서명 충돌·버전 하향(이전 빌드가 versionCode 가 더 큼)
WIPE_ON = ("UPDATE_INCOMPATIBLE", "signatures do not match", "서명이 다름", "VERSION_DOWNGRADE")
REC_MAX_S = 180  # Android screenrecord 한 파일 상한


class StepError(Exception):
    pass


class Tool:
    """device_test.py CLI + adb 직접 호출(앱 삭제·shell). 결과는 dict, 실패는 StepError(원인 문구)"""

    def __init__(self, pol: core.Policy, run=subprocess.run) -> None:
        self.path = pol.path("device_tool")
        self.port, self.app, self.timeout = pol.text("adb_port"), pol.text("app"), pol.num("step_timeout")
        self.env = dict(os.environ, LRM_ADB_PORT=self.port, LRM_DEVICE_APP=self.app)
        self._run = run
        self._ids = {}

    def ready(self) -> str:
        return "" if os.path.isfile(self.path) else f"기기 도구 없음: {self.path} — claude-config feat/device-test 설치 확인"

    def call(self, *args, timeout: int = 0) -> dict:
        try:
            p = self._run([sys.executable, "-I", self.path, *args], capture_output=True, text=True,
                          timeout=timeout or self.timeout, env=self.env)
        except subprocess.TimeoutExpired:
            raise StepError(f"{args[0]} 응답 없음") from None
        res = {}
        for ln in reversed((p.stdout or "").strip().splitlines()):
            try:
                res = json.loads(ln)
                break
            except ValueError:
                continue
        if p.returncode != 0 or not res.get("ok"):
            raise StepError(str(res.get("error") or (p.stderr or "").strip()[-200:] or f"종료 {p.returncode}"))
        return res

    def fetch(self, branch: str, repo: str) -> tuple:
        """CI 개발 APK 받기(device_test fetch, branch 가 비면 가장 최근 개발 빌드). (APK 경로, 빌드 소스 커밋). 커밋은 PR 포함 판정에 씀. 모르면 빈 문자열"""
        res = self.call("fetch", *(["--branch", branch] if branch else []), "--repo", repo, timeout=1800)
        try:
            head = self._run(["gh", "run", "view", str(res["run"]), "-R", repo, "--json", "headSha", "-q", ".headSha"],
                             capture_output=True, text=True, timeout=self.timeout).stdout.strip()
        except (subprocess.SubprocessError, OSError):
            head = ""
        return res["apk"], head

    def apk_ready(self, branch: str, repo: str, timeout: int = 0) -> None:
        """받을 CI 개발 APK 산출물이 있는지만 확인(내려받지 않음). 없으면 StepError"""
        self.call("fetch", "--check", *(["--branch", branch] if branch else []), "--repo", repo, timeout=timeout)

    def online(self, timeout: int = 0) -> set:
        """adb 목록 1회로 지금 연결된 기기 시리얼"""
        found = {d["serial"]: d["id"] for d in self.call("devices", timeout=timeout).get("devices", []) if d.get("id")}
        self._ids.update(found)
        return set(found)

    def contains(self, repo: str, head: str, sha: str) -> bool:
        """sha(PR 병합 커밋)가 head(빌드 소스)의 조상인가. 확인 못 하면 False(통과로 잘못 적지 않게)"""
        if not (head and sha):
            return False
        try:
            st = self._run(["gh", "api", f"repos/{repo}/compare/{sha}...{head}", "-q", ".status"],
                           capture_output=True, text=True, timeout=self.timeout).stdout.strip()
        except (subprocess.SubprocessError, OSError):
            return False
        return st in ("ahead", "identical")

    def tid(self, serial: str) -> str:
        if serial not in self._ids:
            self.online()
        if serial not in self._ids:
            raise StepError(f"기기 {serial} 연결 안 됨")
        return self._ids[serial]

    def adb(self, serial: str, *args, timeout: int = 0) -> str:
        try:
            p = self._run(["adb", "-P", self.port, "-s", self.tid(serial), *args], capture_output=True, text=True,
                          timeout=timeout or self.timeout)
        except subprocess.TimeoutExpired:
            raise StepError(f"adb {args[0]} 응답 없음") from None
        if p.returncode != 0:
            raise StepError(f"adb {' '.join(args[:2])} 실패 — {(p.stderr or '').strip()[-200:]}")
        return p.stdout


class DeviceRun:
    """기기 1대 회차. 결과는 runs/<pr>-<기기>/run.json 과 runs/device-<기기>.json"""

    def __init__(self, pol: core.Policy, tool: Tool, dev: core.Device, day_path: str, scen: list, owner: str,
                 sleep=time.sleep, clock=time.time, apk: tuple = ("", "")) -> None:
        self.pol, self.tool, self.dev, self.day_path, self.scen, self.owner = pol, tool, dev, day_path, scen, owner
        self.apk, self.head = apk
        self.sleep, self.clock = sleep, clock
        self.out = {"device": dev.name, "serial": dev.serial, "lock": False, "install": "", "wiped": False, "prs": {}}
        self.stop = threading.Event()

    def dt(self, *args, timeout: int = 0) -> dict:
        return self.tool.call(*args, "--serial", self.dev.serial, "--owner", self.owner, timeout=timeout)

    def run(self) -> dict:
        try:
            self.tool.call("lock", "acquire", "--serial", self.dev.serial, "--owner", self.owner,
                           "--wait", str(self.pol.num("lock_wait")), timeout=self.pol.num("lock_wait") + 60)
            self.out["lock"] = True
        except StepError as err:
            self.out["error"] = f"잠금 실패: {err}"
            return self.save()
        try:
            self.install()
            for s in self.scen:
                if self.stop.is_set():
                    break
                self.out["prs"][str(s["pr"])] = self.one(s)
        except StepError as err:
            self.out["error"] = str(err)
        finally:
            self.check_link()
            try:
                self.tool.call("lock", "release", "--serial", self.dev.serial, "--owner", self.owner)
            except StepError as err:
                self.out["release_error"] = str(err)
        return self.save()

    def check_link(self) -> None:
        """끝에 끊겨 있으면 error 로 남김(실행 도중 끊긴 폰도 아침 보고에 이름이 나오게). 중단 중에는 반납을 늦추지 않게 건너뜀"""
        if self.out.get("error") or self.stop.is_set():
            return
        try:
            if self.dev.serial not in self.tool.online(self.pol.num("precheck_device_timeout")):
                self.out["error"] = "회차 끝에 연결 끊김 확인"
        except StepError:
            pass

    def save(self) -> dict:
        core.write_json(os.path.join(self.day_path, "runs", f"device-{self.dev.name}.json"), self.out)
        return self.out

    def install(self) -> None:
        args = ("install", "--apk", self.apk)
        try:
            self.out["install"] = self.dt(*args, timeout=self.pol.num("install_timeout")).get("version") or "ok"
            return
        except StepError as err:
            if not (self.dev.wipe and any(m in str(err) for m in WIPE_ON)):
                raise StepError(f"설치 실패: {err}") from None
        self.tool.adb(self.dev.serial, "uninstall", self.pol.text("app"))  # wipe 기기만(오너 허락): 데이터째 삭제
        self.out["wiped"] = True
        self.out["install"] = self.dt(*args, timeout=self.pol.num("install_timeout")).get("version") or "ok"

    def one(self, s: dict) -> dict:
        rd = core.run_dir(self.day_path, s["pr"], self.dev.name)
        os.makedirs(rd, exist_ok=True)
        res = {"pr": s["pr"], "device": self.dev.name, "serial": self.dev.serial, "route": s["route"], "entry": s.get("entry", ""),
               "steps": [], "files": {}, "seed": s["pr"]}
        if s["route"] == "skip":
            res["status"] = "skip"
        elif not self.in_build(s):
            res["status"] = "not_in_build"
        else:
            res["started"] = datetime.datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d %H:%M:%S")
            res["status"] = "ran" if self.steps(s, rd, res) else "error"
            res["ended"] = datetime.datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d %H:%M:%S")
        core.write_json(os.path.join(rd, "run.json"), res)
        return {"status": res["status"], "dir": rd}

    def in_build(self, s: dict) -> bool:
        """PR 병합 커밋이 CI 빌드 소스 커밋에 들었는가"""
        return self.tool.contains(self.pol.text("repo"), self.head, s.get("sha", ""))

    def steps(self, s: dict, rd: str, res: dict) -> bool:
        """녹화는 실행 전부터(부팅 크래시도 찍힘). 녹화 끝·로그는 앞 단계가 실패해도 시도"""
        p = self.pol
        rec = min(p.num("boot_wait") + p.num("run_seconds") + 15, REC_MAX_S)
        ok = self.step(res, "stop", lambda: self.dt("stop"))
        recording = self.step(res, "record", lambda: self.dt("record", "start", "--seconds", str(rec), "--size", p.text("record_size")))
        ok = recording and self.step(res, "launch", lambda: self.dt("launch", "--clear-log", "--restart")) and ok
        if ok:
            self.sleep(p.num("boot_wait"))
            self.step(res, "boot_screen", lambda: self.dt("screenshot", "--out", self.file(res, "boot", rd, "boot.png")))
            ok = self.step(res, "drive", lambda: self.drive(s))
        self.step(res, "screen", lambda: self.dt("screenshot", "--out", self.file(res, "screen", rd, "screen.png")))
        if recording:
            self.step(res, "record_stop", lambda: self.dt("record", "stop", "--out", self.file(res, "video", rd, "video.mp4"),
                                                          timeout=p.num("step_timeout") + 120))
        self.step(res, "logs", lambda: self.dt("logs", "--filter", "all", "--out", self.file(res, "logcat", rd, "logcat.txt")))
        self.step(res, "exit_info", lambda: self.exit_info(rd, res))
        self.step(res, "app_stop", lambda: self.dt("stop"))
        return ok

    def file(self, res: dict, key: str, rd: str, name: str) -> str:
        res["files"][key] = name
        return os.path.join(rd, name)

    def step(self, res: dict, name: str, fn) -> bool:
        t0 = self.clock()
        try:
            detail = fn()
            res["steps"].append({"name": name, "ok": True, "sec": round(self.clock() - t0, 1)})
            return detail is not False
        except StepError as err:
            res["steps"].append({"name": name, "ok": False, "error": str(err)[:300], "sec": round(self.clock() - t0, 1)})
            return False

    def drive(self, s: dict):
        p = self.pol
        if s["route"] == "entry":
            cmd = p.text("entry_cmd").format(entry=s["entry"], app=p.text("app"))
            self.tool.adb(self.dev.serial, "shell", *shlex.split(cmd))
            self.sleep(p.num("run_seconds"))
            return True
        t0 = self.clock()
        self.tool.adb(self.dev.serial, "shell", "monkey", "-p", p.text("app"), "-s", str(s["pr"]), "--throttle", p.text("monkey_throttle"),
                      "--pct-syskeys", "0", "--pct-appswitch", "0", "--ignore-security-exceptions", p.text("monkey_events"),
                      timeout=p.num("run_seconds") + p.num("step_timeout"))
        left = p.num("run_seconds") - (self.clock() - t0)
        if left > 0:
            self.sleep(left)
        return True

    def exit_info(self, rd: str, res: dict):
        text = self.tool.adb(self.dev.serial, "shell", "dumpsys", "activity", "exit-info", self.pol.text("app"))
        with open(self.file(res, "exit_info", rd, "exit-info.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        return True


def load(root: str, day: str) -> list:
    data = core.read_json(os.path.join(core.day_dir(root, day), "scenarios.json"))
    if not data:
        raise qa_policy.PolicyError(f"scenarios.json 없음 — pr_smoke_collect.py --day {day} 먼저")
    return data["scenarios"]


def run(root: str, day: str, tool: Tool = None, prs: list = None, devices: list = None, sleep=time.sleep, clock=time.time) -> dict:
    pol = core.Policy(core.policy_path(root))
    tool = tool or Tool(pol)
    missing = tool.ready()
    if missing:
        raise qa_policy.PolicyError(missing)
    scen = [s for s in load(root, day) if not prs or s["pr"] in prs]
    devs = [d for d in pol.devices if not devices or d.name in devices]
    owner = pol.text("lock_owner").format(day=day)
    path = core.day_dir(root, day)
    try:  # CI 개발 APK(CI 개발 키 서명). 로컬 빌드는 개발 서버 원격 카탈로그와 번들 이름이 달라 로딩에서 멈춤(12-09)
        apk = tool.fetch(pol.text("apk_branch"), pol.text("repo"))
    except StepError as err:
        raise qa_policy.PolicyError(f"CI 개발 APK 받기 실패: {err}") from None
    runners = [DeviceRun(pol, tool, d, path, scen, owner, sleep, clock, apk) for d in devs]
    threads = [threading.Thread(target=r.run, name=r.dev.name, daemon=True) for r in runners]
    try:
        for t in threads:
            t.start()
        for t in threads:
            while t.is_alive():
                t.join(1)
    except BaseException:
        for r in runners:  # 남은 PR 은 건너뛰고 지금 PR 끝에서 반납
            r.stop.set()
        for t in threads:
            t.join(grace_s(pol))
        raise
    return {"day": day, "devices": {r.dev.name: {"lock": r.out["lock"], "install": r.out["install"], "wiped": r.out["wiped"],
                                                 "error": r.out.get("error", ""),
                                                 "prs": {k: v["status"] for k, v in r.out["prs"].items()}} for r in runners}}


def grace_s(pol: core.Policy) -> int:
    """신호 뒤 지금 PR 1건이 끝날 때까지 기다리는 상한(초)"""
    return pol.num("boot_wait") + pol.num("run_seconds") + 2 * pol.num("step_timeout")


class Terminated(BaseException):
    pass


def _on_term(signum, frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise Terminated()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 스모크 실행: 시나리오 PR마다 두 기기에서 녹화·조작·로그(파일 머리말 참고)")
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘)")
    ap.add_argument("--pr", type=int, nargs="*", help="이 PR 만")
    ap.add_argument("--device", nargs="*", help="이 기기 이름만(pr-smoke.tsv device 이름)")
    a = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, _on_term)
    try:
        res = run(core.hub_dir(), a.day or core.today(), prs=a.pr, devices=a.device)
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except (qa_policy.PolicyError, OSError) as err:
        print(f"실행 실패: {err}", file=sys.stderr)
        return 1
    except Terminated:
        print("실행 중단(SIGTERM): 지금 PR 끝에서 잠금 반납", file=sys.stderr)
        return 143
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
