#!/usr/bin/env python3
"""PR 스모크 3단계(판정): runs/<pr>-<기기>/ 의 기록으로 PR별 통과·실패·확인 불가를 verdicts.json 에 씀.

기기 1대 판정(먼저 걸린 것이 사유, 모두 모음):
  crash  exit-info 에 실행 시작 뒤 reason 4(CRASH)·5(CRASH_NATIVE)
  anr    exit-info 에 실행 시작 뒤 reason 6(ANR), 또는 logcat 'ANR in <앱>'
  log    logcat 오류 건(log_error 정규식, log_ignore 제외, 빌드 공통 오류 제외)이 log_error_max 초과
         빌드 공통 오류: 그 기기에서 돈 실행 대부분(common_ratio)에 같은 지문으로 나온 오류. PR 판정에서 빼고 verdicts.json common 에 남김
  screen 기준 화면(baseline_dir/<입구>-<기기>.png)과 다른 칸 비율이 screen_diff_max 초과. 기준이 없으면 비교 안 함
  boot   boot_fail 정규식 줄이 있으면(로딩 멈춤) 튕김이 없는 한 그 기기는 확인 불가
  login  부팅 직후·끝 화면이 로그인 기준 화면(baseline_dir/<login_screen>-<기기>.png)과 같으면 튕김이 없는 한 확인 불가
  item   점검 항목은 조작하지 않아 '확인 불가'로 남김(사람·입구 시나리오가 볼 것). 판정을 실패로 만들지 않음
PR 판정: 한 기기라도 실패면 fail. 모든 기기가 돌지 못했으면(오류·빌드 미포함·잠금 실패) na. route skip 이면 skip. 그 밖 pass.
빠진 폰: 잠금·설치 실패나 끝에 끊긴 폰은 verdicts.json missing 에 남김(아침 보고에 이름이 나옴).
화면 비교는 Pillow 가 있는 image_python 으로 이 파일의 diff 하위 명령을 따로 띄움(이 저장소 python 에 Pillow 의존 없음).

사용: pr_smoke_judge.py [--day D]  ·  pr_smoke_judge.py diff A.png B.png (비율 출력, 내부용)
종료: 0 기록 · 1 정책 표·시나리오 없음 · 2 인자 오류
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import pr_smoke_core as core  # noqa: E402
import qa_policy  # noqa: E402

PASS, FAIL, NA, SKIP = "pass", "fail", "na", "skip"
STAMP_RE = re.compile(r"timestamp=(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
REASON_RE = re.compile(r"\breason=(\d+)")
REASONS = {"4": "crash", "5": "crash", "6": "anr"}
LINE_RE = re.compile(r"^\S+ (\d{2}:\d{2}:\d{2}\.\d+) [VDIWEF]/([^(]*?)\s*\(\s*(\d+)\)")  # logcat -v time: 날짜 시각 수준/태그( pid)
GRID = 32  # 화면 비교 칸 수(가로·세로). 작은 글자 차이는 무시하고 화면 단위 변화만 봄
CELL_DIFF = 24  # 칸 평균 밝기 차 상한(0~255)


def exit_events(text: str, since: str) -> list:
    """exit-info 의 '시각·사유' 중 since(YYYY-MM-DD HH:MM:SS) 이후 crash·anr. 여러 줄에 걸친 항목은 timestamp 다음 첫 reason 을 씀"""
    out = []
    for block in re.split(r"(?=ApplicationExitInfo #)", text or ""):
        at, why = STAMP_RE.search(block), REASON_RE.search(block)
        if at and why and at.group(1) >= since and why.group(1) in REASONS:
            out.append({"kind": REASONS[why.group(1)], "at": at.group(1)})
    return out


def log_errors(text: str, pol: core.Policy, app: str) -> tuple:
    """(오류 건, ANR 줄). 오류는 앱 pid(Unity 태그·패키지 이름이 찍힌 pid) 줄만 보고, 같은 시각·pid 줄(스택)은 1건으로 묶음.
    건 = [첫 줄, ...]. 다른 앱의 AndroidRuntime·FATAL 이 섞이지 않게 함"""
    bad = [re.compile(p) for p in pol.lists["log_error"]]
    ok = [re.compile(p) for p in pol.lists["log_ignore"]]
    anr = re.compile(rf"ANR in {re.escape(app)}|Input dispatching timed out.*{re.escape(app)}")
    lines = (text or "").splitlines()
    pids = {m.group(3) for ln in lines for m in [LINE_RE.match(ln)] if m and (m.group(2) == "Unity" or app in ln)}
    events, anrs, last = [], [], None
    for ln in lines:
        if anr.search(ln):
            anrs.append(ln)
            continue
        m = LINE_RE.match(ln)
        if pids and (not m or m.group(3) not in pids):
            continue
        if not any(b.search(ln) for b in bad) or any(o.search(ln) for o in ok):
            continue
        key = (m.group(1), m.group(3)) if m else None
        if key and key == last:
            events[-1].append(ln)
        else:
            events.append([ln])
        last = key
    return events, anrs


def signature(event: list) -> str:
    """오류 건의 비교용 지문: 시각·pid·숫자를 지운 메시지 줄들(정렬·중복 제거)"""
    msgs = {re.sub(r"0x[0-9a-fA-F]+|\d+", "#", ln.split("): ", 1)[-1]).strip() for ln in event}
    return " | ".join(sorted(msgs))[:200]


def common_errors(pol: core.Policy, day_path: str, scenarios: list) -> dict:
    """기기별 '빌드 공통 오류' 지문. 그 기기에서 돈 실행의 common_ratio 이상에 나온 오류(실행 common_min_runs 회 이상일 때만).
    PR 과 무관한 부팅 오류가 모든 PR 을 실패로 만들지 않게 PR 판정에서 빼고 보고에 따로 실음"""
    out = {}
    for d in pol.devices:
        seen, runs = {}, 0
        for s in scenarios:
            rd = core.run_dir(day_path, s["pr"], d.name)
            if (core.read_json(os.path.join(rd, "run.json")) or {}).get("status") != "ran":
                continue
            runs += 1
            errs, _ = log_errors(read(os.path.join(rd, "logcat.txt")), pol, pol.text("app"))
            for sig in {signature(ev) for ev in errs}:
                seen[sig] = seen.get(sig, 0) + 1
        need = max(pol.num("common_min_runs"), pol.real("common_ratio") * runs)
        out[d.name] = sorted(sig for sig, n in seen.items() if runs >= pol.num("common_min_runs") and n >= need)
    return out


def screen_diff(pol: core.Policy, shot: str, base: str, run=subprocess.run) -> float:
    """다른 칸 비율(0~1). 비교 못 하면 -1"""
    py = pol.path("image_python")
    if not (os.path.isfile(shot) and os.path.isfile(base) and os.path.isfile(py)):
        return -1
    try:
        out = run([py, "-I", os.path.realpath(__file__), "diff", shot, base], capture_output=True, text=True, timeout=60).stdout
        return float(out.strip() or -1)
    except (subprocess.SubprocessError, OSError, ValueError):
        return -1


def login_gate(pol: core.Policy, rd: str, device: str) -> str:
    """로그인 창에 멈춘 화면이면 그 기준 이름. 로그인 창은 logcat 에 표시가 없어 화면으로 봄"""
    for shot in ("boot.png", "screen.png"):
        for name in pol.lists["login_screen"]:
            ratio = screen_diff(pol, os.path.join(rd, shot), os.path.join(pol.path("baseline_dir"), f"{name}-{device}.png"))
            if 0 <= ratio <= pol.real("login_diff_max"):
                return name
    return ""


def read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def judge_device(pol: core.Policy, scen: dict, rd: str, device: str, common: set = frozenset()) -> dict:
    run = core.read_json(os.path.join(rd, "run.json"))
    if not run:
        return {"device": device, "verdict": NA, "why": ["기록 없음"]}
    if run["status"] != "ran":
        why = {"skip": "런타임 변경 없음", "not_in_build": "APK 에 미포함", "error": "실행 오류"}.get(run["status"], run["status"])
        errs = [f"{s['name']}: {s.get('error', '')}" for s in run.get("steps", []) if not s.get("ok")]
        return {"device": device, "verdict": SKIP if run["status"] == "skip" else NA, "why": [why] + errs[:3]}
    if not os.path.isfile(os.path.join(rd, "logcat.txt")):  # 로그 없이 통과로 적지 않음(중단·adb 끊김)
        bad = [f"{s['name']}: {s.get('error', '')}" for s in run.get("steps", []) if not s.get("ok")]
        return {"device": device, "verdict": NA, "why": ["로그 수집 실패"] + bad[:3]}
    out = {"device": device, "verdict": PASS, "why": [], "kinds": [], "excerpt": [], "files": run.get("files", {}),
           "seed": run.get("seed"), "route": run.get("route"), "started": run.get("started")}
    events = exit_events(read(os.path.join(rd, "exit-info.txt")), run.get("started", ""))
    errs, anrs = log_errors(read(os.path.join(rd, "logcat.txt")), pol, pol.text("app"))
    boot = [ln for ln in read(os.path.join(rd, "logcat.txt")).splitlines() if any(re.search(b, ln) for b in pol.lists["boot_fail"])]
    if boot and not events:  # 첫 화면 전에 멈추면 PR 화면을 못 봤으므로 통과·실패가 아니라 확인 불가
        return dict(out, verdict=NA, why=["부팅 실패(로딩에서 멈춤)"], excerpt=boot[:pol.num("excerpt_lines")])
    gate = login_gate(pol, rd, device)
    if gate and not events:  # 로그인 창을 넘지 못하면 무작위 조작 결과가 깨끗해도 PR 화면을 본 것이 아님
        return dict(out, verdict=NA, why=[f"{pol.text('login_why')}({gate})"])
    shared = [ev for ev in errs if signature(ev) in common]
    errs = [ev for ev in errs if signature(ev) not in common]
    out["common_errors"] = len(shared)
    for e in events:
        out["kinds"].append(e["kind"])
        out["why"].append(f"{'튕김' if e['kind'] == 'crash' else 'ANR'}({e['at']})")
    if anrs and "anr" not in out["kinds"]:
        out["kinds"].append("anr")
        out["why"].append("ANR(logcat)")
    if len(errs) > pol.num("log_error_max"):
        out["kinds"].append("log")
        out["why"].append(f"오류 로그 {len(errs)}건")
    out["excerpt"] = (anrs + [ln for ev in errs for ln in ev])[:pol.num("excerpt_lines")]
    base = os.path.join(pol.path("baseline_dir"), f"{scen.get('entry') or 'none'}-{device}.png")
    ratio = screen_diff(pol, os.path.join(rd, "screen.png"), base) if scen.get("entry") else -1
    out["screen_diff"] = ratio
    if ratio > pol.real("screen_diff_max"):
        out["kinds"].append("screen")
        out["why"].append(f"기대 화면과 {ratio:.0%} 다름")
    if out["kinds"]:
        out["verdict"] = FAIL
    return out


def lost_run(rd: str) -> bool:
    """폰에서 결과를 못 받은 실행(기록 없음·실행 오류·로그 없음). 빌드 미포함은 폰 탓이 아님"""
    run = core.read_json(os.path.join(rd, "run.json")) or {}
    if run.get("status") == "not_in_build":
        return False
    return run.get("status") != "ran" or not os.path.isfile(os.path.join(rd, "logcat.txt"))


def missing_devices(pol: core.Policy, day_path: str, scenarios: list) -> dict:
    """회차에서 빠진 폰 {이름: {why, lost, total}}. 잠금·설치 실패나 끝에 끊긴 폰(runs/device-<이름>.json 의 error).
    PR 은 폰끼리 나누지 않으므로 lost 는 그 폰에서만 못 본 수이고, 어느 폰에서도 못 본 PR 은 judge 가 확인 불가로 둠"""
    need = [s for s in scenarios if s["route"] != "skip"]
    out = {}
    for d in pol.devices:
        err = (core.read_json(os.path.join(day_path, "runs", f"device-{d.name}.json")) or {}).get("error")
        if err:
            lost = sum(lost_run(core.run_dir(day_path, s["pr"], d.name)) for s in need)
            out[d.name] = {"why": err, "lost": lost, "total": len(need)}
    return out


def judge(pol: core.Policy, scen: dict, day_path: str, common: dict = None) -> dict:
    common = common or {}
    devs = [judge_device(pol, scen, core.run_dir(day_path, scen["pr"], d.name), d.name, set(common.get(d.name, [])))
            for d in pol.devices]
    vs = {d["verdict"] for d in devs}
    if scen["route"] == "skip":
        verdict = SKIP
    elif FAIL in vs:
        verdict = FAIL
    elif PASS in vs:
        verdict = PASS
    else:
        verdict = NA
    items = [{"text": t, "state": "unverified"} for t in scen.get("items", [])]
    return {"pr": scen["pr"], "title": scen["title"], "url": scen.get("url", ""), "area": scen.get("area", ""),
            "entry": scen.get("entry", ""), "route": scen["route"], "verdict": verdict, "devices": devs, "items": items}


def run(root: str, day: str) -> dict:
    pol = core.Policy(core.policy_path(root))
    path = core.day_dir(root, day)
    data = core.read_json(os.path.join(path, "scenarios.json"))
    if not data:
        raise qa_policy.PolicyError(f"scenarios.json 없음 — pr_smoke_collect.py --day {day} 먼저")
    common = common_errors(pol, path, data["scenarios"])
    verdicts = [judge(pol, s, path, common) for s in data["scenarios"]]
    missing = missing_devices(pol, path, data["scenarios"])
    core.write_json(os.path.join(path, "verdicts.json"),
                    {"day": day, "at": int(core.now()), "verdicts": verdicts, "common": common, "missing": missing})
    count = {k: sum(v["verdict"] == k for v in verdicts) for k in (PASS, FAIL, NA, SKIP)}
    return {"day": day, "count": count, "fail": [v["pr"] for v in verdicts if v["verdict"] == FAIL], "missing": list(missing)}


def diff(a: str, b: str) -> float:
    """Pillow 필요. 두 화면을 GRID×GRID 흑백으로 줄여 평균 밝기 차가 CELL_DIFF 넘는 칸 비율"""
    from PIL import Image
    x = Image.open(a).convert("L").resize((GRID, GRID))
    y = Image.open(b).convert("L").resize((GRID, GRID))
    px, py = x.tobytes(), y.tobytes()
    return sum(abs(p - q) > CELL_DIFF for p, q in zip(px, py)) / len(px)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["diff"] and len(argv) == 3:
        print(f"{diff(argv[1], argv[2]):.4f}")
        return 0
    ap = argparse.ArgumentParser(description="PR 스모크 판정: 실행 기록 → verdicts.json(파일 머리말 참고)")
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘)")
    a = ap.parse_args(argv)
    try:
        res = run(core.hub_dir(), a.day or core.today())
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except (qa_policy.PolicyError, OSError) as err:
        print(f"판정 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
