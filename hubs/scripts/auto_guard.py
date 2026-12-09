#!/usr/bin/env python3
"""헛도는 예약 자동화 멈춤 가드. 같은 이유로 연속 LIMIT 회 아무 일도 못 하면 모델 세션 없이 건너뛰고 오너에게 한 번만 알림.

gate   — 자동화 precheck 에서 부름. 점검 명령(--check 이유=명령)을 차례로 돌려 처음 실패한 이유를 기록하고 종료 1(건너뜀).
         같은 이유 LIMIT 회째에 알림 1회. 모두 통과하면 기록을 지우고(알렸던 경우 '다시 돈다' 1회) 종료 0.
         report 가 건너뛰기를 켠 이유는 그 이유의 점검이 등록돼 있으면 그 결과로, 없으면 --retry-hours 마다 한 번 실행을 열어 다시 봄.
report — 모델 실행이 끝에 부름. --noop --reason 이면 헛돈 회차 기록, 같은 이유 LIMIT 회면 다음 gate 부터 건너뜀 + 알림 1회.
         --worked 면 기록 초기화(건너뛰다 풀린 경우 '다시 돈다' 1회).
알림: hub_report.py outbox(통합 봇 자동화가 항목으로 옮김). 주제 = 작업 G<자동화 id 앞 8자> 라 같은 자동화의 알림은 한 항목의 댓글로 쌓임.
  Slack·봇 기억(MEMORY.md)에는 쓰지 않음.
상태: <LRM_HUB_DIR>/auto-guard/<자동화 id>.json — {reason, n, source(gate|report), alerted, fix, probe_at}

사용 예:
  auto_guard.py gate --id 68bf1b80-… --name '스모크 트리아지' \\
      --check 'firebase=firebase projects:list --json' --fix 'firebase=터미널에서 firebase login --reauth' \\
      --check 'qa-smoke=test -d ~/orca/workspaces/LoveRevolutionMaker/qa-smoke'
  auto_guard.py report --id 68bf1b80-… --noop --reason firebase --fix 'firebase login --reauth'
  auto_guard.py report --id 68bf1b80-… --worked
  auto_guard.py status --id 68bf1b80-… --json
  auto_guard.py reset --id 68bf1b80-…
환경: LRM_HUB_DIR 상태 폴더(기본 ~/.config/lrm-hubs) · LRM_GUARD_NOW 현재 시각(epoch 초, 시험용)
종료 코드: gate 0 실행 / 1 건너뜀 · report·status·reset 0 · 2 인자 오류 · 3 허용 목록 밖 이유 키(report). 상태 파일을 못 읽으면 빈 기록으로 봄(실행 쪽)
"""
import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import time

NONE_ALIVE = "nothing-to-check"  # --soft 기능이 모두 죽었을 때의 이유 키
LIMIT = 3  # 같은 이유 연속 횟수. 이만큼 쌓이면 건너뛰고 알림
CHECK_TIMEOUT_S = 40  # 점검 명령 하나의 상한. precheck 제한(60초) 안에 끝나게
HERE = os.path.dirname(os.path.realpath(__file__))
ID_RE = re.compile(r"^[A-Za-z0-9-]{4,64}$")
KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def now() -> float:
    return float(os.environ.get("LRM_GUARD_NOW") or time.time())


def state_dir() -> str:
    return os.path.join(os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs")), "auto-guard")


@contextlib.contextmanager
def locked(aid: str):
    """자동화 하나의 기록을 잠그고 읽어 넘김. 블록이 끝나면 저장(빈 dict 면 파일 삭제)"""
    os.makedirs(state_dir(), exist_ok=True)
    path = os.path.join(state_dir(), f"{aid}.json")
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            rec = {}
        yield rec
        if not rec:
            with contextlib.suppress(OSError):
                os.remove(path)
            return
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)


