#!/usr/bin/env python3
"""이 맥 디스크 여유·윈도우 PC 접속 점검. 문제가 생기면 이 맥 Orca 작업판 알림(board_notify) 1회, 복구되면 복구 1회.

disk: 홈 볼륨 여유가 LRM_DISK_ALERT_GB(기본 10)GB 미만이면 경고. panel_collect.sh 가 90초마다 함께 부름.
pc:   ssh <호스트>(기본 home, LRM_PC_HOST) 에 BatchMode 로 접속해 exit. PC_FAILS 회 연속 실패하면 경고.
      배포·실기 QA(qa_deploy.py·steam_delivery)가 이 PC 한 대에 묶여 있어 꺼지면 무기한 대기함(12-06 검수 P5).
      자동 실행은 설치하지 않음. 설치법은 hubs/docs/host-watch.md.
중복 방지: <작업 폴더>/host-watch.json 에 점검별 상태(연속 실패 수·경고 보냄)를 둠. 같은 장애는 복구 전까지 한 번만 알림.

사용: host_watch.py disk|pc [--dry-run]   --dry-run 은 보낼 알림을 출력만 하고 상태를 바꾸지 않음
환경: LRM_HUB_DIR 작업 폴더 · LRM_DISK_ALERT_GB · LRM_PC_HOST · LRM_NOTIFY 알림 명령(기본 같은 폴더 board_notify.py) · LRM_SSH ssh 실행 파일(시험용)
종료 코드: 0 정상, 3 문제 있음(경고 상태), 2 인자 오류
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
STATE = "host-watch.json"
PC_FAILS = 2  # 한 번 끊김은 Tailscale 재연결·절전 깨기로 흔함
SSH_TIMEOUT_S = 15  # qa_deploy.py 의 ConnectTimeout 과 같음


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


def notify(kind, text, dry):
    if dry:
        print(f"[dry-run] {kind}: {text}")
        return True
    cmd = os.environ.get("LRM_NOTIFY") or os.path.join(HERE, "board_notify.py")
    r = subprocess.run([sys.executable, cmd, "post", "--kind", kind, "--source", "host_watch", text],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.stderr.write(f"알림 실패(종료 {r.returncode}): {r.stderr.strip()[:200]} — 다음 회차에 다시 보냄\n")
    return r.returncode == 0


def check_disk():
    """(문제 여부, 문구)"""
    limit = float(os.environ.get("LRM_DISK_ALERT_GB") or 10)
    free = round(shutil.disk_usage(os.path.expanduser("~")).free / 1024 ** 3, 1)
    return free < limit, f"이 맥 디스크 여유 {free}GB (기준 {limit:g}GB)"


def check_pc():
    host = os.environ.get("LRM_PC_HOST") or "home"
    cmd = [os.environ.get("LRM_SSH") or "ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={SSH_TIMEOUT_S}", host, "exit"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=SSH_TIMEOUT_S + 10)
        why = (r.stderr.strip().splitlines() or [f"종료 {r.returncode}"])[-1][:160] if r.returncode else ""
    except (OSError, subprocess.TimeoutExpired) as e:
        why = type(e).__name__
    return bool(why), f"윈도우 PC(ssh {host}) 접속 " + (f"실패: {why}" if why else "정상")


def main(argv=None):
    p = argparse.ArgumentParser(prog="host_watch.py", description="디스크 여유·윈도우 PC 접속 점검")
    p.add_argument("check", choices=("disk", "pc"))
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    bad, text = check_disk() if a.check == "disk" else check_pc()
    data = load()
    st = data.get(a.check, {"fails": 0, "warned": False})
    st["fails"] = st["fails"] + 1 if bad else 0
    need = PC_FAILS if a.check == "pc" else 1
    sent = True
    if bad and st["fails"] >= need and not st["warned"]:
        how = ("디스크 정리(워크스페이스·Library/Caches)" if a.check == "disk"
               else "PC 전원·절전·Tailscale 확인. 배포·실기 QA 는 PC 복구까지 대기")
        sent = notify(f"host-{a.check}", f"⚠️ {text} — 조치: {how}", a.dry_run)
        st["warned"] = sent
    elif not bad and st["warned"]:
        sent = notify(f"host-{a.check}", f"✅ 복구: {text}", a.dry_run)
        st["warned"] = not sent
    print(text)
    if not a.dry_run:
        data[a.check] = st
        save(data)
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
