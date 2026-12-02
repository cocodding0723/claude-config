#!/usr/bin/env python3
"""기능(작업판 기능 카드) 하나의 살아 있는 상태 문서 생성. 중간보고·최종 결정 때 매번 새 문서를 만들지 않고 이 문서 최신판 1개를 붙임.

입력: 작업판(기능 카드·하위 카드·코멘트), 결정 기록(보고 대기열의 결정 카드·자동 처리 기록·Slack 답·코디네이터 decisions.tsv),
증거(코멘트의 evidence: 줄·커밋·PR), 다른 모델 검토 입력(<기능 폴더>/attention.md, 첫 줄 'reviewed by <모델>').
출력: <out_dir>/<기능 id>/<기능 id>-state.html(doc-kit 보고서 규칙), 같은 이름 .md 요약, state.json(직전 판 비교용), changes.txt(바뀐 부분).
섹션 순서: 3줄 요약·7단계 도식 → 사용자가 볼 것 → 결정 기록 → 단계 체크리스트 → 증거. 설정은 hubs/state_doc.tsv 한 곳.

사용:
  feature_state_doc.py <카드 id> [--hub-dir DIR] [--out-dir DIR] [--json]   만들고 경로 출력(하위 카드 id 를 줘도 기능 카드로 올라감)
  feature_state_doc.py <카드 id> --changes                                   직전 생성 때 바뀐 부분만 출력(만들지 않음)
종료: 0 생성 · 2 사용법·기능 카드 아님 · 4 작업판 읽기 실패
환경: BOARD_DIR(기본 ~/orca/board) LRM_HUB_DIR(기본 ~/.config/lrm-hubs) LRM_STATE_DOC_CONF(설정 경로 덮어쓰기)"""
import argparse
import base64
import csv
import datetime
import html
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_evidence as bev  # noqa: E402
import board_flow as bf  # noqa: E402
sys.path.insert(0, HERE)
import code_impact as ci  # noqa: E402
import impact_view as iv  # noqa: E402

CONF_NAME = "state_doc.tsv"
DEFAULTS = {"out_dir": "$BOARD_DIR/out/state", "final_heads": "D-REVW,D-RDY,D-BTCH", "attention": "attention.md",
            "change_lines": "3", "regen_timeout_s": "40", "impact_depth": "1", "impact_max": "24", "ba_files": "4", "ba_hunks": "3",
            "ba_lines": "40", "flow_input": "flow.puml,flow.md"}
SNAP_NAME, CHANGES_NAME = "state.json", "changes.txt"
REVIEWED_RE = re.compile(r"^\s*reviewed by\s+(\S.*)$", re.I)
NO_FLAGS = "없음"
# 결정 번호 머리 → 그 결정이 속한 단계. 모르는 머리는 '-'
PHASE_BY_HEAD = (("D-UNDR", "이해"), ("D-PLAN", "설계"), ("D-REVW", "검수"), ("D-BTCH", "검수"), ("D-RDY", "반영"), ("D-REC", "검증"))
ROUTE = {"user": "사용자", "auto": "자동 진행", "proceed": "같이 일하기", "delegated": "자율주행·위임", "coord": "코디네이터 판단", "wait": "답 대기"}
RISK_RE = re.compile(r"^\s*(?:⚠️|🔴|blocked)|(?:실패|막힘|차단|위험)\s*[:：(]", re.I)  # 코멘트 머리 '녹화 실패:'·'막힘(…)' 꼴
UNCHECKED_RE = re.compile(r"(?:확인 못 함|확인 못 한 것|미확인)\s*[:：]?\s*([^\n]{3,120})")
COMMIT_RE = re.compile(r"(?:병합|커밋|commit)\s*[:=]?\s*\b((?=[0-9a-f]*[a-f])[0-9a-f]{7,40})\b", re.I)
PR_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
USER_SOURCES = ("slack", "docsite")
SKIPPED_STAGE = {"understand": "understand", "plan": "design"}  # 건너뛰기 항목 → 건너뛴 단계(계획은 설계 단계의 일)
CARD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
KEEP = {"risks": 5, "unchecked": 6, "commits": 12}


def conf_path() -> str:
    return os.environ.get("LRM_STATE_DOC_CONF") or os.path.join(HERE, "..", CONF_NAME)


def load_conf(path: str = "") -> dict:
    """설정 표(키<TAB>값). 못 읽거나 빈 값이면 기본값"""
    conf = dict(DEFAULTS)
    try:
        with open(path or conf_path(), encoding="utf-8") as f:
            for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) >= 2 and not row[0].startswith("#") and row[1].strip():
                    conf[row[0].strip()] = row[1].strip()
    except (OSError, UnicodeError):
        pass
    return conf


