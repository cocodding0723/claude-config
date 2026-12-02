#!/usr/bin/env python3
"""관측 지표 5개: 이벤트 원장(event_collect.py)에서 기간 지정으로 계산. 읽기 전용.

① first_pass  첫 리뷰 통과율 = 기간 안에 PR 이 병합된 AI 작업 중, 병합 전까지 재작업 신호가 0건인 작업 비율.
              AI 작업 = 작업 키에 AI 이벤트(허브 보고·작업 장부·토큰·내 PR)가 하나라도 있는 작업.
              재작업 신호(병합 전 14일 또는 같은 작업의 이전 병합 뒤) = 병합 거부(incident.merge_reject) · 되돌림(incident.revert) · CI 실패(gh.ci_done 결과 failure).
              PR 리뷰의 '변경 요청'은 기록에 없어 세지 않음(그만큼 통과율이 높게 나올 수 있음).
② human       사람 개입 수·대기 시간. 결정 카드: 처음 보낸 시각(report.decide·slack.sent) → 첫 버튼 답(decision.answer).
              종류는 결정 id 머리(D-RDY·D-MRG 처럼 숫자·티켓 앞 대문자). 승인(user.approval)·확인(user.confirm)은 요청 시각이 없어 수만 셈.
③ rework      작업당 재작업 횟수 = ①과 같은 작업의 재작업 신호 수(평균·최대·상위 작업).
④ tokens      작업당 토큰 = tokens 이벤트를 작업 키로 합산(입력+출력+캐시 읽기+캐시 쓰기). 작업 키 없는 토큰 비율도 냄.
⑤ failures    실패 원인 분류 = 작업판 사고 종류(incident.*) · 훅 거부 사유(hook.deny, hook_stats 와 같은 묶음) · CI 실패 워크플로.
값을 못 구하면 {status: "unmeasurable", reason} 로 냄(지어내지 않음).

사용: metrics.py [--days 7] [--until 시각] [--json] [--collect]
예:   metrics.py --days 7
      metrics.py --days 7 --until 2026-11-24 --json | jq .human
      metrics.py --collect          # 원장을 먼저 증분 수집한 뒤 계산
환경: LRM_EVENTS 원장 경로(event_collect 와 같음) · LRM_METRICS_NOW 현재 시각 epoch(시험용)
종료 코드: 0 성공(측정 불가 지표 포함), 1 원장 없음·수집 실패, 2 인자 오류
"""
import argparse
import collections
import json
import math
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import event_collect as ec  # noqa: E402
from hook_stats import reason_key  # noqa: E402

DAY = 86400
REWORK_KINDS = ("incident.merge_reject", "incident.revert")
CI_FAIL = ("failure", "failed", "timed_out", "cancelled")
AI_KINDS_PREFIX = ("report.", "task.state", "tokens")
TOKEN_COLS = ("input", "output", "cache_read", "cache_write")
DECISION_TYPE = re.compile(r"^(D-[A-Z]+?)(?=LRM|\d|$)")
TOP_N = 5
REWORK_WINDOW_DAYS = 14  # 이전 PR 이 기록에 없을 때 재작업으로 볼 병합 전 기간. 스프린트(2주) 길이


def now_ts() -> int:
    return int(os.environ.get("LRM_METRICS_NOW") or time.time())


def pct(values, p):
    """최근접 순위 백분위. 빈 목록은 None"""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def unmeasurable(reason):
    return {"status": "unmeasurable", "reason": reason}


def by_task(events):
    out = collections.defaultdict(list)
    for e in events:
        if e.get("task"):
            out[e["task"]].append(e)
    return out


def is_rework(e) -> bool:
    if e["kind"] in REWORK_KINDS:
        return True
    return e["kind"] == "gh.ci_done" and str(e["data"].get("result") or "").lower() in CI_FAIL


def is_ai(e) -> bool:
    return e["kind"].startswith(AI_KINDS_PREFIX) or (e["kind"].startswith("gh.") and e["data"].get("mine"))


