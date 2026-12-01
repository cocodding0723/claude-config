#!/usr/bin/env python3
"""병합 대기 PR 을 결정 카드 한 장으로 묶어 승인받고, 승인된 묶음만 병합(사용자 12-01 "승인 병목").

사용:
  merge_batch.py ask [--dry-run]   병합할 수 있는 내 PR 을 모아 #orca-decide 에 카드 1장. 하루 여러 번 불러도 같은 묶음은 한 번만
  merge_batch.py ask --if-due        폴러용: 정한 시각(MERGE_BATCH_HOURS, 기본 10,17시)이 지난 뒤 그 시간대에 한 번만 묶음
  merge_batch.py run [--dry-run]   카드에 사용자가 1번('병합')을 누른 묶음을 병합. 폴러가 회차마다 부름
  merge_batch.py list              묶음 기록 목록(JSON)

대상 저장소: $LRM_HUB_DIR/merge-batch-repos.txt 에 한 줄에 하나(owner/name). 없으면 묶지 않음.
  회사 저장소처럼 리뷰어 승인이 필요한 곳은 넣지 않음: 저장소 보호 규칙이 막으면 병합 실패로 보고됨.
병합 조건(묶을 때·병합 직전 두 번 확인): 목록 저장소의 내가 연 PR, draft 아님, 충돌 없음, 변경 요청 리뷰 없음, CI 실패 없음.
승인은 묶을 때의 머리 커밋에 묶임: 병합 직전에 머리가 바뀌었으면 그 PR 은 건너뛰고 다음 묶음으로 넘김.
병합은 이 스크립트(launchd 폴러 프로세스)가 하고, Claude 세션의 병합 거부 훅은 그대로 둠: 사용자 버튼 답만이 병합을 연다.
결정 답 판정은 작업판 board_flow.first_option_picked(최근 카드의 최근 사용자 답이 1번).
종료 코드: 0 정상, 1 조회·전송 실패, 2 인자 오류.
"""
import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
HUB_DIR = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
STORE = os.path.join(HUB_DIR, "merge-batch")
HEAD = "D-MRG"
MERGE_WORD = "병합"
OPTIONS = f"1={MERGE_WORD} => 아래 PR 을 모두 병합한다(머리 커밋이 바뀐 PR 은 건너뜀),2=보류 => 이번 묶음은 병합하지 않는다"
GH_TIMEOUT = 60
BAD_CHECKS = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED"}


def board_flow():
    for d in (os.path.join(HERE, "..", "..", "board", "lib"), os.path.join(os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board"), "lib")):
        if os.path.isfile(os.path.join(d, "board_flow.py")):
            sys.path.insert(0, d)
            import board_flow as bf
            return bf
    raise SystemExit("작업판 board_flow.py 없음 — install.sh 로 ~/orca/board 설치 확인")


def gh(*args):
    p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=GH_TIMEOUT)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1:] or ["gh 실패"])
    return p.stdout


def pr_state(repo, num):
    d = json.loads(gh("pr", "view", str(num), "-R", repo, "--json", "number,title,url,isDraft,state,mergeable,reviewDecision,headRefOid,baseRefName,statusCheckRollup"))
    return d


def mergeable_why(d):
    """병합 못 하는 이유. 되면 ''"""
    if d.get("state") != "OPEN":
        return "닫힘"
    if d.get("isDraft"):
        return "draft"
    if d.get("mergeable") != "MERGEABLE":
        return f"충돌·판정 전({d.get('mergeable')})"
    if d.get("reviewDecision") == "CHANGES_REQUESTED":
        return "변경 요청 리뷰"
    if any((c.get("conclusion") or c.get("state") or "").upper() in BAD_CHECKS for c in d.get("statusCheckRollup") or []):
        return "CI 실패"
    return ""


