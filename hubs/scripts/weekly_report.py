#!/usr/bin/env python3
"""주간 병목 보고: 원장을 증분 수집하고 metrics 지표를 지난주와 견줘 상위 병목 3개를 Slack 보고 1건으로 올림.

왜: 결정 대기·재작업·실패 원인을 사람이 손으로 뽑던 분석(사용자 12-01)을 매주 같은 기준으로 자동으로 냄.
병목 3개 고르는 법(카테고리마다 가장 큰 것 하나, 없으면 다음 후보로 채움):
  결정 대기 = 답 BOTTLENECK_MIN_N 건 이상인 결정 종류 중 대기 합이 가장 큰 것 · 실패 원인 = 병합 거부 사유·훅 거부·CI 실패 중 가장 많은 것
  · 재작업 = 재작업이 가장 많은 작업 · 채움 후보 = 1번 선택 비율(PICK1_HINT_PCT% 이상이면 자동 진행 후보)
본문은 hub_report 양식(3줄)에 병목만 싣고, 지표 5개 전체·지난주 대비는 글 파일로 첨부.
주기: slack_poll 폴러가 회차마다 --if-due 로 부름. 정한 요일·시각(기본 월요일 9시) 이후 그 주에 한 번만(merge_batch 와 같은 방식).

사용: weekly_report.py [--if-due] [--dry-run] [--print]
예:   weekly_report.py --print            # 보고 본문·첨부 글만 출력(보고 안 함)
      weekly_report.py --if-due           # 폴러용
환경: LRM_HUB_DIR · LRM_WEEKLY_DIR 기록 폴더(기본 <허브 폴더>/metrics-weekly) · LRM_WEEKLY_AT 요일,시(기본 0,9 — 0=월요일)
      LRM_METRICS_NOW 현재 시각(시험용) · LRM_HUB_REPORT hub_report.py 경로(시험용)
종료 코드: 0 성공·아직 때 아님, 1 수집·보고 실패, 2 인자 오류
"""
import argparse
import datetime
import fcntl
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import event_collect as ec  # noqa: E402
import metrics  # noqa: E402

REPORT_HUB, REPORT_TASK, REPORT_KIND = "main", "없음", "info"
HUB_REPORT = os.path.join(HERE, "hub_report.py")
BOTTLENECK_MIN_N = 3  # 한두 건짜리 긴 대기가 병목으로 뽑히지 않게
PICK1_HINT_PCT = 80
WEEK = 7


def store() -> str:
    return os.environ.get("LRM_WEEKLY_DIR") or os.path.join(ec.hub_dir(), "metrics-weekly")


def now_dt() -> datetime.datetime:
    return datetime.datetime.fromtimestamp(metrics.now_ts())


def due_slot(now=None) -> str:
    """보고할 주 이름(예 2026-W49). 정한 요일·시각 전이거나 이미 보고한 주면 ''"""
    now = now or now_dt()
    try:
        wday, hour = (int(x) for x in (os.environ.get("LRM_WEEKLY_AT") or "0,9").split(","))
    except ValueError:
        wday, hour = 0, 9
    if (now.weekday(), now.hour) < (wday, hour):
        return ""
    y, w, _ = now.isocalendar()
    slot = f"{y}-W{w:02d}"
    try:
        with open(os.path.join(store(), "last-week"), encoding="utf-8") as f:
            if f.read().strip() == slot:
                return ""
    except OSError:
        pass
    return slot


def mark_slot(slot: str) -> None:
    os.makedirs(store(), exist_ok=True)
    with open(os.path.join(store(), "last-week"), "w", encoding="utf-8") as f:
        f.write(slot)


def arrow(cur, prev, unit="") -> str:
    if prev is None:
        return f"{cur}{unit}"
    return f"{cur}{unit}(지난주 {prev}{unit})"


def val(m, key, field="value"):
    r = m[key]
    return r.get(field) if r["status"] == "ok" else None


