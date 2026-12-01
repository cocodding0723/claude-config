"""draft 해제(ready)를 사용자 카드 없이 통과시킬 PR 판정(사용자 12-01 "승인 병목").
조건 셋을 모두 만족할 때만 통과:
1. 바뀐 파일에 화면·데이터 에셋(asset_ext·asset_path)과 위험 영역(risk_path)이 없음. 규칙은 작업판 board/size_rules.tsv 한 곳.
   화면 동작 변경·운영 데이터·결제·저장은 사용자 승인으로 남기기로 했으므로 여기서 걸러 카드 길로 보냄.
2. PR 머리 커밋의 검사 통과 근거: CI 검사가 1개 이상이고 모두 성공, 또는 로컬 검사기 기록(local-gate/<커밋>.*.json)에 실패 단계 없음.
3. PR 이 draft 이고 열려 있음.
조회 실패·규칙 파일 없음은 통과로 치지 않음(호출자가 기존 카드 길로 감)."""
import fnmatch
import glob
import json
import os
import subprocess

HERE = os.path.dirname(os.path.realpath(__file__))
GH_TIMEOUT = 20
OK_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
RULE_KINDS = ("asset_ext", "asset_path", "risk_path")


def rules_path():
    for p in (os.path.join(HERE, "..", "..", "..", "board", "size_rules.tsv"),
              os.path.join(os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board"), "size_rules.tsv")):
        if os.path.isfile(p):
            return p
    return ""


def load_rules(path):
    """size_rules.tsv → {종류: [값]}. 화면·위험 판정에 쓰는 종류만"""
    out = {k: [] for k in RULE_KINDS}
    with open(path, encoding="utf-8") as f:
        for ln in f:
            cols = ln.rstrip("\n").split("\t")
            if len(cols) >= 2 and cols[0] in out and cols[1]:
                out[cols[0]].append(cols[1].lower())
    return out


def blocked_files(names, rules):
    """사용자 승인이 필요한 파일(화면·데이터 에셋, 위험 영역)"""
    hit = []
    for n in names:
        low = n.lower()
        if (any(low.endswith(e) for e in rules["asset_ext"])
                or any(fnmatch.fnmatchcase(low, p) for p in rules["asset_path"] + rules["risk_path"])):
            hit.append(n)
    return hit


def ci_passed(checks):
    """CI 검사가 1개 이상이고 모두 끝나 성공류"""
    if not checks:
        return False
    for c in checks:
        concl = (c.get("conclusion") or c.get("state") or "").upper()
        if concl not in OK_CONCLUSIONS:
            return False
    return True


def gate_passed(head, gate_dir):
    """로컬 검사기 통과 기록. 같은 커밋 기록 중 하나라도 실패 단계 없이 끝났으면 통과"""
    for p in glob.glob(os.path.join(gate_dir, f"{head}.*.json")):
        if p.endswith(".last.json"):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        steps = d.get("steps") or []
        if d.get("head") == head and steps and not d.get("tree_dirty") and all(s.get("status") != "fail" for s in steps):
            return True
    return False


def pr_info(repo, num):
    p = subprocess.run(["gh", "pr", "view", str(num), "-R", repo, "--json", "files,statusCheckRollup,headRefOid,isDraft,state"],
                       capture_output=True, text=True, timeout=GH_TIMEOUT)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)


def why_not(repo, num, info=None, gate_dir=None):
    """자동 통과가 안 되는 이유. 통과면 ''"""
    path = rules_path()
    if not path:
        return "화면·위험 판정 규칙(board/size_rules.tsv) 없음"
    try:
        info = info if info is not None else pr_info(repo, num)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        info = None
    if not info:
        return "PR 정보 조회 실패"
    if info.get("state") != "OPEN" or not info.get("isDraft"):
        return "열린 draft PR 아님"
    names = [f.get("path") or "" for f in info.get("files") or []]
    if not names:
        return "바뀐 파일 없음"
    hit = blocked_files(names, load_rules(path))
    if hit:
        return f"화면·데이터·위험 파일 변경: {', '.join(hit[:3])}"
    gate_dir = gate_dir or os.environ.get("LG_STORE") or os.path.expanduser("~/.config/lrm-hubs/local-gate")
    if not (ci_passed(info.get("statusCheckRollup") or []) or gate_passed(info.get("headRefOid") or "", gate_dir)):
        return "머리 커밋의 CI·로컬 검사기 통과 기록 없음"
    return ""


def ok(repo, num):
    return why_not(repo, num) == ""