def merged_tasks(all_events, since, until):
    """{작업 키: 첫 병합 시각} — 기간 안에 병합되고 AI 이벤트가 있는 작업"""
    tasks = by_task(all_events)
    out = {}
    for t, evs in tasks.items():
        merges = [e["at"] for e in evs if e["kind"] == "gh.pr_merged" and since <= e["at"] < until]
        if merges and any(is_ai(e) for e in evs):
            out[t] = min(merges)
    return out, tasks


def rework_counts(all_events, since, until):
    """작업 → 병합 전 재작업 신호 수. 앞선 병합(같은 티켓의 이전 PR) 뒤 또는 병합 REWORK_WINDOW_DAYS 일 전부터만 셈"""
    merged, tasks = merged_tasks(all_events, since, until)
    out = {}
    for t, at in merged.items():
        prev = [e["at"] for e in tasks[t] if e["kind"] == "gh.pr_merged" and e["at"] < at]
        start = max(prev + [at - REWORK_WINDOW_DAYS * DAY])
        out[t] = sum(1 for e in tasks[t] if is_rework(e) and start < e["at"] <= at)
    return out


def first_pass(counts):
    if not counts:
        return unmeasurable("기간 안에 병합된 PR 중 작업 키(티켓·카드·브랜치)로 AI 작업과 묶인 것이 없음")
    ok = sum(1 for c in counts.values() if c == 0)
    return {"status": "ok", "value": round(100 * ok / len(counts), 1), "unit": "%", "passed": ok, "merged": len(counts),
            "note": "PR 리뷰 변경 요청은 기록에 없어 재작업으로 세지 않음"}


def rework(counts):
    if not counts:
        return unmeasurable("①과 같은 작업 묶음이 비어 있음")
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_N]
    return {"status": "ok", "value": round(sum(counts.values()) / len(counts), 2), "unit": "회/작업", "tasks": len(counts),
            "max": max(counts.values()), "top": [{"task": t, "count": c} for t, c in top if c]}


def decision_type(did: str) -> str:
    m = DECISION_TYPE.match(did or "")
    return m.group(1) if m else "기타"


def human(events, since, until):
    issued, answers = {}, collections.defaultdict(list)
    for e in events:
        did = e["data"].get("decision_id")
        if not did:
            continue
        if e["kind"] in ("report.decide", "slack.sent"):
            issued[did] = min(issued.get(did, e["at"]), e["at"])
        elif e["kind"] == "decision.answer":
            answers[did].append(e)
    waits, picks, open_n = collections.defaultdict(list), collections.Counter(), 0
    cards = [d for d, at in issued.items() if since <= at < until]
    for did in cards:
        later = sorted((a for a in answers.get(did, []) if a["at"] >= issued[did]), key=lambda a: a["at"])
        if not later:
            open_n += 1
            continue
        waits[decision_type(did)].append(later[0]["at"] - issued[did])
        picks[later[0]["data"].get("pick")] += 1
    in_range = [e for e in events if since <= e["at"] < until]
    approvals = sum(1 for e in in_range if e["kind"] == "user.approval")
    confirms = sum(1 for e in in_range if e["kind"] == "user.confirm")
    if not cards and not approvals and not confirms:
        return unmeasurable("기간 안에 결정 카드·승인·확인 기록이 없음")
    answered = sum(picks.values())
    types = [{"type": t, "answered": len(w), "p50_min": round(pct(w, 50) / 60, 1), "p90_min": round(pct(w, 90) / 60, 1),
              "total_h": round(sum(w) / 3600, 1)} for t, w in waits.items()]
    types.sort(key=lambda r: (-r["total_h"], r["type"]))  # 사람 시간이 많이 묶인 종류 먼저(한 건짜리 긴 대기가 앞서지 않게)
    all_w = [x for w in waits.values() for x in w]
    return {"status": "ok", "value": len(cards) + approvals + confirms, "unit": "건", "cards": len(cards), "answered": answered,
            "unanswered": open_n, "approvals": approvals, "confirms": confirms,
            "wait_p50_min": round(pct(all_w, 50) / 60, 1) if all_w else None,
            "wait_p90_min": round(pct(all_w, 90) / 60, 1) if all_w else None,
            "pick1_pct": round(100 * picks.get(1, 0) / answered, 1) if answered else None,
            "by_type": types, "note": "승인·확인은 요청 시각 기록이 없어 대기 시간 측정 불가, 수만 셈"}