def notify(aid: str, name: str, text: str) -> bool:
    """오너 알림 1건을 허브 보고 outbox 에. 본문에 날짜를 넣어 다음 번 같은 이유가 중복으로 버려지지 않게 함"""
    stamp = time.strftime("%m-%d %H:%M", time.localtime(now()))
    cmd = [sys.executable, os.path.join(HERE, "hub_report.py"), "add", "--hub", "auto-guard",
           "--task", f"G{aid.replace('-', '')[:8]}", "--kind", "warn", "--auto", "--json",
           "--text", f"[{stamp}] 자동화 「{name or aid}」 {text}"[:400]]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as err:
        sys.stderr.write(f"경고: 알림 기록 실패({type(err).__name__}) — hub_report.py 경로 확인\n")
        return False
    if out.returncode:
        sys.stderr.write(f"경고: 알림 기록 실패(종료 {out.returncode}) — {out.stderr.strip()[:200]}\n")
    return out.returncode == 0


def stop_text(rec: dict) -> str:
    fix = f"\n조치: {rec['fix']}" if rec.get("fix") else ""
    return f"같은 이유로 {rec['n']}회 연속 헛돌아 건너뜀(고쳐지면 자동 재개).\n이유: {rec['reason']}{fix}"


def bump(rec: dict, reason: str, source: str, fix: str) -> None:
    """같은 이유면 횟수 +1, 다르면 1부터. 이유가 바뀌면 알림 여부도 새로"""
    if rec.get("reason") == reason:
        rec["n"] = rec.get("n", 0) + 1
    else:
        rec.clear()
        rec.update(reason=reason, n=1, alerted=False)
    rec["source"] = source
    if fix:
        rec["fix"] = fix


def clear(rec: dict, aid: str, name: str) -> bool:
    """기록 초기화. 알렸던 건이면 '다시 돈다' 1회. 반환 = 재개 알림을 보냈는지"""
    resumed = bool(rec.get("alerted"))
    reason = rec.get("reason", "")
    rec.clear()
    if resumed:
        notify(aid, name, f"다시 돎. 이유 '{reason}' 해소 확인.")
    return resumed


def run_check(cmd: str) -> bool:
    try:
        out = subprocess.run(cmd, shell=True, capture_output=True, timeout=CHECK_TIMEOUT_S, cwd=state_dir())
    except subprocess.TimeoutExpired:
        return False
    return out.returncode == 0


def pairs(items: list, flag: str) -> dict:
    res = {}
    for it in items:
        key, sep, val = it.partition("=")
        if not sep or not KEY_RE.match(key) or not val.strip():
            raise SystemExit(f"오류: {flag} '{it}' 형식 — '이유=값'(이유는 영문·숫자·._- 40자 이내)")
        res[key] = val
    return res


def soft_track(aid: str, name: str, soft: dict, ok: dict, fixes: dict, quiet: bool) -> dict:
    """기능별 점검의 연속 실패를 키마다 셈. 3회째 알림 1회, 통과하면 알렸던 키만 재개 알림 1회.
    quiet = 모든 기능이 죽어 실행 자체를 건너뛰는 회차. 그 회차엔 키별 알림을 미뤄 '할 일 없음' 알림 하나만 나가게 함"""
    for key, alive in ok.items():
        st = soft.setdefault(key, {"n": 0, "alerted": False})
        if alive:
            if st.get("alerted"):
                notify(aid, name, f"'{key}' 다시 정상. 해당 단계 재개.")
            soft.pop(key)
            continue
        st["n"] += 1
        if st["n"] >= LIMIT and not st["alerted"] and not quiet:
            fix = f"\n조치: {fixes[key]}" if fixes.get(key) else ""
            st["alerted"] = notify(aid, name, f"'{key}' 가 {st['n']}회 연속 실패. 나머지만 돌리는 중.{fix}")
    return {k: v["n"] for k, v in soft.items()}


