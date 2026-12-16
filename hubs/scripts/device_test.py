#!/usr/bin/env python3
"""실기기(adb) 테스트 도구: 기기 목록·시리얼 잠금·설치·실행·녹화·로그·스크린샷. 출력은 JSON 한 줄, 대화형 입력 없음.

기기는 시리얼(ro.serialno)로 묶음. 무선 디버깅 기기는 IP:포트·mDNS 두 줄로 잡혀도 한 대로 취급.
잠금은 시리얼마다 폴더 하나(mkdir 원자성, unity_slot.sh 와 같은 방식). device-crawl.sh 도 `lock --serial S --owner crawl -- 명령` 으로 같은 잠금을 쓸 수 있음.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

APP = os.environ.get("LRM_DEVICE_APP", "com.basakansoft.loverevolutionmaker.dev")
LOCK_DIR = os.environ.get("LRM_DEVICE_LOCK_DIR", "/tmp/lrm-device-locks")
# 잠금 임대 기본 30분. 명령마다 갱신, 끝내지 않고 사라진 작업의 잠금이 영원히 남지 않게
LEASE_S = int(os.environ.get("LRM_DEVICE_LEASE_S", "1800"))
# 기기 내 screenrecord 는 한 파일 최대 180초(Android 제한)
REC_MAX_S = 180
REC_REMOTE = "/sdcard/lrm-device-test.mp4"
# Unity 로그 태그 + 크래시 관련 태그. 앱 pid 필터와 함께 씀
UNITY_TAGS = ["Unity:V", "CRASH:V", "AndroidRuntime:V", "DEBUG:V", "libc:V", "ActivityManager:I", "*:S"]

# 기기 표: 시리얼<TAB>IP:포트(선택)<TAB>이름. 있으면 허용 목록(표에 없는 기기는 잡지 않음)이자 mDNS 가 안 보일 때 붙을 주소
TABLE = os.environ.get("LRM_DEVICE_TABLE", os.path.expanduser("~/.config/lrm-hubs/devices.tsv"))

FETCH_DIR = os.path.expanduser("~/.cache/lrm-device-test/apk")

EXIT_USAGE, EXIT_BUSY, EXIT_HELD, EXIT_ADB = 2, 3, 4, 5

EXAMPLES = """예:
  device_test.py devices
  device_test.py lock acquire --serial R5CR30EPYZF --owner lrm:LRM-1 --wait 600
  device_test.py fetch --branch release/v1.0.4          # CI 개발 APK 받기 → {"apk": 경로}
  device_test.py fetch --check                          # 받지 않고 있는지만
  device_test.py install --serial R5CR30EPYZF --owner lrm:LRM-1 --apk build/Android/lrm-dev.apk
  device_test.py launch  --serial R5CR30EPYZF --owner lrm:LRM-1 --clear-log
  device_test.py record start --serial R5CR30EPYZF --owner lrm:LRM-1 --seconds 120
  device_test.py record stop  --serial R5CR30EPYZF --owner lrm:LRM-1 --out out/first.mp4
  device_test.py logs --serial R5CR30EPYZF --owner lrm:LRM-1 --out out/log.txt --filter unity
  device_test.py screenshot --serial R5CR30EPYZF --owner lrm:LRM-1 --out out/s.png
  device_test.py lock release --serial R5CR30EPYZF --owner lrm:LRM-1
  device_test.py lock --serial any --owner crawl -- bash device-crawl.sh 60   # 명령이 끝날 때까지 잡고 자동 반납