def allowed_repos():
    try:
        with open(os.path.join(HUB_DIR, "merge-batch-repos.txt"), encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    except OSError:
        return set()


def my_open_prs():
    repos = allowed_repos()
    if not repos:
        print(f"대상 저장소 목록 없음: {HUB_DIR}/merge-batch-repos.txt. 조치: owner/name 을 한 줄씩 적은 뒤 다시 실행", file=sys.stderr)
        raise SystemExit(2)
    rows = json.loads(gh("search", "prs", "--author=@me", "--state=open", "--draft=false", "--limit", "50", "--json", "repository,number"))
    return [(r["repository"]["nameWithOwner"], r["number"]) for r in rows if r["repository"]["nameWithOwner"] in repos]


def batch_path(did):
    return os.path.join(STORE, f"{did}.json")


def load(did):
    try:
        with open(batch_path(did), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(batch):
    os.makedirs(STORE, exist_ok=True)
    tmp = batch_path(batch["id"]) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(batch, f, ensure_ascii=False, indent=1)
    os.replace(tmp, batch_path(batch["id"]))


def batches():
    out = []
    for n in sorted(os.listdir(STORE)) if os.path.isdir(STORE) else []:
        if n.endswith(".json"):
            b = load(n[:-5])
            if b:
                out.append(b)
    return out


def queued_keys():
    """아직 끝나지 않은 묶음에 든 PR(저장소#번호@머리). 같은 PR 을 두 카드에 올리지 않음"""
    return {f"{p['repo']}#{p['num']}@{p['head']}" for b in batches() if not b.get("done") for p in b["prs"]}


def card_text(prs):
    lines = [f"병합 대기 PR {len(prs)}건 묶음 승인",
             "배경: 승인 대기가 작업 속도를 늦춰 병합 승인을 하루 1~2번 카드 한 장으로 모아 받음. 1번을 누르면 폴러가 바로 병합함",
             *[f"- {p['repo']} #{p['num']} {p['title']} ({p['head'][:7]})" for p in prs],
             "용어: 머리 커밋 — PR 의 가장 최근 커밋. 승인 뒤 바뀌면 그 PR 은 병합하지 않음"]
    return "\n".join(lines)


def report(kind, text, did="", dry=False):
    cmd = [sys.executable, os.path.join(HERE, "hub_report.py"), "add", "--hub", "merge-batch", "--task", "없음", "--kind", kind, "--text", text]
    if kind == "decide":
        cmd += ["--no-doc", "--options", OPTIONS, "--recommend", "1", "--decision-id", did]
    if dry:
        print(" ".join(cmd[2:]))
        return
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or p.stdout.strip())


def due_slot(now=None):
    """지금 묶을 시간대 이름. 아니면 ''. 같은 시간대는 기록 파일로 한 번만"""
    now = now or datetime.datetime.now()
    hours = sorted(int(h) for h in (os.environ.get("MERGE_BATCH_HOURS") or "10,17").split(",") if h.strip().isdigit())
    passed = [h for h in hours if now.hour >= h]
    if not passed:
        return ""
    slot = f"{now:%Y%m%d}-{passed[-1]:02d}"
    try:
        with open(os.path.join(STORE, "last-slot"), encoding="utf-8") as f:
            if f.read().strip() == slot:
                return ""
    except OSError:
        pass
    return slot


def mark_slot(slot):
    os.makedirs(STORE, exist_ok=True)
    with open(os.path.join(STORE, "last-slot"), "w", encoding="utf-8") as f:
        f.write(slot)


def ask(dry, if_due=False):
    slot = due_slot() if if_due else ""
    if if_due and not slot:
        return 0
    if slot and not dry:
        mark_slot(slot)  # 조회가 실패해도 이 시간대는 다시 묻지 않음(2분마다 실패 재시도로 gh 를 두드리지 않게)
    seen = queued_keys()
    prs = []
    for repo, num in my_open_prs():
        d = pr_state(repo, num)
        if mergeable_why(d) or f"{repo}#{num}@{d['headRefOid']}" in seen:
            continue
        prs.append({"repo": repo, "num": num, "title": d.get("title", "")[:60], "head": d["headRefOid"], "base": d.get("baseRefName", "")})
    if not prs:
        print("묶을 PR 없음")
        return 0
    day = datetime.date.today().strftime("%m%d")
    did = HEAD + day + hashlib.sha1(json.dumps(prs, sort_keys=True).encode()).hexdigest()[:6].upper()
    report("decide", card_text(prs), did, dry)
    if not dry:
        save({"id": did, "at": int(datetime.datetime.now().timestamp()), "prs": prs, "done": False})
    print(f"묶음 {did}: PR {len(prs)}건")
    return 0


def run(dry):
    bf = board_flow()
    rc = 0
    for b in batches():
        if b.get("done") or not bf.first_option_picked(HUB_DIR, b["id"], MERGE_WORD):
            continue
        lines = []
        for p in b["prs"]:
            if p.get("result"):
                continue
            try:
                d = pr_state(p["repo"], p["num"])
                why = mergeable_why(d) or ("머리 커밋 바뀜" if d["headRefOid"] != p["head"] else "")
                if why:
                    p["result"] = f"건너뜀: {why}"
                elif dry:
                    p["result"] = "병합 예정(dry-run)"
                else:
                    gh("pr", "merge", str(p["num"]), "-R", p["repo"], "--merge", "--match-head-commit", p["head"])
                    p["result"] = "병합"
            except (RuntimeError, subprocess.TimeoutExpired, ValueError) as err:
                p["result"] = f"실패: {err}"
                rc = 1
            lines.append(f"- {p['repo']} #{p['num']}: {p['result']}")
        b["done"] = all(p.get("result") for p in b["prs"])
        if not dry:
            save(b)
        if lines:
            report("info", f"병합 묶음 {b['id']} 결과\n" + "\n".join(lines), dry=dry)
            print("\n".join(lines))
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--dry-run", action="store_true")
        if name == "ask":
            sp.add_argument("--if-due", action="store_true")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            print(json.dumps(batches(), ensure_ascii=False, indent=1))
            return 0
        return ask(a.dry_run, a.if_due) if a.cmd == "ask" else run(a.dry_run)
    except (RuntimeError, subprocess.TimeoutExpired) as err:
        print(f"실패: {err}. 조치: gh auth status 확인 뒤 다시 실행", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