def gate(aid: str, name: str, checks: dict, fixes: dict, retry_h: float, soft_checks: dict | None = None,
         keys: list | None = None) -> dict:
    os.makedirs(state_dir(), exist_ok=True)
    soft_checks = soft_checks or {}
    if keys is not None:
        save_keys(aid, keys)
    failed = next((k for k, cmd in checks.items() if not run_check(cmd)), "")
    ok = {k: run_check(cmd) for k, cmd in soft_checks.items()} if not failed else {}
    if ok and not any(ok.values()):  # 기능이 하나도 안 살아 있으면 할 일 없음
        failed = NONE_ALIVE
    with locked(aid) as rec:
        soft = rec.pop("soft", {})
        try:
            down = soft_track(aid, name, soft, ok, fixes, quiet=failed == NONE_ALIVE) if ok else {}
            res = _gate(aid, name, rec, failed, checks, fixes, retry_h)
            if down:
                res["down"] = down
            return res
        finally:
            if soft:
                rec["soft"] = soft


def _gate(aid: str, name: str, rec: dict, failed: str, checks: dict, fixes: dict, retry_h: float) -> dict:
    if failed:
        bump(rec, failed, "gate", fixes.get(failed, ""))
        if rec["n"] >= LIMIT and not rec.get("alerted"):
            rec["alerted"] = notify(aid, name, stop_text(rec))
        return {"run": False, "reason": failed, "n": rec["n"], "alerted": rec.get("alerted", False)}
    if rec.get("source") == "report" and rec.get("n", 0) < LIMIT:  # 헛돈 횟수를 세는 중. 점검 통과만으로 지우지 않음
        return {"run": True}
    if rec.get("source") == "report" and rec.get("reason") not in checks:
        if now() - rec.get("probe_at", 0) < retry_h * 3600:  # 확인할 점검이 없어 정해진 간격마다 한 번만 실행을 열어 봄
            return {"run": False, "reason": rec["reason"], "n": rec["n"], "alerted": rec.get("alerted", False)}
        rec["probe_at"] = now()
        return {"run": True, "probe": True, "reason": rec["reason"]}
    resumed = clear(rec, aid, name) if rec else False
    return {"run": True, "resumed": resumed}


def keys_path(aid: str) -> str:
    return os.path.join(state_dir(), f"{aid}.keys")


