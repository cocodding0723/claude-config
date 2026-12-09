"""묶음 승인 기록 조회(사용자 11-16 "전부 추천대로"). 사용자 승인 1회가 기록에 적힌 draft PR 생성·Jira 상태 전환을 함께 승인.
12-02 부터 계획서 컨펌은 없고, 사용자가 여러 건을 묶어 승인할 때만 메인이 씀. 파일 이름·plan_id 는 옛 이름 그대로.
기록: <허브 폴더>/plan-approvals/<plan_id>.json =
  {plan_id, approved_at, approver_quote, source:{item[, event]}, tickets:[{summary}], prs:[{repo, branch} | {repo, branch_glob, base, draft:true}], jira_transitions:[{key, to}]}
  prs 의 branch_glob 은 상시 승인(예: sprint-*/fix-lrm-*). draft 생성만 덮고 base 를 적으면 PR --base 가 같아야 함.
유효 조건: plan_id 가 파일 이름과 같음 + approved_at(ISO 8601, 시간대 포함)이 지금부터 7일 안 + approver_quote(사용자 원문 인용)가 비지 않음
+ source.item 이 가리키는 Orca 항목의 owner 답(commented) 중 인용문이 든 것이 있음(event 를 주면 그 답만). 12-09 부터 승인 원천은 항목 답뿐.
인용 대조는 메인(모델)이 사용자 말 없이 기록을 지어내는 것을 막기 위함. owner 답은 세션이 쓸 수 없음.
형식이 틀리거나 만료된 파일은 승인으로 치지 않음. 만료는 오래된 컨펌이 새 작업을 승인하지 않게 하려는 것. 기록 파일 쓰기는 메인만(plan-approval-write-guard.sh).
ready 전환·병합·라이브 작업은 이 기록으로 허용하지 않음(호출하는 쪽이 조회하지 않음)."""
import datetime
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import user_approval  # noqa: E402

DIR = "plan-approvals"
TTL = datetime.timedelta(days=7)


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def key_norm(k):
    return re.sub(r"[^A-Za-z0-9]", "", k or "").upper()


def fresh(approved_at, now=None):
    """approved_at 이 미래가 아니고 TTL 안이면 참. 시간대 없는·해석 불가 값은 거짓"""
    try:
        t = datetime.datetime.fromisoformat(approved_at)
    except (TypeError, ValueError):
        return False
    if t.tzinfo is None:
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return datetime.timedelta(0) <= now - t <= TTL


def show_item(num):
    """항목 JSON(result). 못 읽으면 None"""
    try:
        out = subprocess.run([os.environ.get("ORCA_BIN", "orca"), "bot", "item", "show", str(num), "--json"],
                             capture_output=True, text=True, timeout=15)
        return json.loads(out.stdout)["result"] if out.returncode == 0 else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def owner_said(rec, show=show_item):
    """기록의 인용문이 든 owner 답의 시각(초). 없으면 None"""
    src = rec.get("source") if isinstance(rec.get("source"), dict) else {}
    num, eid, q = str(src.get("item") or ""), str(src.get("event") or ""), norm(rec.get("approver_quote"))
    if not (num.isdigit() and q):
        return None
    for e in (show(num) or {}).get("events") or []:
        if (e.get("kind") == "commented" and (e.get("actor") or {}).get("kind") == "owner" and (not eid or e.get("id") == eid)
                and q in norm(str((e.get("data") or {}).get("text") or ""))):
            return float(e.get("at") or 0) / 1000
    return None


def valid(rec, name, show=show_item):
    return (isinstance(rec, dict) and rec.get("plan_id") == name and fresh(rec.get("approved_at"))
            and isinstance(rec.get("approver_quote"), str) and rec["approver_quote"].strip()
            and owner_said(rec, show) is not None)


def records(hub):
    """유효한 계획 승인 기록 목록. 폴더 없으면 빈 목록, 폴더·파일을 못 읽으면 OSError"""
    d = os.path.join(hub, DIR)
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json"):
            continue
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            try:
                rec = json.load(fh)
            except ValueError:
                continue
        if valid(rec, f[:-5]):
            out.append(rec)
    return out


def _items(rec, field):
    v = rec.get(field)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def pr_item_ok(x, repo, branch, base):
    """prs 항목 하나가 이 draft PR 생성을 덮는지. {repo, branch} 정확히 또는 {repo, branch_glob, base?, draft:true} 상시 승인"""
    if x.get("repo") != repo:
        return False
    if x.get("branch"):
        return x["branch"] == branch
    if x.get("branch_glob") and x.get("draft", True) is True:
        return user_approval.branch_ok(str(x["branch_glob"]), True, branch) and (not x.get("base") or x["base"] == base)
    return False


def find_pr(hub, repo, branch, base=""):
    """repo:branch 를 덮는 계획의 plan_id → 없으면 사용자 터미널 승인(board-approve, Slack 봇이 꺼져 있을 때) → 없으면 ''.
    base 는 PR 의 --base(모르면 ''). 항목에 base 가 있으면 같아야 함"""
    for r in records(hub):
        if any(pr_item_ok(x, repo, branch, base) for x in _items(r, "prs")):
            return r["plan_id"]
    return user_approval.find_pr(hub, repo, branch, base)


def find_ticket(hub, summary):
    s = norm(summary)
    for r in records(hub):
        if any(norm(x.get("summary")) == s for x in _items(r, "tickets")):
            return r["plan_id"]
    return ""


def find_transition(hub, key, to=""):
    """이슈 키가 같고, 기록·요청 둘 다 대상 상태가 있으면 그것도 같아야 함"""
    k = key_norm(key)
    for r in records(hub):
        for x in _items(r, "jira_transitions"):
            if key_norm(x.get("key")) == k and (not to or not x.get("to") or norm(x["to"]) == norm(to)):
                return r["plan_id"]
    return ""