def board_dir() -> str:
    return os.path.expanduser(os.environ.get("BOARD_DIR") or "~/orca/board")


def out_root(conf: dict) -> str:
    return os.path.expanduser(conf["out_dir"].replace("$BOARD_DIR", board_dir()))


def epic_id(card: str) -> str:
    """하위 카드 id(lrm-abc.3) → 기능 카드 id(lrm-abc)"""
    return str(card).split(".", 1)[0]


def token(eid: str) -> str:
    """결정 번호에 들어가는 기능 카드 표식(lrm-quxg → LRMQUXG). board_flow.decision_id 가 같은 꼴로 지음"""
    return re.sub(r"[^A-Za-z0-9]", "", eid).upper()


def paths(conf: dict, eid: str) -> dict:
    d = os.path.join(out_root(conf), eid)
    return {"dir": d, "html": os.path.join(d, f"{eid}-state.html"), "md": os.path.join(d, f"{eid}-state.md"),
            "snap": os.path.join(d, SNAP_NAME), "changes": os.path.join(d, CHANGES_NAME), "attention": os.path.join(d, conf["attention"])}


def latest(card: str, conf: "dict | None" = None) -> str:
    """그 카드가 속한 기능의 상태 문서 경로. 없으면 ''"""
    p = paths(conf or load_conf(), epic_id(card))["html"]
    return p if os.path.isfile(p) else ""


def changes(card: str, conf: "dict | None" = None) -> list:
    conf = conf or load_conf()
    try:
        with open(paths(conf, epic_id(card))["changes"], encoding="utf-8") as f:
            return [ln.rstrip("\n") for ln in f if ln.strip()][:int(conf["change_lines"])]
    except OSError:
        return []


# ---------- 읽기 ----------

def bd_json(*args):
    r = subprocess.run(["bd", *args, "--json"], capture_output=True, text=True, cwd=board_dir(), timeout=90)
    if r.returncode != 0:
        raise RuntimeError(f"bd {' '.join(args)} 실패: {r.stderr.strip()[:200]}")
    return json.loads(r.stdout or "null")


def read_jsonl(path: str) -> list:
    return bf.read_jsonl(path)


def read_tsv(path: str) -> list:
    """decision-log 형식 decisions.tsv(머리 줄 포함) → dict 목록"""
    try:
        with open(path, encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    except (OSError, UnicodeError):
        return []
    if not rows:
        return []
    head = [h.strip() for h in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:] if any(c.strip() for c in r)]


