#!/usr/bin/env python3
"""PR 스모크 3단계(판정): runs/<pr>-<기기>/ 의 기록으로 PR별 통과·실패·확인 불가를 verdicts.json 에 씀.

기기 1대 판정(먼저 걸린 것이 사유, 모두 모음):
  crash  exit-info 에 실행 시작 뒤 reason 4(CRASH)·5(CRASH_NATIVE)
  anr    exit-info 에 실행 시작 뒤 reason 6(ANR), 또는 logcat 'ANR in <앱>'
  log    logcat 오류 줄(log_error 정규식, log_ignore 제외)이 log_error_max 초과
  screen 기준 화면(baseline_dir/<입구>-<기기>.png)과 다른 칸 비율이 screen_diff_max 초과. 기준이 없으면 비교 안 함
  item   점검 항목은 조작하지 않아 '확인 불가'로 남김(사람·입구 시나리오가 볼 것). 판정을 실패로 만들지 않음
PR 판정: 한 기기라도 실패면 fail. 모든 기기가 돌지 못했으면(오류·빌드 미포함·잠금 실패) na. route skip 이면 skip. 그 밖 pass.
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
    """(오류 줄, ANR 줄)"""
    bad = [re.compile(p) for p in pol.lists["log_error"]]
    ok = [re.compile(p) for p in pol.lists["log_ignore"]]
    anr = re.compile(rf"ANR in {re.escape(app)}|Input dispatching timed out.*{re.escape(app)}")
    errs, anrs = [], []
    for ln in (text or "").splitlines():
        if anr.search(ln):
            anrs.append(ln)
        elif any(b.search(ln) for b in bad) and not any(o.search(ln) for o in ok):
            errs.append(ln)
    return errs, anrs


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


def read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def judge_device(pol: core.Policy, scen: dict, rd: str, device: str) -> dict:
    run = core.read_json(os.path.join(rd, "run.json"))
    if not run:
        return {"device": device, "verdict": NA, "why": ["기록 없음"]}
    if run["status"] != "ran":
        why = {"skip": "런타임 변경 없음", "not_in_build": "APK 에 미포함", "error": "실행 오류"}.get(run["status"], run["status"])
        errs = [f"{s['name']}: {s.get('error', '')}" for s in run.get("steps", []) if not s.get("ok")]
        return {"device": device, "verdict": SKIP if run["status"] == "skip" else NA, "why": [why] + errs[:3]}
    out = {"device": device, "verdict": PASS, "why": [], "kinds": [], "excerpt": [], "files": run.get("files", {}),
           "seed": run.get("seed"), "route": run.get("route"), "started": run.get("started")}
    events = exit_events(read(os.path.join(rd, "exit-info.txt")), run.get("started", ""))
    errs, anrs = log_errors(read(os.path.join(rd, "logcat.txt")), pol, pol.text("app"))
    for e in events:
        out["kinds"].append(e["kind"])
        out["why"].append(f"{'튕김' if e['kind'] == 'crash' else 'ANR'}({e['at']})")
    if anrs and "anr" not in out["kinds"]:
        out["kinds"].append("anr")
        out["why"].append("ANR(logcat)")
    if len(errs) > pol.num("log_error_max"):
        out["kinds"].append("log")
        out["why"].append(f"오류 로그 {len(errs)}줄")
    out["excerpt"] = (anrs + errs)[:pol.num("excerpt_lines")]
    base = os.path.join(pol.path("baseline_dir"), f"{scen.get('entry') or 'none'}-{device}.png")
    ratio = screen_diff(pol, os.path.join(rd, "screen.png"), base) if scen.get("entry") else -1
    out["screen_diff"] = ratio
    if ratio > pol.real("screen_diff_max"):
        out["kinds"].append("screen")
        out["why"].append(f"기대 화면과 {ratio:.0%} 다름")
    if out["kinds"]:
        out["verdict"] = FAIL
    return out


def judge(pol: core.Policy, scen: dict, day_path: str) -> dict:
    devs = [judge_device(pol, scen, core.run_dir(day_path, scen["pr"], d.name), d.name) for d in pol.devices]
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
    verdicts = [judge(pol, s, path) for s in data["scenarios"]]
    core.write_json(os.path.join(path, "verdicts.json"), {"day": day, "at": int(core.now()), "verdicts": verdicts})
    count = {k: sum(v["verdict"] == k for v in verdicts) for k in (PASS, FAIL, NA, SKIP)}
    return {"day": day, "count": count, "fail": [v["pr"] for v in verdicts if v["verdict"] == FAIL]}


def diff(a: str, b: str) -> float:
    """Pillow 필요. 두 화면을 GRID×GRID 흑백으로 줄여 평균 밝기 차가 CELL_DIFF 넘는 칸 비율"""
    from PIL import Image
    x = Image.open(a).convert("L").resize((GRID, GRID))
    y = Image.open(b).convert("L").resize((GRID, GRID))
    px, py = list(x.getdata()), list(y.getdata())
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