def tokens(events, since, until):
    rows = [e for e in events if e["kind"] == "tokens" and since <= e["at"] < until]
    if not rows:
        return unmeasurable("기간 안에 토큰 이벤트가 없음(세션 기록 수집 전이거나 기록 폴더 없음)")
    per, none, total, fresh, cost, cost_known = collections.Counter(), 0, 0, 0, 0.0, True
    for e in rows:
        n = sum(int(e["data"].get(k) or 0) for k in TOKEN_COLS)
        total += n
        fresh += n - int(e["data"].get("cache_read") or 0)
        if e["task"]:
            per[e["task"]] += n
        else:
            none += n
        c = e["data"].get("cost_usd")
        if c is None:
            cost_known = False
        else:
            cost += c
    vals = list(per.values())
    return {"status": "ok", "value": round(sum(vals) / len(vals)) if vals else 0, "unit": "토큰/작업", "tasks": len(vals),
            "p50": pct(vals, 50), "p90": pct(vals, 90), "total": total, "total_without_cache_read": fresh,
            "unassigned_pct": round(100 * none / total, 1) if total else 0.0,
            "cost_usd": round(cost, 2) if cost_known else None,
            "top": [{"task": t, "tokens": n} for t, n in per.most_common(TOP_N)],
            "note": "비용은 단가 표(token_prices.tsv)에 모든 모델 값이 있을 때만"}


def failures(events, since, until):
    rows = [e for e in events if since <= e["at"] < until]
    inc = collections.Counter(e["kind"].split(".", 1)[1] for e in rows if e["kind"].startswith("incident."))
    causes = collections.Counter(reason_key(str(e["data"].get("cause") or "")) for e in rows if e["kind"] == "incident.merge_reject")
    hooks = collections.Counter(e["data"].get("reason") or "(사유 없음)" for e in rows if e["kind"] == "hook.deny")
    ci = collections.Counter(e["data"].get("workflow") or "(워크플로 없음)" for e in rows if is_rework(e) and e["kind"] == "gh.ci_done")
    total = sum(inc.values()) + sum(hooks.values()) + sum(ci.values())
    if not total:
        return unmeasurable("기간 안에 사고·훅 거부·CI 실패 기록이 없음")
    top = lambda c: [{"key": k, "count": n} for k, n in c.most_common(TOP_N)]  # noqa: E731
    return {"status": "ok", "value": total, "unit": "건", "incidents": top(inc), "merge_reject_causes": top(causes),
            "hook_denies": top(hooks), "ci_failures": top(ci),
            "groups": {"incident": sum(inc.values()), "hook_deny": sum(hooks.values()), "ci_failure": sum(ci.values())}}


def compute(events, since, until) -> dict:
    counts = rework_counts(events, since, until)
    return {"since": since, "until": until, "events": sum(1 for e in events if since <= e["at"] < until),
            "first_pass": first_pass(counts), "human": human(events, since, until), "rework": rework(counts),
            "tokens": tokens(events, since, until), "failures": failures(events, since, until)}


NAMES = {"first_pass": "① 첫 리뷰 통과율", "human": "② 사람 개입", "rework": "③ 작업당 재작업",
         "tokens": "④ 작업당 토큰", "failures": "⑤ 실패 원인"}