def save_keys(aid: str, keys: list) -> None:
    with open(keys_path(aid) + ".tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(keys) + "\n")
    os.replace(keys_path(aid) + ".tmp", keys_path(aid))


def allowed_keys(aid: str) -> list:
    """gate --keys 가 등록한 report 이유 키. 등록 전이면 빈 목록(제한 없음)"""
    try:
        with open(keys_path(aid), encoding="utf-8") as f:
            return [k for k in f.read().split() if k]
    except OSError:
        return []


def report(aid: str, name: str, noop: bool, reason: str, fix: str) -> dict:
    with locked(aid) as rec:
        soft = rec.pop("soft", None)
        try:
            return _report(aid, name, rec, noop, reason, fix)
        finally:
            if soft:
                rec["soft"] = soft


def _report(aid: str, name: str, rec: dict, noop: bool, reason: str, fix: str) -> dict:
    if not noop:
        return {"cleared": bool(rec), "resumed": clear(rec, aid, name) if rec else False}
    probe_at = rec.get("probe_at", 0)
    bump(rec, reason, "report", fix)
    if probe_at:
        rec["probe_at"] = probe_at
    if rec["n"] >= LIMIT and not rec.get("alerted"):
        rec["alerted"] = notify(aid, name, stop_text(rec))
    return {"reason": reason, "n": rec["n"], "skipping": rec["n"] >= LIMIT, "alerted": rec["alerted"]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="auto_guard.py", description=__doc__.split("\n", 1)[0],
                                epilog=__doc__.split("사용 예:", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--id", required=True, help="Orca 자동화 id")
        sp.add_argument("--name", default="", help="알림에 쓸 자동화 이름")
        sp.add_argument("--json", action="store_true", help="결과를 JSON 한 줄로")

    g = sub.add_parser("gate", help="precheck: 점검 실패면 기록하고 종료 1, 통과면 종료 0")
    common(g)
    g.add_argument("--check", action="append", default=[], help="'이유=셸 명령'(종료 0 = 통과, 반복 가능, 적은 순서대로)")
    g.add_argument("--fix", action="append", default=[], help="'이유=고칠 방법'(알림에 씀)")
    g.add_argument("--soft", action="append", default=[], help=f"'기능=셸 명령'. 실패해도 실행은 하되 기능별로 연속 실패를 세어 알림. 모두 실패면 이유 {NONE_ALIVE} 로 건너뜀")
    g.add_argument("--keys", help="report --noop 에 허용할 이유 키(쉼표 구분). 등록 뒤 목록 밖 키는 거부")
    g.add_argument("--retry-hours", type=float, default=6, help="점검이 없는 이유로 건너뛰는 중일 때 실행을 열어 볼 간격(기본 6)")
    r = sub.add_parser("report", help="모델 실행 끝: 헛돈 회차(--noop --reason) 또는 일한 회차(--worked) 기록")
    common(r)
    m = r.add_mutually_exclusive_group(required=True)
    m.add_argument("--noop", action="store_true", help="이번 회차에 아무 일도 못 함")
    m.add_argument("--worked", action="store_true", help="이번 회차에 하나라도 실제로 함")
    r.add_argument("--reason", default="", help="(--noop) 이유 키. 영문·숫자·._- 40자 이내. gate 의 --check 이유와 같게 쓰면 그 점검으로 해소를 판단")
    r.add_argument("--fix", default="", help="(--noop) 고칠 방법 한 줄")
    s = sub.add_parser("status", help="기록 보기(바꾸지 않음)")
    common(s)
    x = sub.add_parser("reset", help="기록 지우기(알림 없음)")
    common(x)
    a = p.parse_args(argv)
    if not ID_RE.match(a.id):
        sys.stderr.write("오류: --id 형식 — Orca 자동화 id(영문·숫자·- 4~64자)\n")
        return 2
    try:
        if a.cmd == "gate":
            keys = [k for k in (a.keys or "").split(",") if k] if a.keys is not None else None
            if keys and any(not KEY_RE.match(k) for k in keys):
                sys.stderr.write("오류: --keys 형식 — 쉼표로 구분한 이유 키(영문·숫자·._- 40자 이내)\n")
                return 2
            res = gate(a.id, a.name, pairs(a.check, "--check"), pairs(a.fix, "--fix"), a.retry_hours,
                       pairs(a.soft, "--soft"), keys)
        elif a.cmd == "report":
            if a.noop and not KEY_RE.match(a.reason):
                sys.stderr.write("오류: --noop 에는 --reason <이유 키>(영문·숫자·._- 40자 이내) 필요\n")
                return 2
            allow = allowed_keys(a.id)
            if a.noop and allow and a.reason not in allow:
                sys.stderr.write(f"오류: 이유 키 '{a.reason}' 는 허용 목록 밖 — 다음 중 하나: {', '.join(allow)}\n")
                return 3
            res = report(a.id, a.name, a.noop, a.reason, a.fix)
        else:
            with locked(a.id) as rec:
                res = dict(rec)
                if a.cmd == "reset":
                    rec.clear()
    except SystemExit as err:
        sys.stderr.write(f"{err}\n")
        return 2
    print(json.dumps(res, ensure_ascii=False) if a.json else " ".join(f"{k}={v}" for k, v in res.items()) or "기록 없음")
    if a.cmd == "gate" and not res["run"]:
        sys.stderr.write(f"건너뜀: {res['reason']} {res['n']}회째 — `auto_guard.py status --id {a.id}`\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
