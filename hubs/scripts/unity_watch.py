#!/usr/bin/env python3
"""Unity 에디터 메모리·무응답 감시. 기준을 넘으면 작업판 알림(board_notify) 1회, 회복되면 회복 1회. 메모리·무응답은 종료하지 않음(승인 뒤 사람이 kill). 슬롯을 쥔 유휴 에디터(user 등급 제외)만 끔(12-15).

12-09: 슬롯 밖 에디터 하나가 시험이 멈춘 채 녹화를 이어 42GB 까지 커지고 응답이 없었지만 아무도 몰라 스왑 150GB·자리 1로 묶임.
rss:  에디터 1개(임포트 작업자 제외, 자식 포함 안 함) RSS 가 RSS_MAX_GB 초과.
hang: 'unity command --project-path <프로젝트> editor status' 가 PROBE_TIMEOUT_S 안에 답하지 않은 상태가 HANG_S 이상 이어짐.
      시간 초과만 무응답으로 셈. CLI 없음·파이프라인 미설치 같은 다른 실패는 '모름'으로 두고 알리지 않음.
상태: <LRM_HUB_DIR>/unity-watch.json 에 pid 별(무응답 시작 시각·보낸 경고). 죽은 pid 는 지움.

사용: unity_watch.py [--dry-run]   --dry-run 은 보낼 알림을 출력만 하고 상태를 바꾸지 않음
환경: LRM_HUB_DIR(기본 ~/.config/lrm-hubs) · LRM_NOTIFY 알림 명령(기본 같은 폴더 board_notify.py)
      LRM_UNITY_RSS_MAX_GB · LRM_UNITY_HANG_S(기준 덮어쓰기) · LRM_UNITY_CLI(기본 unity)
      LRM_PS_RSS(시험용: 'pid rss_kb command' 줄 파일) · LRM_UNITY_PROBE(시험용: 프로젝트 경로를 받는 응답 확인 명령, 124 = 시간 초과)
종료 코드: 0 정상, 3 경고 상태 에디터 있음, 2 인자 오류
설치: hubs/docs/unity-watch.md
"""
import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import unity_res  # noqa: E402

# 기준값. 설정은 여기 한 곳(환경 변수로만 덮어씀)
# 16GB: 12-09 기준 평소 에디터 최대 RSS 7GB(unity-run 기록 상위)의 2배 남짓. 42GB 사고는 확실히 잡음
RSS_MAX_GB = float(os.environ.get("LRM_UNITY_RSS_MAX_GB") or 16)
HANG_S = int(os.environ.get("LRM_UNITY_HANG_S") or 600)
PROBE_TIMEOUT_S = 20
# 유휴 회수: CPU 가 IDLE_CPU% 미만이고 Logs/ 갱신이 IDLE_S 넘게 없는 상태를 연속 두 회차 보면 TERM, GRACE_S 뒤에도 살아 있으면 KILL. user 등급은 회수 안 함
IDLE_S = int(os.environ.get("LRM_UNITY_IDLE_S") or 600)
IDLE_CPU = 2.0
GRACE_S = int(os.environ.get("LRM_UNITY_RECLAIM_GRACE_S") or 30)
KEEP_TIERS = ("user",)
STATE = "unity-watch.json"
TIMEOUT_RC = 124


