"""기간 위임 조회(사용자 12-01 "승인 대기 병목"). "오늘 18시까지 <프로젝트>의 <종류>는 <조건> 통과 시 자동 승인" 기록.
기록은 사용자 본인 입력으로만 생김. 길은 둘이고 둘 다 대조로 확인함(기록 파일만으로는 인정하지 않음):
1. 터미널: 사용자가 '! board-delegate …' 로 실행 → <허브>/delegations.jsonl 한 줄. 같은 세션 기록에 사용자가 친 같은 '!' 명령이 있어야 인정
   (user_approval 방식). 원장 쓰기·board-delegate 실행은 모든 세션에서 훅(plan_write_guard)이 거부.
2. Slack: 메인이 <허브>/delegations/<id>.json 에 사용자 답 원문 인용을 기록. slack-inbox.jsonl 의 그 ts 답 본문에 인용이 들어 있고,
   인용에 '위임' 이 있고, 만료가 그 답 시각부터 24시간 안이어야 인정(plan_approval 방식). 폴더 쓰기는 메인만.
병합은 위임 불가(KINDS 에 없음, board-delegate 도 거부). 만료 필수, 기록 시각부터 최대 24시간(autopilot 은 7일).
autopilot(자율주행, 12-02): 중간 관문(계획 승인·이해 확인·되돌리기 쉬움/보통 카드)을 사람 없이 통과. 범위는 hubs/decide_tiers.tsv 의 autopilot 줄.
조건 근거가 생기기 전(계획 단계)에 쓰여 조건은 any 만. 최종 검수·병합·Jira·시트는 범위 밖이라 그대로 사람에게 감.
같은 (종류, 프로젝트) 는 가장 최근 기록이 기준: 취소(revoke) 기록이 뒤에 있으면 꺼짐.
조건: checks = 위험·화면 파일 없음 + 검사 통과 근거(auto_ready 규칙), any = 조건 없음. 근거를 못 주는 호출처는 checks 위임으로 통과하지 않음."""
import datetime
import glob
import json
import os
import shlex
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import auto_ready  # noqa: E402
import plan_approval  # noqa: E402
import user_approval  # noqa: E402

LEDGER = "delegations.jsonl"
DIR = "delegations"
CMD = "board-delegate"
# 종류 → 결정 번호 머리. 병합(D-MRG·D-PR)은 일부러 없음
KINDS = {"sheet": "D-SHEET", "review": "D-REVW", "plan": "D-PLAN", "jira": "D-JST", "autopilot": "decide_tiers.tsv autopilot 줄",
         "away": "자리 비움. 승인 아님, 자율주행 결정을 카드 없이 진행(decide_tiers.tsv cowork 줄)"}
CONDS = ("checks", "any")
AUTOPILOT = "autopilot"
MAX_SPAN = datetime.timedelta(hours=24)
# 자율주행은 기능 하나(보통 며칠)를 맡기는 설정이라 24시간이면 매일 다시 켜야 함. 범위가 중간 관문뿐이라 상한만 늘림
SPAN = {AUTOPILOT: datetime.timedelta(days=7)}
ONLY_COND = {AUTOPILOT: "any", "away": "any"}
SLACK_WORD = "위임"
REPORT_LOG = "decide-tier.jsonl"  # decide_tier 묶음 보고 원본
REPORT_KIND = "delegated"


def hub_dir():
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def _epoch(iso):
    try:
        t = datetime.datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    return t.timestamp() if t.tzinfo else None


def _shape_ok(rec):
    """종류·조건·기간 형식. 시작 시각 at_ts 는 호출자가 채움"""
    if rec.get("kind") not in KINDS or not str(rec.get("project") or "").strip():
        return False
    if rec.get("op") == "revoke":
        return True
    until = _epoch(rec.get("until"))
    if rec.get("cond") not in CONDS or rec.get("cond") != ONLY_COND.get(rec["kind"], rec.get("cond")):
        return False
    return until is not None and 0 < until - rec["at_ts"] <= SPAN.get(rec["kind"], MAX_SPAN).total_seconds()


