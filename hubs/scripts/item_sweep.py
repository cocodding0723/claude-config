#!/usr/bin/env python3
"""대기 항목 재점검(12-07). 모든 봇의 Waiting·Planned·In progress 항목을 훑어 세 가지를 찾음:
  0 PR 승인·ready 승인 항목의 PR 이 병합·닫힘 → --apply 면 항목 완료(링크 없으면 제목 PR 번호로 gh 조회)
  1 연결 PR 이 모두 병합·닫힘 → 후속 실행 또는 닫기 대상(--apply 면 Waiting 항목을 In progress 로 깨우고 댓글)
  2 깨울 대상(대기 사유·링크의 작업자 ctx_·자동화 id·터미널 term_)이 하나도 살아 있지 않음 → 다시 띄우거나 오너에게 한 줄
  3 24시간 넘게 변화 없음 → 이유(대기 사유)와 묶어 보고
자동화(1~2시간마다)가 부름. 항목 쓰기는 봇 채팅 실행 안에서만 되므로 --apply 의 쓰기 실패는 목록에 남기고 계속함.
사용: item_sweep.py [--apply] [--json] [--stale-hours 24]
환경: ORCA_BIN orca 실행 파일(시험은 가짜) · ITEM_SWEEP_NOW 현재 시각(초, 시험용)
종료 코드: 0 점검 끝(찾은 것 없음), 3 찾은 것 있음(자동화가 보고), 1 orca 호출 실패"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

OPEN = "waiting,planned,in-progress"
IDS = re.compile(r"\b(ctx_[0-9a-f]{6,}|term_[0-9a-f-]{8,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b")
PR_DONE = ("merged", "closed")
APPROVAL = re.compile(r"주제: approval:|병합 승인|검토 시작\(ready\) 승인")
PR_REF = re.compile(r"(?:([\w.\-]+/[\w.\-]+))?#(\d+)")


class SweepError(Exception):
    pass


def orca(*args):
    try:
        out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), *args, "--json"], capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise SweepError(f"orca {' '.join(args[:3])} 실패({type(err).__name__}) — Orca 실행 확인")
    if not data.get("ok"):
        raise SweepError(f"orca {' '.join(args[:3])} 오류 — {(data.get('error') or {}).get('message', '')[:120]}")
    return data["result"]


def alive_ids():
    """살아 있는 작업자 dispatch·터미널·자동화 id 집합"""
    ids = set()
    for w in orca("orchestration", "worker-list", "--full", "--limit", "100").get("workers", []):
        if w.get("terminalState") == "active":
            ids.update(x for x in (w.get("dispatchId"), w.get("agentTerminalHandle")) if x)
    for t in orca("terminal", "list").get("terminals", []):
        if not t.get("orphaned"):
            ids.add(t.get("handle"))
    res = orca("automations", "list")
    for a in res.get("automations", res if isinstance(res, list) else []):
        ids.add(a.get("id"))
    return ids


def items():
    rows = []
    for bot in orca("bot", "list").get("bots", []):
        for it in orca("bot", "item", "list", "--bot", bot["name"], "--status", OPEN, "--limit", "100").get("items", []):
            rows.append({**it, "_bot": bot["name"]})
    return rows


def wakers(it):
    """항목이 기대는 깨울 대상 id. 대기 사유 글과 작업자·자동화 링크에서 모음"""
    text = (it.get("wait") or {}).get("text", "")
    found = set(IDS.findall(text))
    for l in it.get("links", []):
        if l.get("kind") in ("dispatch", "automation"):
            found.add(str(l.get("ref", "")).split(":", 1)[-1])
    return found


def prs(it):
    return [l.get("pr") or {} for l in it.get("links", []) if l.get("kind") == "pr"]


def is_approval(it):
    return bool(APPROVAL.search(f"{it.get('title') or ''}\n{it.get('description') or ''}"))


def gh_state(repo, num):
    """PR 상태(merged·closed·open), 조회 실패 ""."""
    cmd = ["gh", "pr", "view", num, "--json", "state", "-q", ".state"] + (["-R", repo] if repo else [])
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip().lower() if out.returncode == 0 else ""


def title_prs(it, state=gh_state):
    """PR 링크 없는 승인 항목: 제목·설명의 PR 번호로 상태 조회"""
    m = PR_REF.search(f"{it.get('title') or ''}\n{it.get('description') or ''}")
    return [{"number": int(m.group(2)), "state": state(m.group(1), m.group(2))}] if m else []


def check(rows, alive, now, stale_h=24, state=gh_state):
    """찾은 것 {approval_done, pr_done, no_waker, stale}. 각 원소 dict(bot, number, title, why)"""
    out = {"approval_done": [], "pr_done": [], "no_waker": [], "stale": []}
    for it in rows:
        base = {"bot": it["_bot"], "number": it["number"], "status": it["status"], "title": (it.get("title") or "")[:70]}
        reason = (it.get("wait") or {}).get("text", "")
        approval = is_approval(it)
        p = prs(it) or (title_prs(it, state) if approval else [])
        if p and all(x.get("state") in PR_DONE for x in p):
            key = "approval_done" if approval else "pr_done"
            out[key].append({**base, "why": ", ".join(f"#{x.get('number')} {x.get('state')}" for x in p), "pr": p[0].get("number")})
            if approval:
                continue  # 자동 완료 대상. 다른 보고에 섞지 않음
        w = wakers(it)
        if it["status"] == "waiting" and not (w & alive):
            out["no_waker"].append({**base, "why": f"깨울 대상 {', '.join(sorted(w)) or '없음'} 이 살아 있지 않음"})
        last = (it.get("lastActivityAt") or it.get("updatedAt") or 0) / 1000
        if last and now - last > stale_h * 3600:
            out["stale"].append({**base, "why": reason or "대기 사유 없음", "hours": int((now - last) / 3600)})
    return out


def apply(found):
    """승인 항목은 완료, 연결 PR 이 끝난 Waiting 항목은 깨움. 반환 실패 목록"""
    fails = []
    for r in found["approval_done"]:
        try:
            orca("bot", "item", "done", str(r["number"]), "--note", f"PR #{r['pr']} 병합 확인")
        except SweepError as err:
            fails.append(f"{r['bot']} #{r['number']}: {err}")
    for r in found["pr_done"]:
        if r["status"] != "waiting":
            continue
        try:
            orca("bot", "item", "set", str(r["number"]), "--status", "in-progress",
                 "--comment", f"[재점검] 연결 PR 이 끝남({r['why']}) — 후속을 진행하거나 항목을 닫음")
        except SweepError as err:
            fails.append(f"{r['bot']} #{r['number']}: {err}")
    return fails


def render(found, fails):
    lines = []
    names = {"approval_done": "승인 항목 PR 끝남(자동 완료)", "pr_done": "연결 PR 끝남(후속·닫기)", "no_waker": "깨울 대상 없음(다시 띄우거나 오너 확인)", "stale": "24시간 변화 없음"}
    for k, title in names.items():
        if not found[k]:
            continue
        lines.append(f"{title} {len(found[k])}건")
        if k == "stale":  # 같은 이유끼리 묶음
            groups = {}
            for r in found[k]:
                groups.setdefault(r["why"][:80], []).append(f"{r['bot']} #{r['number']}({r['hours']}h)")
            lines += [f"- {why}: {', '.join(nums)}" for why, nums in groups.items()]
        else:
            lines += [f"- {r['bot']} #{r['number']} {r['title']} — {r['why']}" for r in found[k]]
    lines += [f"쓰기 실패: {f}" for f in fails]
    return "\n".join(lines) or "재점검: 찾은 것 없음"


def main(argv=None):
    p = argparse.ArgumentParser(prog="item_sweep.py", description="봇 대기 항목 재점검")
    p.add_argument("--apply", action="store_true", help="승인 항목 완료, 연결 PR 이 끝난 Waiting 항목을 In progress 로 깨움")
    p.add_argument("--json", action="store_true")
    p.add_argument("--stale-hours", type=float, default=24)
    a = p.parse_args(argv)
    now = float(os.environ.get("ITEM_SWEEP_NOW") or time.time())
    try:
        found = check(items(), alive_ids(), now, a.stale_hours)
    except SweepError as err:
        sys.stderr.write(f"오류: {err}\n")
        return 1
    fails = apply(found) if a.apply else []
    print(json.dumps({**found, "fails": fails}, ensure_ascii=False) if a.json else render(found, fails))
    return 3 if any(found.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