def hub_dir():
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def load():
    try:
        with open(os.path.join(hub_dir(), STATE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(data):
    path = os.path.join(hub_dir(), STATE)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def editors():
    """[(pid, rss_mb, 프로젝트)]"""
    fixed = os.environ.get("LRM_PS_RSS")
    if fixed:
        with open(fixed, encoding="utf-8") as f:
            out = f.read()
    else:
        out = subprocess.run(["/bin/ps", "-A", "-o", "pid=,rss=,command="], capture_output=True, text=True).stdout
    rows = []
    for ln in out.splitlines():
        f = ln.split(None, 2)
        if len(f) == 3 and f[0].isdigit() and f[1].isdigit() and unity_res.is_editor(f[2]):
            rows.append((int(f[0]), int(f[1]) // 1024, unity_res.project_of(f[2])))
    return rows


def responds(project):
    """True 응답 / False 시간 초과 / None 모름"""
    fake = os.environ.get("LRM_UNITY_PROBE")
    cmd = [fake, project] if fake else [os.environ.get("LRM_UNITY_CLI") or "unity", "command", "--project-path", project, "editor", "status"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        return None
    if r.returncode == TIMEOUT_RC:
        return False
    return True if r.returncode == 0 else None


def slot_root():
    return os.environ.get("LRM_UNITY_SLOT_DIR") or "/tmp/lrm-unity-slots"


def cpu_table():
    fixed = os.environ.get("LRM_PS_CPU")
    if fixed:
        with open(fixed, encoding="utf-8") as f:
            out = f.read()
    else:
        out = subprocess.run(["/bin/ps", "-A", "-o", "pid=,%cpu="], capture_output=True, text=True).stdout
    cpu = {}
    for ln in out.split("\n"):
        f = ln.split()
        if len(f) == 2 and f[0].isdigit():
            cpu[int(f[0])] = float(f[1])
    return cpu


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def log_age(proj, now):
    times = [os.path.getmtime(p) for p in glob.glob(os.path.join(proj, "Logs", "*")) if os.path.isfile(p)]
    return now - max(times) if times else None


def stop(pid):
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(GRACE_S):
            time.sleep(1)
            os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)
        return "KILL"
    except ProcessLookupError:
        return "TERM"


def reclaim(data, now, dry):
    """슬롯을 쥔 유휴 에디터를 끔. 에디터가 끝나면 unity-run 이 슬롯을 반납해 대기 작업이 받음"""
    table, cpu, seen = unity_res.ps_table(), cpu_table(), {}
    for path in unity_res._slot_dirs(slot_root()):
        tier, name = read(os.path.join(path, "tier")) or "maint", read(os.path.join(path, "name"))
        if tier in KEEP_TIERS:
            continue
        cmds = {p: c for p, _, c in table}
        for pid in sorted(unity_res.descendants(unity_res._slot_pids(path), table)):
            if not unity_res.is_editor(cmds.get(pid, "")):
                continue
            proj = unity_res.project_of(cmds[pid])
            age = log_age(proj, now) if proj != "?" else None
            idle = cpu.get(pid, 100.0) < IDLE_CPU and age is not None and age >= IDLE_S
            key = f"idle:{pid}"
            if not idle:
                continue
            seen[key] = data.get(key, now)
            if seen[key] >= now:
                continue
            how = "dry-run" if dry else stop(pid)
            seen.pop(key)
            line = f"♻️ 유휴 Unity 회수({how}) — {os.path.basename(path)} · {name} · {tier} · pid {pid} · {proj} · 로그 {int(age // 60)}분 무변화"
            print(line)
            notify("unity-reclaim", line, dry)
    return seen


def notify(kind, text, dry):
    if dry:
        print(f"[dry-run] {kind}: {text}")
        return True
    cmd = os.environ.get("LRM_NOTIFY") or os.path.join(HERE, "board_notify.py")
    r = subprocess.run([sys.executable, cmd, "post", "--kind", kind, "--source", "unity_watch", text],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.stderr.write(f"알림 실패(종료 {r.returncode}): {r.stderr.strip()[:200]} — 다음 회차에 다시 보냄\n")
    return r.returncode == 0


def check(pid, rss_mb, proj, st, now, dry):
    """st(pid 상태)를 고치고 경고 여부를 돌려줌"""
    how = f"조치: 작업 주인 확인 뒤 승인 받고 kill {pid} (자동 종료 안 함)"
    over = rss_mb > RSS_MAX_GB * 1024
    if over and not st.get("rss"):
        st["rss"] = notify("unity-rss", f"⚠️ Unity 에디터 메모리 {rss_mb / 1024:.1f}GB > {RSS_MAX_GB:g}GB — pid {pid} · {proj}. {how}", dry)
    elif not over and st.get("rss"):
        st["rss"] = not notify("unity-rss", f"✅ 회복: Unity 에디터 메모리 {rss_mb / 1024:.1f}GB — pid {pid} · {proj}", dry)

    ok = responds(proj) if proj != "?" else None
    if ok is False:
        st.setdefault("slow_since", now)
    elif ok is True:
        st.pop("slow_since", None)
    hung = "slow_since" in st and now - st["slow_since"] >= HANG_S
    if hung and not st.get("hang"):
        mins = int((now - st["slow_since"]) // 60)
        st["hang"] = notify("unity-hang", f"⚠️ Unity 에디터 {mins}분째 응답 없음 — pid {pid} · {proj} · {rss_mb / 1024:.1f}GB. {how}", dry)
    elif ok is True and st.get("hang"):
        st["hang"] = not notify("unity-hang", f"✅ 회복: Unity 에디터 응답 — pid {pid} · {proj}", dry)
    return over or hung


def main(argv=None):
    p = argparse.ArgumentParser(prog="unity_watch.py", description="Unity 에디터 메모리·무응답 감시(알림만)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    now = time.time()
    data = load()
    new, bad = reclaim(data, now, a.dry_run), False
    for pid, rss_mb, proj in editors():
        st = dict(data.get(str(pid), {}))
        bad |= check(pid, rss_mb, proj, st, now, a.dry_run)
        new[str(pid)] = st
        print(f"pid {pid} · {rss_mb / 1024:.1f}GB · {proj}" + (" · 무응답" if "slow_since" in st else ""))
    if not a.dry_run:
        save(new)
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