def ci_state(checks) -> str:
    """gh statusCheckRollup → 통과·실패·진행·없음"""
    states = [str(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in checks or []]
    if not states:
        return "없음"
    if any(x in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT") for x in states):
        return "실패"
    return "통과" if all(x in ("SUCCESS", "NEUTRAL", "SKIPPED") for x in states) else "진행"


def find_prs(epic: dict) -> list:
    """기능 브랜치의 PR·CI(gh). gh 가 없거나 실패하면 [] — 문서 생성은 그대로 진행"""
    repo = next((l[5:] for l in bf.labels(epic) if l.startswith("repo:")), "")
    branch = next((l[7:] for l in bf.labels(epic) if l.startswith("branch:")), "")
    if not (repo and branch and os.path.isdir(repo)):
        return []
    try:
        r = subprocess.run(["gh", "pr", "list", "--head", branch, "--state", "all", "--json", "url,state,statusCheckRollup"],
                           capture_output=True, text=True, cwd=repo, timeout=20)
        rows = json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [{"url": x["url"], "ci": f"{x.get('state', '')} · CI {ci_state(x.get('statusCheckRollup'))}"} for x in rows if x.get("url")]


def label_value(epic: dict, head: str) -> str:
    return next((l[len(head):] for l in bf.labels(epic) if l.startswith(head)), "")


def read_flow_input(conf: dict, eid: str) -> dict:
    """코디네이터가 적은 흐름(flow.puml 은 plantuml 로 SVG, flow.md 는 글). 없으면 {}"""
    d = paths(conf, eid)["dir"]
    for name in [x.strip() for x in conf["flow_input"].split(",") if x.strip()]:
        path = os.path.join(d, name)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if name.endswith(".puml"):
            try:
                r = subprocess.run(["plantuml", "-tsvg", "-pipe"], input=text, capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and "<svg" in r.stdout:
                    return {"svg": r.stdout[r.stdout.index("<svg"):]}
            except (OSError, subprocess.SubprocessError):
                pass
            return {"text": text}
        return {"text": text}
    return {}


def impact_data(epic: dict, conf: dict, others: list) -> dict:
    """기능 브랜치 vs 기반의 코드 영향·위험·다른 기능과 겹치는 파일·핵심 before/after. 저장소·브랜치가 없으면 error 칸만"""
    repo, base, head = label_value(epic, "repo:"), label_value(epic, "base:") or "origin/dev", label_value(epic, "branch:")
    if not (repo and head and os.path.isdir(repo)):
        return {"error": "기능 카드에 repo:·branch: 표시가 없어 코드 영향을 계산하지 못함"}
    try:
        res = ci.cached(repo, base, head, int(conf["impact_depth"]), paths(conf, epic["id"])["dir"])
    except (LookupError, RuntimeError, OSError, subprocess.SubprocessError) as e:
        return {"error": f"코드 영향 계산 실패: {e}"}
    over = ci.overlaps(repo, base, res["files"], [b for b in others if b != head])
    risks = ci.risks(res)
    for br, files in list(over.items())[:2]:
        risks.append(f"다른 기능 브랜치 {br} 도 같은 파일 {len(files)}개를 고친다({', '.join(os.path.basename(f) for f in files[:3])}). 병합 순서에 따라 충돌한다")
    by_file = {}
    for n in res["nodes"]:
        if n["level"] == 0 and n.get("file", "").endswith(".cs"):
            by_file.setdefault(n["file"], n["label"])
    top = sorted(by_file, key=lambda f: (f in res["added"], -res["files"].get(f, 0)))[:int(conf["ba_files"])]  # 고친 파일 먼저, 새 파일은 before 가 비어 뒤로
    blocks = []
    cap = int(conf["ba_lines"])
    for f in top:
        hk = ci.hunks(repo, res["base"], res["head"], f)
        blocks.append({"file": f, "label": by_file[f], "changed": res["files"].get(f, 0), "total": len(hk),
                       "hunks": [{"header": x["header"], "before": x["before"][:cap], "after": x["after"][:cap]} for x in hk[:int(conf["ba_hunks"])]],
                       "why": ci.last_subject(repo, res["base"], res["head"], f)})
    return {"res": res, "risks": risks, "overlaps": over, "ba": blocks}


def other_branches(epic: dict, bd=bd_json) -> list:
    """같은 저장소에서 열린 다른 기능의 브랜치들"""
    repo = label_value(epic, "repo:")
    try:
        rows = bd("list", "--type", "epic", "--status", "open") or []
    except (RuntimeError, subprocess.SubprocessError):
        return []
    return [label_value(r, "branch:") for r in rows if r.get("id") != epic.get("id") and label_value(r, "repo:") == repo and label_value(r, "branch:")]


def gather(card: str, hub_dir: str, conf: dict, bd=bd_json, prs=find_prs, impact=impact_data) -> dict:
    """문서에 필요한 원자료를 한 번에 모음. 작업판을 못 읽으면 RuntimeError"""
    eid = epic_id(card)
    shown = bd("show", eid)
    epic = shown[0] if isinstance(shown, list) and shown else shown
    if not isinstance(epic, dict):
        raise RuntimeError(f"카드 {eid} 없음")
    kids = bd("list", "--parent", eid, "--all") or []
    texts = []
    for c in [epic, *kids]:
        try:
            texts += [{"card": c["id"], "at": x.get("created_at") or "", "text": x.get("text") or ""} for x in bd("comments", c["id"]) or []]
        except RuntimeError:
            pass
    ws = bf.coordinator_ws(epic) or next((l[3:] for l in bf.labels(epic) if l.startswith("ws:")), "")
    tsv = read_tsv(os.path.join(ws, "decisions.tsv")) if ws else []
    p = paths(conf, eid)
    try:
        with open(p["attention"], encoding="utf-8") as f:
            attention = f.read()
    except OSError:
        attention = ""
    return {"epic": epic, "kids": kids, "comments": sorted(texts, key=lambda x: x["at"]), "tsv": tsv, "attention": attention,
            "reports": read_jsonl(os.path.join(hub_dir, bf.OUTBOX_NAME)), "tier": read_jsonl(os.path.join(hub_dir, "decide-tier.jsonl")),
            "inbox": read_jsonl(os.path.join(hub_dir, bf.INBOX_NAME)), "ws": ws, "prs": prs(epic),
            "impact": impact(epic, conf, other_branches(epic, bd)), "flow": read_flow_input(conf, eid)}


# ---------- 판단(순수 함수) ----------

def phase_of(did: str) -> str:
    return next((name for head, name in PHASE_BY_HEAD if did.startswith(head)), "-")


def when(v) -> str:
    """에포크 초·ISO 글 → 'MM-DD HH:MM'(현지)"""
    try:
        t = datetime.datetime.fromtimestamp(float(v))
    except (TypeError, ValueError):
        try:
            t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone()
        except ValueError:
            return str(v)[:16]
    return t.strftime("%m-%d %H:%M")


def line_of(text: str, head: str) -> str:
    m = re.search(rf"^[\s>*-]*{head}\s*[:：]\s*(.+)$", text or "", re.M)
    return m.group(1).strip() if m else ""


def user_answer(inbox: list, did: str) -> "dict | None":
    return next((r for r in reversed(inbox) if r.get("decision_id") == did
                 and (r.get("source") in USER_SOURCES or r.get("type") in bf.POLLED_TYPES or r.get("type") == "button")
                 and r.get("source") != "auto"), None)


def answer_text(r: dict) -> str:
    if r.get("action") == "pick" and r.get("pick") is not None:
        return f"선택 {r['pick']}" + (f" ({r['option_text']})" if r.get("option_text") else "")
    return (r.get("text") or r.get("option_text") or r.get("action") or "답")[:80]


def decisions(data: dict) -> list:
    """결정 기록 행(오래된 순): 시각·단계·결정·왜·근거·결과·길. 같은 결정 번호는 한 줄로 합침"""
    eid = data["epic"]["id"]
    ids = {eid, *(k["id"] for k in data["kids"])}
    tok = token(eid)
    rows = {}
    for r in data["reports"]:
        did = str(r.get("decision_id") or "")
        if r.get("kind") != "decide" or not did or not (r.get("card") in ids or tok in did):
            continue
        text = str(r.get("text") or "")
        rows[did] = {"at": r.get("at"), "id": did, "phase": phase_of(did), "what": text.split("\n", 1)[0],
                     "why": line_of(text, "배경"), "evidence": ", ".join(os.path.basename(f) for f in r.get("files") or []) or "문서 없음",
                     "result": "", "route": "wait", "rec": str(r.get("recommend") or "")}
    for t in data["tier"]:
        did = str(t.get("decision_id") or "")
        if tok not in did:
            continue
        row = rows.setdefault(did, {"at": t.get("at"), "id": did, "phase": phase_of(did), "what": str(t.get("title") or did),
                                    "why": "", "evidence": "-", "result": "", "route": "wait", "rec": str(t.get("recommended") or "")})
        kind = t.get("kind")
        if kind in ("auto", "delegated", "proceed"):
            row["route"] = kind
            row["result"] = f"추천 {row['rec'] or t.get('recommended') or ''}안으로 진행".replace("추천 안", "추천안")
    for did, row in rows.items():
        if ans := user_answer(data["inbox"], did):
            row["route"], row["result"] = "user", f"사용자: {answer_text(ans)}"
            row["answered"] = ans.get("received_at")
    out = sorted(rows.values(), key=lambda r: bf.num(r["at"]))
    for t in data["tsv"]:
        out.append({"at": t.get("시각", ""), "id": "", "phase": "-", "what": t.get("무엇", ""), "why": t.get("왜", ""),
                    "evidence": t.get("근거", ""), "result": t.get("결과", ""), "route": "coord", "undo": t.get("되돌리기", "")})
    return out


def stage_rows(epic: dict, comments: list) -> list:
    """7단계 체크리스트: 상태(완료·진행·남음·건너뜀)와 이유"""
    cur = bf.current(epic)
    ci = bf.order(cur) if cur else -1
    skipped = {SKIPPED_STAGE[k]: f"사용자 지정 건너뛰기({bf.SKIP_ITEMS[k][0]})" for k in bf.skips(epic) if k in SKIPPED_STAGE}
    if bf.size_of(epic) == bf.SMALL:
        skipped.setdefault("design", "작은 기능은 설계를 건너뜀(흐름 규칙)")
    moved = {}
    for c in comments:
        m = re.match(r"^단계:\s*(\d)\s*\S+(?:\s*—\s*(.+))?", c["text"])
        if m and c["card"] == epic["id"]:
            moved[int(m.group(1))] = (c["at"], (m.group(2) or "").strip())
    rows = []
    for i, s in enumerate(bf.STAGES):
        if s.key in skipped and i < ci:
            status, note = "skip", skipped[s.key]
        elif i < ci:
            status, note = "done", moved.get(i, ("", ""))[1]
        elif i == ci:
            status, note = "now", moved.get(i, ("", ""))[1]
        else:
            status, note = "todo", ""
        rows.append({"key": s.key, "name": s.name, "status": status, "note": note, "at": moved.get(i, ("", ""))[0]})
    return rows


def evidence(data: dict) -> dict:
    texts = [c["text"] for c in data["comments"]]
    found = bev.parse(texts)
    commits = list(dict.fromkeys(m for t in texts for m in COMMIT_RE.findall(t)))
    prs = list(dict.fromkeys([m for t in texts for m in PR_RE.findall(t)] + [p["url"] for p in data.get("prs", [])]))
    files = list(dict.fromkeys((k, p, s) for k, v in found.items() for p, s in v))
    ci = {p["url"]: p["ci"] for p in data.get("prs", [])}
    return {"files": files, "commits": commits[-KEEP["commits"]:], "prs": prs, "ci": ci}


def attention(text: str) -> dict:
    """다른 모델 검토 입력. 첫 줄 'reviewed by <모델>' 이 없으면 검토 안 됨으로 봄"""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    m = REVIEWED_RE.match(lines[0]) if lines else None
    if not m:
        return {"by": "", "flags": []}
    flags = [re.sub(r"^\s*[-*•]\s*", "", ln) for ln in lines[1:]]
    return {"by": m.group(1).strip(), "flags": [f for f in flags if f and f.lower() not in ("no flags", NO_FLAGS)]}


def build(data: dict) -> dict:
    """원자료 → 문서 모델(렌더·비교가 함께 씀)"""
    epic, kids = data["epic"], data["kids"]
    desc = str(epic.get("description") or "")
    dec = decisions(data)
    pending = [d for d in dec if d["route"] == "wait"]
    risks = [c["text"].split("\n", 1)[0][:140] for c in data["comments"] if RISK_RE.search(c["text"])][-KEEP["risks"]:]
    risks += [f"결정 '{d['what']}' 결과 {d['result']}" for d in dec if d["route"] == "coord" and re.search(r"미결|불가", d["result"] + d.get("undo", ""))]
    unchecked = []
    for c in data["comments"]:
        unchecked += [m.strip(" ,.()·") for m in UNCHECKED_RE.findall(c["text"])]
    unchecked = list(dict.fromkeys(u for u in unchecked if len(u) >= 4))[-KEEP["unchecked"]:]
    closed = sum(1 for k in kids if k.get("status") == "closed")
    stages = stage_rows(epic, data["comments"])
    cur = next((s for s in stages if s["status"] == "now"), None)
    return {"id": epic["id"], "name": bf.feature_name(epic), "goal": line_of(desc, "목표"), "check": line_of(desc, "확인 방법"),
            "out": line_of(desc, "범위 밖"), "size": bf.SIZES.get(bf.size_of(epic), "미정"), "stage": cur["name"] if cur else "미정",
            "stage_no": bf.order(bf.stage(cur["key"])) if cur else -1, "stages": stages,
            "cards": [{"id": k["id"], "title": bf.LABEL_PREFIX.sub("", k.get("title") or ""), "status": k.get("status")} for k in kids],
            "closed": closed, "total": len(kids), "decisions": dec, "pending": pending, "risks": risks, "unchecked": unchecked,
            "evidence": evidence(data), "review": attention(data["attention"]), "ws": data["ws"],
            "impact": data.get("impact") or {}, "flow": data.get("flow") or {}}


def snapshot(m: dict) -> dict:
    return {"stage": m["stage"], "closed": m["closed"], "total": m["total"], "pending": [d["id"] for d in m["pending"]],
            "results": {d["id"] or d["what"]: d["result"] for d in m["decisions"]}, "commits": len(m["evidence"]["commits"]),
            "files": len(m["evidence"]["files"]), "reviewed": m["review"]["by"], "unchecked": len(m["unchecked"])}


def diff(prev: "dict | None", cur: dict, limit: int = 3) -> list:
    """직전 판과 비교한 바뀐 부분(쉬운 말, 중요한 순). 첫 생성이면 지금 위치 한 줄"""
    if not prev:
        return [f"상태 문서 첫 생성: 지금 {cur['stage']} 단계, 하위 카드 {cur['closed']}/{cur['total']} 완료"][:limit]
    out = []
    if prev.get("stage") != cur["stage"]:
        out.append(f"단계 이동: {prev.get('stage')} → {cur['stage']}")
    new_results = [k for k, v in cur["results"].items() if v and prev.get("results", {}).get(k) != v]
    if new_results:
        out.append(f"결정 {len(new_results)}건 결과 기록: {', '.join(new_results[:2])}")
    added = [d for d in cur["pending"] if d not in prev.get("pending", [])]
    if added:
        out.append(f"새로 답을 기다리는 결정 {len(added)}건: {', '.join(added[:2])}")
    if prev.get("closed") != cur["closed"] or prev.get("total") != cur["total"]:
        out.append(f"하위 카드 {prev.get('closed')}/{prev.get('total')} → {cur['closed']}/{cur['total']} 완료")
    if cur["commits"] > prev.get("commits", 0) or cur["files"] > prev.get("files", 0):
        out.append(f"증거 추가: 커밋 {cur['commits'] - prev.get('commits', 0)}건, 파일 {cur['files'] - prev.get('files', 0)}건")
    if cur["reviewed"] and cur["reviewed"] != prev.get("reviewed"):
        out.append(f"다른 모델 검토 반영: {cur['reviewed']}")
    return (out or ["바뀐 것 없음"])[:limit]


# ---------- 출력 ----------

INTERNAL_RE = re.compile(r"\bctx_[0-9a-f]+\b|\bfixup\b|\bP[123]\b")  # doc-kit check.py 가 막는 내부 기호


def esc(v) -> str:
    return html.escape(INTERNAL_RE.sub("작업 묶음", str(v or "")))


STATUS = {"done": ("✅", "완료"), "now": ("🔄", "진행"), "todo": ("·", "남음"), "skip": ("⏭️", "건너뜀")}
CSS = """:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--card:#f6f8fa;--line:#d0d7de;--warn:#fff8c5;--ok:#dafbe1;--bad:#ffebe9;--now:#0969da}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--card:#161b22;--line:#30363d;--warn:#3a2f00;--ok:#0f2e1a;--bad:#3d1214;--now:#4493f8}}
body{background:var(--bg);color:var(--fg);font:16px/1.7 -apple-system,"Apple SD Gothic Neo",sans-serif;margin:0 auto;max-width:1040px;padding:16px;word-break:keep-all}
h1{font-size:25px;margin:8px 0}h2{font-size:20px;margin-top:34px;border-bottom:2px solid var(--line);padding-bottom:4px}
.summary{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 18px;font-size:16.5px}
.ask{background:var(--warn);border-radius:12px;padding:12px 16px;border:1px solid var(--line)}
.meta{color:var(--muted);font-size:14px}.bar{height:10px;background:var(--card);border:1px solid var(--line);border-radius:6px;overflow:hidden}.bar i{display:block;height:100%;background:var(--now)}
table{border-collapse:collapse;width:100%;font-size:14.5px}td,th{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}th{background:var(--card)}
.diagram{overflow-x:auto}.diagram svg{max-width:100%;height:auto}.diagram text{fill:var(--fg)}
.diagram rect{fill:var(--card);stroke:var(--line)}.diagram rect.done{fill:var(--ok)}.diagram rect.now{stroke:var(--now);stroke-width:3}.diagram rect.skip{fill:var(--bg);stroke-dasharray:4 3}
.diagram line{stroke:var(--muted)}
details.ref{margin-top:30px;color:var(--muted);font-size:14px}code{font-size:13.5px}"""


def chips(stages: list) -> str:
    """7단계 진행 표시 한 줄(지금 단계 굵게)"""
    return '<div class="chips">' + "".join(f'<span class="chip {st["status"]}">{i} {esc(st["name"])} {STATUS[st["status"]][0]}</span>' for i, st in enumerate(stages)) + "</div>"


SHOT_MAX_BYTES = 1_500_000


def shots(files: list, limit: int = 2) -> list:
    """증거 화면 캡처를 문서에 넣을 data URI 로(최근 것부터 limit 개). 크거나 없으면 건너뜀"""
    out = []
    for kind, path, _ in reversed(files):
        if kind != "screenshot" or not os.path.isfile(path) or os.path.getsize(path) > SHOT_MAX_BYTES:
            continue
        mime = "image/png" if path.lower().endswith(".png") else "image/jpeg"
        with open(path, "rb") as f:
            out.append((os.path.basename(path), f"data:{mime};base64," + base64.b64encode(f.read()).decode()))
        if len(out) >= limit:
            break
    return out


def summary_lines(m: dict) -> list:
    pct = round(100 * m["closed"] / m["total"]) if m["total"] else 0
    todo = f"답을 기다리는 결정 {len(m['pending'])}건이 있다" if m["pending"] else "지금 사용자가 할 일은 없다"
    goal = m["goal"] or "목표 줄이 없다"
    return [f"무엇: {goal[:60]}", f"어디까지: {m['stage']} 단계, 하위 카드 {m['closed']}/{m['total']} 완료({pct}%)", f"할 일: {todo}"]


def render_html(m: dict, now: str) -> str:
    pct = round(100 * m["closed"] / m["total"]) if m["total"] else 0
    s = [f'<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<meta name="doc-kit-kind" content="보고서">', f"<title>{esc(m['name'])} 상태</title><style>{CSS}\n{iv.CSS}</style>",
         f"<h1>📄 {esc(m['name'])} — 상태</h1>",
         f'<p class="meta">기능 카드 <code>{esc(m["id"])}</code> · 크기 {esc(m["size"])} · {esc(now)} 생성(자동, 단계·결정·완료 때 다시 만듦)</p>',
         '<div class="summary" data-check="summary"><b>3줄 요약</b><br>' + "<br>".join(f"{'①②③'[i]} {esc(t)}" for i, t in enumerate(summary_lines(m))) + "</div>",
         chips(m["stages"]),
         f'<p><b>완료 조건:</b> {esc(m["check"] or "확인 방법 줄 없음(미확인)")}</p>',
         f'<div class="bar"><i style="width:{pct}%"></i></div><p class="meta">진행률: 하위 카드 {m["closed"]}/{m["total"]} 완료 · 단계 {max(m["stage_no"], 0)}/6</p>']
    rv = m["review"]
    s.append('<h2 data-check="decision">🙋 사용자가 볼 것</h2>')
    s.append(f'<p class="meta">검토자: {esc("reviewed by " + rv["by"]) if rv["by"] else "없음 — 다른 모델 검토 전"}. 이 문서에서 새로 묻는 결정 없음(결정은 Slack 카드로 묻는다).</p>')
    s.append("<h3>결정할 것</h3>" + ("<ul>" + "".join(f"<li><b>{esc(d['what'])}</b> — {esc(d['why'] or '배경 없음')} <small>(<code>{esc(d['id'])}</code>, 추천 {esc(d['rec'])})</small></li>" for d in m["pending"]) + "</ul>" if m["pending"] else "<p>없음</p>"))
    if rv["by"]:
        s.append("<h3>다른 모델이 짚은 것</h3>" + ("<ul>" + "".join(f"<li>{esc(f)}</li>" for f in rv["flags"]) + "</ul>" if rv["flags"] else "<p>지적 없음</p>"))
    imp = m["impact"]
    risks = [f"코드 영향: {r}" for r in imp.get("risks", [])] + m["risks"]
    s.append("<h3>⚠️ 위험</h3>" + ("<ul>" + "".join(f"<li>{esc(r)}</li>" for r in risks) + "</ul>" if risks else "<p>없음</p>"))
    s.append("<h3>확인 못 한 것</h3>" + ("<ul>" + "".join(f"<li>{esc(u)}</li>" for u in m["unchecked"]) + "</ul>" if m["unchecked"] else "<p>없음</p>"))
    res = imp.get("res") or {}
    s.append("<h2>🔄 흐름 도식</h2>" + iv.flow_section(res, m["flow"]))
    s.append("<h2>📄 코드 영향 도식</h2>" + (f"<p>{esc(imp['error'])}</p>" if imp.get("error") else iv.impact_section(res, m.get("impact_max", 24))))
    s.append("<h2>🔄 핵심 변경 before / after</h2>" + iv.ba_section(imp.get("ba", []), shots(m["evidence"]["files"])))
    s.append("<h2>🔄 결정 기록</h2><p class=\"meta\">사람 없이 넘어간 결정(자동 진행·자율주행·같이 일하기)도 함께 적는다. 근거 칸은 가리키는 것만 적는다.</p>")
    s.append("<table><tr><th>시각</th><th>단계</th><th>결정</th><th>왜</th><th>근거</th><th>누가</th><th>결과</th></tr>")
    for d in m["decisions"]:
        s.append(f"<tr><td>{esc(when(d['at']))}</td><td>{esc(d['phase'])}</td><td>{esc(d['what'])}</td><td>{esc(d['why'])}</td><td>{esc(d['evidence'])}</td>"
                 f"<td>{esc(ROUTE[d['route']])}</td><td>{esc(d['result'] or '-')}</td></tr>")
    s.append("</table>" if m["decisions"] else "</table><p>기록된 결정 없음</p>")
    s.append("<h2>✅ 단계 체크리스트</h2><table><tr><th>단계</th><th>상태</th><th>메모·건너뛴 이유</th></tr>")
    for i, st in enumerate(m["stages"]):
        mark, word = STATUS[st["status"]]
        s.append(f"<tr><td>{i} {esc(st['name'])}</td><td>{mark} {word}</td><td>{esc(st['note'])}</td></tr>")
    s.append("</table><h3>하위 카드</h3><ul>" + "".join(
        f"<li>{'✅' if c['status'] == 'closed' else '🔄' if c['status'] == 'in_progress' else '·'} {esc(c['title'])} <small><code>{esc(c['id'])}</code></small></li>" for c in m["cards"]) + "</ul>")
    ev = m["evidence"]
    s.append("<h2>📄 증거</h2>")
    s.append("<p><b>커밋:</b> " + (", ".join(f"<code>{esc(c[:9])}</code>" for c in ev["commits"]) or "없음") + "</p>")
    s.append("<p><b>PR:</b> " + (", ".join(f'<a href="{esc(p)}">#{esc(p.rsplit("/", 1)[-1])}</a> {esc(ev["ci"].get(p, ""))}' for p in ev["prs"]) or "없음") + "</p>")
    s.append("<table><tr><th>종류</th><th>파일</th><th>커밋</th></tr>" + "".join(
        f"<tr><td>{esc(k)}</td><td><code>{esc(p)}</code></td><td>{esc(sha[:9])}</td></tr>" for k, p, sha in ev["files"]) + "</table>" if ev["files"] else "<p>시험·화면 증거 파일 없음</p>")
    s.append(f'<details class="ref" data-check="ref"><summary>참고</summary>범위 밖: {esc(m["out"] or "없음")}<br>코디네이터 작업 공간: <code>{esc(m["ws"] or "미확인")}</code><br>'
             "다른 모델 검토 입력: 기능 폴더의 attention.md(첫 줄 reviewed by 모델 이름). 생성기: feature_state_doc.py</details>")
    return "\n".join(s) + "\n</html>\n"


def render_md(m: dict, now: str, changed: list) -> str:
    lines = [f"# {m['name']} 상태 ({now})", "", *[f"- {t}" for t in summary_lines(m)], "", "## 바뀐 부분", *[f"- {c}" for c in changed], "",
             f"검토자: {('reviewed by ' + m['review']['by']) if m['review']['by'] else '없음'}", ""]
    if m["pending"]:
        lines += ["## 결정할 것", *[f"- {d['what']} (`{d['id']}`)" for d in m["pending"]], ""]
    return "\n".join(lines)


def write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def generate(card: str, hub_dir: str = "", conf: "dict | None" = None, bd=bd_json, now: "datetime.datetime | None" = None, prs=find_prs,
             impact=impact_data) -> dict:
    """만들고 {html, md, changes} 반환. 작업판을 못 읽으면 RuntimeError"""
    conf = conf or load_conf()
    hub_dir = hub_dir or os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
    m = build(gather(card, hub_dir, conf, bd, prs, impact))
    m["impact_max"] = int(conf["impact_max"])
    p = paths(conf, m["id"])
    os.makedirs(p["dir"], exist_ok=True)
    try:
        with open(p["snap"], encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = None
    snap = snapshot(m)
    changed = diff(prev, snap, int(conf["change_lines"]))
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M")
    write(p["html"], render_html(m, stamp))
    write(p["md"], render_md(m, stamp, changed))
    if prev != snap:  # 같은 내용으로 다시 만들면 직전 변경 줄을 지우지 않음
        write(p["changes"], "\n".join(changed) + "\n")
        write(p["snap"], json.dumps(snap, ensure_ascii=False))
    return {"html": p["html"], "md": p["md"], "changes": changes(m["id"], conf)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0], formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("card")
    ap.add_argument("--hub-dir", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--changes", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not CARD_RE.match(a.card):
        print(f"오류: 카드 id 형식 '{a.card}'. 조치: 예 lrm-quxg", file=sys.stderr)
        return 2
    conf = load_conf()
    if a.out_dir:
        conf["out_dir"] = a.out_dir
    if a.changes:
        print("\n".join(changes(a.card, conf)))
        return 0
    try:
        res = generate(a.card, a.hub_dir, conf)
    except (RuntimeError, subprocess.SubprocessError, OSError, ValueError) as e:
        print(f"오류: {e}. 조치: bd 동작·BOARD_DIR 확인 뒤 다시 실행", file=sys.stderr)
        return 4
    print(json.dumps(res, ensure_ascii=False) if a.json else f"{res['html']}\n{res['md']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