def terminal_verified(rec):
    """세션 기록에 사용자가 친 '! board-delegate <argv>' 가 기록 시각 근처에 있는가"""
    sid = str(rec.get("session_id") or "")
    if not sid or "/" in sid or not isinstance(rec.get("argv"), list):
        return False
    for p in user_approval._transcripts(sid):
        for t, cmd in user_approval._bash_inputs(p, CMD):
            if abs(t - float(rec.get("ts") or 0)) > user_approval.SKEW_S:
                continue
            try:
                toks = shlex.split(cmd)
            except ValueError:
                continue
            i = next((k for k, x in enumerate(toks) if os.path.basename(x) == CMD), None)
            if i is not None and toks[i + 1:] == rec["argv"]:
                return True
    return False


def _terminal(hub):
    p = os.path.join(hub, LEDGER)
    if not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for ln in f:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("type") != "terminal":
                continue
            rec["at_ts"] = float(rec.get("ts") or 0)
            if _shape_ok(rec) and terminal_verified(rec):
                out.append(rec)
    return out


def _slack(hub):
    d = os.path.join(hub, DIR)
    if not os.path.isdir(d):
        return []
    texts, out = plan_approval.inbox_texts(hub), []
    for f in sorted(glob.glob(os.path.join(d, "*.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("id") != os.path.basename(f)[:-5]:
            continue
        src = rec.get("source") if isinstance(rec.get("source"), dict) else {}
        try:
            rec["at_ts"] = float(src.get("slack_ts") or 0)
        except ValueError:
            continue
        q = plan_approval.norm(rec.get("approver_quote"))
        rec["type"] = "slack"
        if q and SLACK_WORD in q and plan_approval.quoted(rec, texts) and _shape_ok(rec):
            out.append(rec)
    return out


def records(hub=None):
    """인정된 위임·취소 기록(시각순). 원장을 못 읽으면 OSError"""
    hub = hub or hub_dir()
    return sorted(_terminal(hub) + _slack(hub), key=lambda r: r["at_ts"])


def active(kind, projects, hub=None, now=None):
    """지금 켜진 위임 기록. 없으면 None. projects 는 호출처가 아는 이름들(대소문자 무시), 기록의 * 는 모든 프로젝트"""
    if kind not in KINDS:
        return None
    names = {str(p).lower() for p in projects if p}
    now = time.time() if now is None else now
    try:
        recs = records(hub)
    except OSError:
        return None
    last = None
    for r in recs:
        proj = str(r["project"]).lower()
        if r["kind"] == kind and (proj == "*" or proj in names) and r["at_ts"] <= now:
            last = r
    if last is None or last.get("op") == "revoke":
        return None
    return last if now < _epoch(last["until"]) else None


def evidence_ok(evidence):
    """checks 조건: {files:[경로], passed:bool}. 위험·화면 파일 없고 검사 통과"""
    if not isinstance(evidence, dict) or evidence.get("passed") is not True or not isinstance(evidence.get("files"), list):
        return False
    path = auto_ready.rules_path()
    return bool(path) and not auto_ready.blocked_files(evidence["files"], auto_ready.load_rules(path))


def allows(kind, projects, evidence=None, hub=None, now=None):
    """위임으로 자동 승인되면 그 위임 기록, 아니면 None. 위임이 없으면 늘 None(기존 동작)"""
    rec = active(kind, projects, hub, now)
    if rec is None:
        return None
    return rec if rec["cond"] == "any" or evidence_ok(evidence) else None


def note(rec, decision_id, title, project, hub=None, now=None):
    """자동 승인 한 건을 묶음 보고 원본에 남김. 실패해도 승인 판정은 바꾸지 않음"""
    hub = hub or hub_dir()
    row = {"at": int(time.time() if now is None else now), "kind": REPORT_KIND, "decision_id": decision_id, "title": str(title)[:120],
           "tag": project, "delegation": {"kind": rec["kind"], "project": rec["project"], "cond": rec["cond"], "until": rec["until"],
                                          "via": rec.get("type", "")}}
    path = os.path.join(hub, REPORT_LOG)
    try:
        with open(path, encoding="utf-8") as f:  # 관문을 여러 번 조회해도 한 위임·한 결정은 한 줄
            if any(f'"decision_id": {json.dumps(decision_id, ensure_ascii=False)}' in ln and f'"until": "{rec["until"]}"' in ln
                   and f'"kind": "{REPORT_KIND}"' in ln for ln in f):
                return
    except OSError:
        pass
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