def text_report(m: dict) -> str:
    day = lambda t: time.strftime("%m-%d", time.localtime(t))  # noqa: E731
    lines = [f"지표({day(m['since'])}~{day(m['until'] - 1)}, 이벤트 {m['events']}건)"]
    for key, name in NAMES.items():
        r = m[key]
        if r["status"] != "ok":
            lines.append(f"{name}: 측정 불가 — {r['reason']}")
            continue
        lines.append(f"{name}: {r['value']}{r['unit']}")
        if key == "first_pass":
            lines.append(f"    병합 {r['merged']}건 중 재작업 없음 {r['passed']}건")
        elif key == "human":
            lines.append(f"    결정 카드 {r['cards']}장(답 {r['answered']} 미답 {r['unanswered']}) 승인 {r['approvals']} 확인 {r['confirms']}")
            lines.append(f"    대기 p50 {r['wait_p50_min']}분 p90 {r['wait_p90_min']}분, 1번 선택 {r['pick1_pct']}%")
            for t in r["by_type"][:TOP_N]:
                lines.append(f"    {t['type']:<8} 답 {t['answered']:>4}  p50 {t['p50_min']}분  p90 {t['p90_min']}분  합 {t['total_h']}시간")
        elif key == "rework":
            lines.append("    상위: " + ", ".join(f"{x['task']} {x['count']}회" for x in r["top"]) if r["top"] else "    재작업 없음")
        elif key == "tokens":
            lines.append(f"    작업 {r['tasks']}개 p50 {r['p50']} p90 {r['p90']}, 총 {r['total']}(캐시 읽기 빼면 {r['total_without_cache_read']}), 작업 키 없음 {r['unassigned_pct']}%"
                         + (f", 비용 ${r['cost_usd']}" if r["cost_usd"] is not None else ", 비용 미계산(단가 없음)"))
        elif key == "failures":
            for label, k in (("사고", "incidents"), ("병합 거부 사유", "merge_reject_causes"), ("훅 거부", "hook_denies"), ("CI 실패", "ci_failures")):
                if r[k]:
                    lines.append(f"    {label}: " + ", ".join(f"{x['key']} {x['count']}" for x in r[k][:3]))
        if r.get("note"):
            lines.append(f"    정의: {r['note']}")
    return "\n".join(lines)


def parse_until(s):
    if not s:
        return now_ts()
    t = ec.to_epoch(s)
    if not t:
        raise ValueError(f"--until '{s}' 를 시각으로 못 읽음 — 예 2026-11-24 또는 epoch 초")
    return t


def build_parser():
    p = argparse.ArgumentParser(prog="metrics.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="관측 지표 5개(읽기 전용)", epilog=__doc__)
    p.add_argument("--days", type=int, default=7, help="기간(일, 기본 7)")
    p.add_argument("--until", default="", help="기간 끝(기본 지금). ISO 날짜·시각 또는 epoch 초")
    p.add_argument("--json", action="store_true", help="JSON 출력")
    p.add_argument("--collect", action="store_true", help="계산 전에 event_collect 로 원장 증분 수집")
    return p


def run(args) -> tuple:
    """(종료 코드, 지표 dict|None)"""
    if args.days < 1:
        print("오류: --days 는 1 이상", file=sys.stderr)
        return 2, None
    try:
        until = parse_until(args.until)
    except ValueError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2, None
    if args.collect:
        try:
            ec.collect()
        except OSError as err:
            print(f"오류: 원장 수집 실패({err}) — event_collect.py 로 원인 확인", file=sys.stderr)
            return 1, None
    if not os.path.exists(ec.ledger_path()):
        print(f"오류: 원장 없음({ec.ledger_path()}) — event_collect.py 를 먼저 실행하거나 --collect", file=sys.stderr)
        return 1, None
    return 0, compute(ec.read_events(until=until), until - args.days * DAY, until)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    rc, m = run(args)
    if m is not None:
        print(json.dumps(m, ensure_ascii=False) if args.json else text_report(m))
    return rc


if __name__ == "__main__":
    sys.exit(main())