종료: 0 성공 / 2 사용법 / 3 빈 기기 없음·대기 초과 / 4 다른 작업이 잡은 기기 / 5 adb 실패
환경: LRM_ADB(adb 명령, 기본 adb) LRM_ADB_PORT(서버 포트, 기본 5038 = device-crawl 과 같음, 0 이면 5037) LRM_DEVICE_APP(패키지) LRM_DEVICE_LOCK_DIR LRM_DEVICE_LEASE_S(1800)
      LRM_DEVICE_TABLE(기기 표, 기본 ~/.config/lrm-hubs/devices.tsv: 시리얼<TAB>IP:포트<TAB>이름. 있으면 허용 목록)"""


class Fail(Exception):
    def __init__(self, code, msg, **extra):
        super().__init__(msg)
        self.code, self.msg, self.extra = code, msg, extra


def out(obj):
    print(json.dumps(obj, ensure_ascii=False))


class Adb:
    def __init__(self):
        self.base = os.environ.get("LRM_ADB", "adb").split()
        # 기본 5038: device-crawl.sh 와 같은 전용 서버. 기본 서버(5037)는 Unity 번들 adb 가 빌드 중 재시작해 기기가 사라짐(12-09 실측). 0 이면 adb 기본값
        port = os.environ.get("LRM_ADB_PORT", "5038")
        if port and port != "0":
            self.base += ["-P", port]

    def run(self, *args, serial=None, check=True, timeout=120, binary=False):
        cmd = self.base + (["-s", serial] if serial else []) + list(args)
        for i in range(int(os.environ.get("LRM_ADB_RETRY", "3"))):
            p = self._once(cmd, args, timeout, binary)
            err = p.stderr if isinstance(p.stderr, str) else p.stderr.decode(errors="replace")
            # 다른 작업(Unity 번들 adb 등)이 서버를 죽이면 무선 기기가 다시 붙기까지 몇 초. 그 사이 실패는 재시도
            if p.returncode == 0 or not re.search(r"not found|daemon not running|device offline|no devices", err):
                break
            time.sleep(6)
        if check and p.returncode != 0:
            raise Fail(EXIT_ADB, f"adb 실패: {' '.join(args[:3])} — {err.strip()[:300]}")
        return p

    def _once(self, cmd, args, timeout, binary):
        # logcat 에는 UTF-8 이 아닌 바이트가 섞일 수 있음(12-10 S24). 그 글자만 바꾸고 나머지 로그는 살림
        decode = {} if binary else {"encoding": "utf-8", "errors": "replace"}
        try:
            return subprocess.run(cmd, capture_output=True, timeout=timeout, **decode)
        except FileNotFoundError:
            raise Fail(EXIT_ADB, "adb 없음. 조치: Android SDK platform-tools 를 PATH 에 넣거나 LRM_ADB 지정")
        except subprocess.TimeoutExpired:
            raise Fail(EXIT_ADB, f"adb 응답 없음({timeout}초): {' '.join(args[:3])}. 조치: 기기 화면 잠금·연결 확인 뒤 다시")

    def popen(self, *args, serial=None):
        cmd = self.base + (["-s", serial] if serial else []) + list(args)
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------- 기기 목록 ----------

MDNS = re.compile(r"^adb-([A-Za-z0-9]+)-[^.]+\._adb-tls-connect\._tcp")


def devices(adb):
    """연결된 기기를 시리얼로 묶음. 같은 기기의 여러 연결 중 USB > mDNS > IP 순으로 하나를 고름."""
    rows = []
    listing = adb.run("devices", "-l").stdout
    if not listing.strip().splitlines()[1:]:
        # Unity 번들 adb 가 기본 서버를 재시작하면 잠깐 빈 목록. 무선 기기는 다시 붙는 데 몇 초 걸림
        time.sleep(int(os.environ.get("LRM_DEVICE_RETRY_S", "4")))
        listing = adb.run("devices", "-l").stdout
    for line in listing.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        rows.append((parts[0], parts[1], dict(p.split(":", 1) for p in parts[2:] if ":" in p)))
    by = {}
    for tid, state, info in rows:
        m = MDNS.match(tid)
        if m:
            serial, kind = m.group(1), "mdns"
        elif re.match(r"^[\d.]+:\d+$", tid):
            kind = "ip"
            serial = adb.run("shell", "getprop", "ro.serialno", serial=tid, check=False, timeout=10).stdout.strip() if state == "device" else ""
            serial = serial or tid
        else:
            serial, kind = tid, ("emulator" if tid.startswith("emulator-") else "usb")
        d = by.setdefault(serial, {"serial": serial, "transports": [], "model": info.get("model", "")})
        d["transports"].append({"id": tid, "kind": kind, "state": state})
        d["model"] = d["model"] or info.get("model", "")
    rank = {"usb": 0, "emulator": 0, "mdns": 1, "ip": 2}
    for d in by.values():
        ok = [t for t in d["transports"] if t["state"] == "device"]
        ok.sort(key=lambda t: rank[t["kind"]])
        d["id"] = ok[0]["id"] if ok else None
        d["state"] = "device" if ok else d["transports"][0]["state"]
        lk = read_lock(d["serial"])
        d["lock"] = lk if lk and not stale(lk) else None
        d["allowed"] = allowed(d["serial"])
    return sorted(by.values(), key=lambda d: d["serial"])


def table():
    rows = {}
    try:
        with open(TABLE) as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    c = line.rstrip("\n").split("\t")
                    rows[c[0]] = {"addr": c[1] if len(c) > 1 else "", "name": c[2] if len(c) > 2 else ""}
    except OSError:
        return None
    return rows


def allowed(serial):
    t = table()
    return t is None or serial in t


def addr_file(serial):
    return os.path.join(LOCK_DIR, ".addr", serial)


def remember_addrs(adb):
    """무선 기기의 IP:포트를 저장. 연결이 끊겨 목록에서 빠져도 다시 adb connect 할 수 있게."""
    os.makedirs(os.path.dirname(addr_file("x")), exist_ok=True)
    for line in adb.run("mdns", "services", check=False, timeout=15).stdout.splitlines():
        m = re.match(r"^adb-([A-Za-z0-9]+)-\S+\s+_adb-tls-connect\._tcp\s+([\d.]+:\d+)", line)
        if m:
            with open(addr_file(m.group(1)), "w") as f:
                f.write(m.group(2))


def reconnect(adb, serial):
    """표의 주소 먼저, 다음 mDNS 로 마지막에 본 주소. mDNS 광고가 안 나오는 기기도 있음(12-09 A42)."""
    addrs = [((table() or {}).get(serial) or {}).get("addr", "")]
    try:
        with open(addr_file(serial)) as f:
            addrs.append(f.read().strip())
    except OSError:
        pass
    for addr in filter(None, dict.fromkeys(addrs)):
        r = adb.run("connect", addr, check=False, timeout=20)
        if "connected" in (r.stdout or ""):
            return addr
    return None


def target(adb, serial):
    found = None
    for attempt in range(2):
        found = next((d for d in devices(adb) if d["serial"] == serial), None)
        if found and found["id"]:
            remember_addrs(adb)
            return found["id"]
        # 무선 기기가 빠지면 저장된 주소로 한 번 다시 붙음(밤샘 실행 대비)
        if attempt == 0 and not reconnect(adb, serial):
            break
        time.sleep(3)
    if found:
        raise Fail(EXIT_BUSY, f"기기 {serial} 상태 {found['state']}. 원인: 화면 잠금·디버깅 허용 대기. 조치: 화면 잠금 해제·USB 디버깅 허용 확인")
    raise Fail(EXIT_BUSY, f"기기 {serial} 연결 끊김(목록·mDNS 에 없음, 저장 주소 재연결 실패). 원인: 무선 디버깅 꺼짐·Wi-Fi 절전 추정. "
               "조치: 기기에서 무선 디버깅 다시 켜기 또는 USB 연결 뒤 device_test.py devices")


STAYON = "stayon.json"


def stay_on(adb, serial):
    """점검 중 화면 꺼짐 방지. 이전 값을 잠금 폴더에 두고 반납 때 되돌림."""
    try:
        tid = target(adb, serial)
    except Fail:
        return
    prev = adb.run("shell", "settings", "get", "global", "stay_on_while_plugged_in", serial=tid, check=False).stdout.strip()
    with open(os.path.join(lock_path(serial), STAYON), "w") as f:
        json.dump({"prev": prev}, f)
    adb.run("shell", "svc", "power", "stayon", "true", serial=tid, check=False)
    adb.run("shell", "input", "keyevent", "KEYCODE_WAKEUP", serial=tid, check=False)


def restore_stay(adb, serial):
    try:
        with open(os.path.join(lock_path(serial), STAYON)) as f:
            prev = json.load(f)["prev"]
    except (OSError, ValueError, KeyError):
        return
    try:
        tid = target(adb, serial)
    except Fail:
        return
    if prev.isdigit():
        adb.run("shell", "settings", "put", "global", "stay_on_while_plugged_in", prev, serial=tid, check=False)
    else:
        adb.run("shell", "svc", "power", "stayon", "false", serial=tid, check=False)


def release(adb, serial):
    restore_stay(adb, serial)
    shutil.rmtree(lock_path(serial), ignore_errors=True)


# ---------- 잠금 ----------

def lock_path(serial):
    return os.path.join(LOCK_DIR, serial)


def read_lock(serial):
    try:
        with open(os.path.join(lock_path(serial), "owner.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stale(lk):
    # pid 로 잡은 잠금(lock -- 명령)은 그 프로세스가 죽으면, 임대 잠금은 기한이 지나면 무효
    if lk.get("pid"):
        return not alive(lk["pid"])
    return time.time() > lk.get("until", 0)


def write_lock(serial, owner, pid=None):
    lk = {"serial": serial, "owner": owner, "at": int(time.time()), "until": int(time.time()) + LEASE_S}
    if pid:
        lk["pid"] = pid
    tmp = os.path.join(lock_path(serial), "owner.json.tmp")
    with open(tmp, "w") as f:
        json.dump(lk, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(lock_path(serial), "owner.json"))
    return lk


def try_lock(serial, owner, pid=None):
    os.makedirs(LOCK_DIR, exist_ok=True)
    p = lock_path(serial)
    for _ in range(2):
        try:
            os.mkdir(p)
            return write_lock(serial, owner, pid)
        except FileExistsError:
            lk = read_lock(serial)
            if lk and lk.get("owner") == owner:
                return write_lock(serial, owner, pid or lk.get("pid"))
            if lk is None or stale(lk):
                shutil.rmtree(p, ignore_errors=True)
                continue
            return None
    return None


def acquire(adb, serial, owner, wait, pid=None):
    """serial=any 면 잠기지 않은 연결 기기 중 하나. wait 초 동안 기다린 뒤 실패."""
    end = time.time() + wait
    while True:
        if serial != "any" and not allowed(serial):
            raise Fail(EXIT_USAGE, f"기기 {serial} 는 기기 표({TABLE})에 없음. 원인: 우리 기기가 아니거나 표 누락. 조치: 표에 시리얼 추가")
        cands = [d for d in devices(adb) if d["id"] and allowed(d["serial"])] if serial == "any" else None
        names = [d["serial"] for d in cands] if cands is not None else [serial]
        for s in names:
            lk = try_lock(s, owner, pid)
            if lk:
                return lk
        if time.time() >= end:
            if serial == "any" and not names:
                raise Fail(EXIT_BUSY, "연결된 기기 없음. 조치: USB 연결·무선 디버깅 켜기 뒤 adb devices 로 확인")
            held = {s: (read_lock(s) or {}).get("owner") for s in names}
            raise Fail(EXIT_BUSY, f"빈 기기 없음({wait}초 대기). 사용 중: {held}. 조치: --wait 를 늘리거나 해당 작업에 반납 요청", held=held)
        time.sleep(5)


def need(serial, owner):
    """이 작업이 잡은 기기인지 확인하고 임대 갱신. 잠금 없이 기기를 만지지 않게."""
    lk = read_lock(serial)
    if not lk or stale(lk):
        raise Fail(EXIT_HELD, f"기기 {serial} 를 잡지 않음. 조치: device_test.py lock acquire --serial {serial} --owner {owner}")
    if lk.get("owner") != owner:
        raise Fail(EXIT_HELD, f"기기 {serial} 는 {lk.get('owner')} 가 사용 중. 조치: 다른 기기를 쓰거나 반납 뒤 다시", holder=lk.get("owner"))
    write_lock(serial, owner, lk.get("pid"))


# ---------- 명령 ----------

def cmd_devices(a, adb):
    return {"devices": devices(adb)}


def cmd_lock(a, adb):
    if a.command:
        cmd = a.command
        lk = acquire(adb, a.serial, a.owner, a.wait, pid=os.getpid())
        stay_on(adb, lk["serial"])
        t0 = time.time()
        try:
            rc = subprocess.call(cmd, env=dict(os.environ, LRM_DEVICE_SERIAL=lk["serial"]))
        finally:
            release(adb, lk["serial"])
        return {"serial": lk["serial"], "rc": rc, "sec": round(time.time() - t0, 1), "_rc": rc}
    if a.op == "acquire":
        lk = acquire(adb, a.serial, a.owner, a.wait)
        stay_on(adb, lk["serial"])
        return {"lock": lk}
    if a.op == "release":
        lk = read_lock(a.serial)
        if lk and lk.get("owner") != a.owner and not stale(lk):
            raise Fail(EXIT_HELD, f"{lk.get('owner')} 의 잠금이라 반납 안 함", holder=lk.get("owner"))
        release(adb, a.serial)
        return {"released": a.serial}
    if a.op == "status":
        return {"locks": [d for d in (read_lock(s) for s in sorted(os.listdir(LOCK_DIR)) if os.path.isdir(lock_path(s))) if d] if os.path.isdir(LOCK_DIR) else []}
    raise Fail(EXIT_USAGE, "lock 뒤에 acquire|release|status 또는 -- <명령>")


def cmd_install(a, adb):
    need(a.serial, a.owner)
    fetched = None
    if not a.apk:
        # 기본은 가장 최신 CI 개발 APK(12-09 오너: "가장 최신 빌드로"). 로컬 빌드는 원격 카탈로그 불일치로 첫 화면 못 감
        fetched = cmd_fetch(argparse.Namespace(repo=a.repo, workflow="release-build.yml", branch=None, run=None,
                                                prefix="android-dev-build-", out=FETCH_DIR, check=False), adb)
        a.apk = fetched["apk"]
    if not os.path.isfile(a.apk):
        raise Fail(EXIT_USAGE, f"APK 없음: {a.apk}")
    tid = target(adb, a.serial)
    wiped = False
    if a.wipe and APP in adb.run("shell", "pm", "list", "packages", APP, serial=tid, check=False).stdout:
        # 개발 앱만 지움. 출시 앱 패키지는 APP 와 달라 건드리지 않음
        adb.run("uninstall", APP, serial=tid, timeout=120)
        wiped = True
    t0 = time.time()
    p = adb.run("install", "-r", "-t", *(["-d"] if a.downgrade else []), a.apk, serial=tid, check=False, timeout=900)
    sec = round(time.time() - t0, 1)
    text = (p.stdout + p.stderr).strip()
    if p.returncode != 0 or "Success" not in text:
        hint = ""
        if "UPDATE_INCOMPATIBLE" in text or "signatures do not match" in text:
            hint = "기존 앱과 서명이 다름. 조치: 사람 승인 뒤 adb uninstall(데이터 삭제됨) 또는 다른 기기·에뮬레이터 사용. 이 도구는 앱을 지우지 않음"
        elif "VERSION_DOWNGRADE" in text:
            hint = "설치된 버전이 더 높음. 조치: 설치된 앱이 개발(디버그) 빌드면 --downgrade, 아니면 사람 승인 뒤 지우고 설치"
        raise Fail(EXIT_ADB, f"설치 실패(rc={p.returncode}): {text[-300:] or '출력 없음, adb 서버 끊김 의심'}" + (f". {hint}" if hint else ""), sec=sec)
    ver = adb.run("shell", "dumpsys", "package", APP, serial=tid, check=False).stdout
    m = re.search(r"versionName=(\S+)", ver)
    c = re.search(r"versionCode=(\d+)", ver)
    return {"serial": a.serial, "installed": APP, "version": m.group(1) if m else None,
            "code": int(c.group(1)) if c else None, "sec": sec, "wiped": wiped, "fetched": fetched}


def cmd_launch(a, adb):
    need(a.serial, a.owner)
    tid = target(adb, a.serial)
    act = adb.run("shell", "cmd", "package", "resolve-activity", "--brief", APP, serial=tid).stdout.strip().splitlines()
    if not act or "/" not in act[-1]:
        raise Fail(EXIT_ADB, f"{APP} 실행 화면 없음(미설치?). 조치: install 먼저")
    if a.clear_log:
        adb.run("logcat", "-c", serial=tid, check=False)
    if a.restart:
        adb.run("shell", "am", "force-stop", APP, serial=tid)
    adb.run("shell", "input", "keyevent", "KEYCODE_WAKEUP", serial=tid, check=False)
    p = adb.run("shell", "am", "start", "-W", "-n", act[-1], serial=tid).stdout
    m = re.search(r"TotalTime: (\d+)", p)
    return {"serial": a.serial, "activity": act[-1], "launch_ms": int(m.group(1)) if m else None}


def cmd_stop(a, adb):
    need(a.serial, a.owner)
    adb.run("shell", "am", "force-stop", APP, serial=target(adb, a.serial))
    return {"serial": a.serial, "stopped": APP}


def cmd_wait_log(a, adb):
    """logcat 에 패턴이 나올 때까지 대기(첫 화면 도달 판정 등). 앱 시작부터 걸린 시간을 재는 데 씀."""
    need(a.serial, a.owner)
    tid = target(adb, a.serial)
    rx = re.compile(a.pattern)
    t0, end = time.time(), time.time() + a.timeout
    while time.time() < end:
        log = adb.run("logcat", "-d", "-v", "time", serial=tid, check=False, timeout=60).stdout
        for line in log.splitlines():
            if rx.search(line):
                return {"serial": a.serial, "matched": line.strip()[:300], "waited_s": round(time.time() - t0, 1)}
        time.sleep(a.poll)
    raise Fail(EXIT_BUSY, f"{a.timeout}초 안에 로그 패턴 없음: {a.pattern}. 조치: logs 로 실제 로그 확인", waited_s=a.timeout)


def rec_state(serial):
    return os.path.join(lock_path(serial), "record.json")


def cmd_record(a, adb):
    need(a.serial, a.owner)
    tid = target(adb, a.serial)
    st = rec_state(a.serial)
    if a.op == "start":
        if os.path.exists(st):
            raise Fail(EXIT_HELD, "이미 녹화 중. 조치: record stop 먼저")
        sec = min(a.seconds, REC_MAX_S)
        adb.run("shell", "rm", "-f", REC_REMOTE, serial=tid, check=False)
        args = ["shell", "screenrecord", "--time-limit", str(sec)]
        if a.size:
            args += ["--size", a.size]
        proc = adb.popen(*args, REC_REMOTE, serial=tid)
        with open(st, "w") as f:
            json.dump({"pid": proc.pid, "at": time.time(), "limit": sec}, f)
        return {"serial": a.serial, "recording": True, "limit_s": sec, "note": "180초 넘으면 기기에서 자동 종료. 길게 찍으려면 stop 뒤 다시 start"}
    if a.op == "stop":
        try:
            with open(st) as f:
                r = json.load(f)
        except OSError:
            raise Fail(EXIT_USAGE, "녹화 중이 아님. 조치: record start 먼저")
        # SIGINT 로 끝내야 mp4 꼬리(moov)가 써짐. 강제 종료하면 재생 안 되는 파일
        adb.run("shell", "pkill", "-INT", "screenrecord", serial=tid, check=False)
        for _ in range(30):
            if not alive(r["pid"]) or subprocess.run(["ps", "-p", str(r["pid"])], capture_output=True).returncode:
                break
            time.sleep(0.5)
        try:
            os.killpg(r["pid"], signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        time.sleep(1)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        adb.run("pull", REC_REMOTE, a.out, serial=tid, timeout=300)
        adb.run("shell", "rm", "-f", REC_REMOTE, serial=tid, check=False)
        os.remove(st)
        return {"serial": a.serial, "file": os.path.abspath(a.out), "bytes": os.path.getsize(a.out), "sec": round(time.time() - r["at"], 1)}
    raise Fail(EXIT_USAGE, "record 뒤에 start|stop")


def cmd_logs(a, adb):
    need(a.serial, a.owner)
    tid = target(adb, a.serial)
    args = ["logcat", "-d", "-v", "time"]
    if a.filter == "app":
        pid = adb.run("shell", "pidof", APP, serial=tid, check=False).stdout.strip()
        if not pid:
            raise Fail(EXIT_ADB, f"{APP} 실행 중 아님. 조치: --filter unity 로 태그 필터를 쓰거나 launch 뒤 다시")
        args += ["--pid", pid.split()[0]]
    elif a.filter == "unity":
        args += UNITY_TAGS
    text = adb.run(*args, serial=tid, timeout=120).stdout
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text)
    errs = sum(1 for l in text.splitlines() if re.search(r"\b(E|F)/|Exception|FATAL", l))
    return {"serial": a.serial, "file": os.path.abspath(a.out), "lines": text.count("\n"), "error_lines": errs}


def cmd_screenshot(a, adb):
    need(a.serial, a.owner)
    data = adb.run("exec-out", "screencap", "-p", serial=target(adb, a.serial), binary=True).stdout
    if not data.startswith(b"\x89PNG"):
        raise Fail(EXIT_ADB, "스크린샷이 PNG 가 아님(화면 꺼짐·보안 화면?). 조치: 화면 켠 뒤 다시")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as f:
        f.write(data)
    return {"serial": a.serial, "file": os.path.abspath(a.out), "bytes": len(data)}


def cmd_fetch(a, adb):
    """CI 개발 APK 산출물을 받음. 로컬 빌드는 개발 서버 원격 카탈로그와 번들 이름이 달라 첫 화면까지 못 감(12-09)."""
    run = a.run
    if not run:
        q = subprocess.run(["gh", "run", "list", "-R", a.repo, "-w", a.workflow, "-s", "success", "-L", "30",
                            "--json", "databaseId,headBranch,displayTitle"], capture_output=True, text=True)
        if q.returncode:
            raise Fail(EXIT_ADB, f"gh run list 실패: {q.stderr.strip()[:200]}. 조치: gh auth status 확인")
        rows = [r for r in json.loads(q.stdout) if (not a.branch or r["headBranch"] == a.branch) and " dev " in f" {r['displayTitle']} "]
        if not rows:
            raise Fail(EXIT_BUSY, f"{a.workflow} 의 성공한 개발 빌드 없음(브랜치 {a.branch or '전체'}). 조치: --branch 를 바꾸거나 CI 개발 빌드 실행")
        run = str(rows[0]["databaseId"])
    arts = subprocess.run(["gh", "api", f"repos/{a.repo}/actions/runs/{run}/artifacts", "-q",
                           '.artifacts[]|select(.expired|not)|.name'], capture_output=True, text=True).stdout.split()
    name = next((n for n in arts if n.startswith(a.prefix)), None)
    if not name:
        raise Fail(EXIT_BUSY, f"실행 {run} 에 {a.prefix}* 산출물 없음(만료?). 있는 것: {arts}")
    if a.check:
        return {"run": run, "artifact": name}
    dest = os.path.join(a.out, f"{run}-{name}")
    apk = next((os.path.join(r, f) for r, _, fs in os.walk(dest) for f in fs if f.endswith(".apk")), None) if os.path.isdir(dest) else None
    t0 = time.time()
    if not apk:
        d = subprocess.run(["gh", "run", "download", run, "-R", a.repo, "-n", name, "-D", dest], capture_output=True, text=True)
        if d.returncode:
            raise Fail(EXIT_ADB, f"산출물 받기 실패: {d.stderr.strip()[:200]}")
        apk = next((os.path.join(r, f) for r, _, fs in os.walk(dest) for f in fs if f.endswith(".apk")), None)
    if not apk:
        raise Fail(EXIT_ADB, f"{name} 안에 APK 없음: {dest}")
    return {"run": run, "artifact": name, "apk": apk, "sec": round(time.time() - t0, 1)}


def cmd_tap(a, adb):
    """화면 비율 좌표(0~1)로 누름. 기기 해상도가 달라도 같은 버튼을 누르게."""
    need(a.serial, a.owner)
    tid = target(adb, a.serial)
    m = re.search(r"(\d+)x(\d+)", adb.run("shell", "wm", "size", serial=tid).stdout.splitlines()[-1])
    w, h = int(m.group(1)), int(m.group(2))
    x, y = int(w * a.x), int(h * a.y)
    adb.run("shell", "input", "tap", str(x), str(y), serial=tid)
    return {"serial": a.serial, "x": x, "y": y, "size": f"{w}x{h}"}


def parser():
    p = argparse.ArgumentParser(prog="device_test.py", description=__doc__, epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def dev(sp, owner=True):
        sp.add_argument("--serial", required=True, help="기기 시리얼(devices 의 serial). lock 은 any 허용")
        if owner:
            sp.add_argument("--owner", required=True, help="잠금 주인 이름. 예: lrm:LRM-1119")
        return sp

    sub.add_parser("devices", help="연결 기기를 시리얼로 묶어 목록·잠금 상태 출력")
    lk = sub.add_parser("lock", help="기기 잠금: acquire|release|status 또는 -- <명령>(끝나면 자동 반납)",
                        epilog="예: lock acquire --serial any --owner lrm:LRM-1 --wait 600\n    lock --serial any --owner crawl -- bash device-crawl.sh",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    lk.add_argument("op", nargs="?", choices=["acquire", "release", "status"])
    lk.add_argument("--serial", default="any")
    lk.add_argument("--owner", default="")
    lk.add_argument("--wait", type=int, default=0, help="빈 기기를 기다릴 초(기본 0 = 바로 실패)")
    s = sub.add_parser("fetch", help="CI 개발 APK 산출물 받기(이미 받았으면 재사용). 기기 잠금 불필요")
    s.add_argument("--repo", default="Basakansoft/LoveRevolutionMaker")
    s.add_argument("--workflow", default="release-build.yml")
    s.add_argument("--branch", help="예: release/v1.0.4 (없으면 가장 최근 개발 빌드)")
    s.add_argument("--run", help="실행 ID 직접 지정")
    s.add_argument("--prefix", default="android-dev-build-")
    s.add_argument("--out", default=FETCH_DIR)
    s.add_argument("--check", action="store_true", help="받지 않고 산출물이 있는지만 확인(APK 는 수백 MB 라 짧은 사전 점검용)")
    s = dev(sub.add_parser("install", help="APK 설치(-r). 앱을 지우지 않음, 서명 충돌은 원인·조치로 실패"))
    s.add_argument("--apk", help="없으면 가장 최신 CI 개발 APK 를 받아 설치")
    s.add_argument("--repo", default="Basakansoft/LoveRevolutionMaker")
    s.add_argument("--wipe", action="store_true", help=f"설치 전 {APP} 를 데이터째 지움. 사람 승인을 받은 기기에만")
    s.add_argument("--downgrade", action="store_true", help="낮은 버전 코드로 덮어 설치(-d, 데이터 유지). 설치된 앱이 디버그 빌드일 때만 됨")
    s = dev(sub.add_parser("launch", help="앱 실행(am start -W), 시작 시간 ms 출력"))
    s.add_argument("--clear-log", action="store_true", help="실행 전 logcat 비움")
    s.add_argument("--restart", action="store_true", help="실행 전 강제 종료")
    dev(sub.add_parser("stop", help="앱 강제 종료"))
    s = dev(sub.add_parser("wait-log", help="logcat 에 정규식이 나올 때까지 대기"))
    s.add_argument("--pattern", required=True)
    s.add_argument("--timeout", type=int, default=300)
    s.add_argument("--poll", type=float, default=2)
    s = dev(sub.add_parser("record", help="화면 녹화 start|stop(stop 이 파일을 꺼냄)"))
    s.add_argument("op", choices=["start", "stop"])
    s.add_argument("--seconds", type=int, default=REC_MAX_S, help="최대 180")
    s.add_argument("--size", help="예: 720x1600 (기본 기기 해상도)")
    s.add_argument("--out", default="device-record.mp4")
    s = dev(sub.add_parser("logs", help="logcat 저장. --filter app(앱 pid)|unity(Unity·크래시 태그)|all"))
    s.add_argument("--out", required=True)
    s.add_argument("--filter", choices=["app", "unity", "all"], default="unity")
    s = dev(sub.add_parser("tap", help="화면 비율 좌표로 누르기. 예: --x 0.78 --y 0.58"))
    s.add_argument("--x", type=float, required=True)
    s.add_argument("--y", type=float, required=True)
    s = dev(sub.add_parser("screenshot", help="PNG 스크린샷"))
    s.add_argument("--out", required=True)
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # "--" 뒤는 잠금을 쥔 채 돌릴 명령. argparse REMAINDER 는 옵션까지 삼켜 직접 나눔
    cmd = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv
    a = parser().parse_args(argv)
    a.command = cmd
    if a.cmd == "lock" and not a.owner and (a.command or a.op in ("acquire", "release")):
        out({"ok": False, "error": "--owner 필요. 예: --owner lrm:LRM-1"})
        return EXIT_USAGE
    fn = globals()["cmd_" + a.cmd.replace("-", "_")]
    try:
        r = fn(a, Adb())
    except Fail as e:
        out(dict({"ok": False, "error": e.msg}, **e.extra))
        return e.code
    rc = r.pop("_rc", 0)
    out(dict({"ok": rc == 0}, **r))
    return rc


if __name__ == "__main__":
    sys.exit(main())