def bottlenecks(cur: dict, prev: dict) -> list:
    out = []
    h, ph = cur["human"], prev["human"]
    if h["status"] == "ok":
        big = [t for t in h["by_type"] if t["answered"] >= BOTTLENECK_MIN_N]
        if big:
            t = big[0]
            before = next((x["total_h"] for x in ph.get("by_type") or [] if x["type"] == t["type"]), None)
            out.append(f"결정 대기 {t['type']} {t['answered']}건, 대기 합 {arrow(t['total_h'], before, '시간')}, p90 {t['p90_min']}분")
    f = cur["failures"]
    if f["status"] == "ok":
        cands = [(x["count"], "병합 거부", x["key"]) for x in f["merge_reject_causes"][:1]]
        cands += [(x["count"], "훅 거부", x["key"]) for x in f["hook_denies"][:1]]
        cands += [(x["count"], "CI 실패", x["key"]) for x in f["ci_failures"][:1]]
        if cands:
            n, label, key = max(cands)
            out.append(f"{label} '{key[:30]}' {n}건")
    r = cur["rework"]
    if r["status"] == "ok" and r["top"]:
        x = r["top"][0]
        out.append(f"재작업 최다 {x['task']} {x['count']}회, 작업당 평균 {arrow(r['value'], val(prev, 'rework'), '회')}")
    if len(out) < 3 and h["status"] == "ok" and (h["pick1_pct"] or 0) >= PICK1_HINT_PCT:
        out.append(f"결정 카드 {h['pick1_pct']}%가 1번 선택, 결정 등급 auto 자동 진행 후보")
    return out[:3]


def slack_text(cur, prev) -> str:
    items = bottlenecks(cur, prev) or ["병목 후보 없음(측정 가능한 지표 부족, 첨부 글 참고)"]
    lines = [f"주간 병목 1) {items[0]}"] + [f"- {i + 2}) {x}" for i, x in enumerate(items[1:])]
    return "\n".join(lines)


def detail_text(cur, prev) -> str:
    rows = ["지난주 대비"]
    for key, name in metrics.NAMES.items():
        c, p = val(cur, key), val(prev, key)
        rows.append(f"  {name}: " + ("측정 불가" if c is None else arrow(c, p, cur[key]["unit"])))
    for field, name, unit in (("wait_p50_min", "결정 대기 p50", "분"), ("wait_p90_min", "결정 대기 p90", "분"), ("pick1_pct", "1번 선택", "%")):
        c, p = val(cur, "human", field), val(prev, "human", field)
        if c is not None:
            rows.append(f"  {name}: {arrow(c, p, unit)}")
    return "\n".join(rows) + "\n\n이번 주\n" + metrics.text_report(cur) + "\n\n지난주\n" + metrics.text_report(prev) + "\n"


def report(text, detail_path, dry) -> int:
    cmd = [sys.executable, os.environ.get("LRM_HUB_REPORT") or HUB_REPORT, "add", "--hub", REPORT_HUB, "--task", REPORT_TASK,
           "--kind", REPORT_KIND, "--auto", "--text", text, "--file", detail_path] + (["--dry-run"] if dry else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        print(f"오류: 보고 기록 실패({err}) — hub_report.py 위치·LRM_HUB_REPORT 확인", file=sys.stderr)
        return 1
    if r.returncode != 0:
        print(f"오류: 보고 기록 실패 — {(r.stderr or r.stdout).strip()[:300]}", file=sys.stderr)
        return 1
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="weekly_report.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="주간 병목 보고", epilog=__doc__)
    p.add_argument("--if-due", action="store_true", help="정한 요일·시각 이후 그 주에 한 번만(폴러용)")
    p.add_argument("--dry-run", action="store_true", help="hub_report 양식 검사까지만, 주 기록 안 남김")
    p.add_argument("--print", action="store_true", help="본문·첨부 글만 출력, 보고 안 함")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.if_due and not due_slot():
        return 0
    os.makedirs(store(), exist_ok=True)
    with open(os.path.join(store(), "run.lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0  # 앞 회차가 아직 도는 중(폴러가 뒤에서 띄움). 그 회차가 보고함
        return run(args)


def run(args) -> int:
    slot = due_slot()
    if args.if_due and not slot:
        return 0
    slot = slot or "{}-W{:02d}".format(*now_dt().isocalendar()[:2])
    try:
        ec.collect()
    except OSError as err:
        print(f"오류: 원장 수집 실패({err}) — event_collect.py 로 원인 확인", file=sys.stderr)
        return 1
    until = metrics.now_ts()
    events = ec.read_events(until=until)
    cur = metrics.compute(events, until - WEEK * metrics.DAY, until)
    prev = metrics.compute(events, until - 2 * WEEK * metrics.DAY, until - WEEK * metrics.DAY)
    text, detail = slack_text(cur, prev), detail_text(cur, prev)
    if args.print:
        print(text + "\n---\n" + detail)
        return 0
    path = os.path.join(store(), f"weekly-{slot}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(detail)
    rc = report(text, path, args.dry_run)
    if rc == 0 and not args.dry_run:
        mark_slot(slot)
    return rc


if __name__ == "__main__":
    sys.exit(main())
