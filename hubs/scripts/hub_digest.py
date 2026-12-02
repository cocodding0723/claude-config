#!/usr/bin/env python3
"""허브 상태 확인 묶음: 작업자 메시지·받은 편지함·작업판 카드·PR 상태를 한 번에 조회해 바뀐 것만 요약 JSON 으로 출력.

왜: 코디네이터가 orca orchestration check·bd show/comments·board-stage·gh pr view 를 따로 수백 번 반복함(12-02 측정:
허브 상위 세션 Bash 250~1,035회, 매 호출이 누적 대화 전체를 다시 읽음). 1회 호출 + 변화 없으면 한 줄로 호출 수·출력 크기를 줄임.
변화 판정: 섹션별 요약을 상태 파일(직전 결과)과 비교. 메시지·편지함은 읽으면 소비되는 대기열이라 있으면 항상 출력.
출력 상한: 약 4KB. 넘으면 목록을 자르고 "truncated" 표시(전부는 --full).

사용: hub_digest.py [--run R --terminal T] [--epic ID] [--pr N [--repo O/R]] [--box BOX] [--key K] [--full] [--peek]
예:   hub_digest.py --run run_1c37 --terminal term_4414 --epic lrm-bovs --pr 1366 --repo Basakansoft/LoveRevolutionMaker --box feat-x
      hub_digest.py --epic lrm-bovs --full      # 바뀐 것과 관계없이 전부
출력: 바뀐 섹션만 담은 JSON 한 줄 · 없으면 'unchanged HH:MM:SS' 한 줄
섹션: msgs(작업자 메시지) inbox(받은 편지함) stage(기능 단계) cards(하위 카드 상태) comments(카드 댓글 수·최근 1건) pr(PR 상태·검사 요약) errors(조회 실패)
환경: LRM_DIGEST_DIR 상태 파일 폴더(기본 ~/.config/lrm-hubs/digest) · LRM_DIGEST_ORCA/BD/GH 명령 · LRM_DIGEST_INBOX main_inbox.py 경로
      LRM_DIGEST_BOARD_DIR 작업판 폴더(기본 ~/orca/board)
종료 코드: 0 성공(일부 조회 실패는 errors 섹션), 2 인자 오류
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
OUT_MAX = 4000  # 바이트. 이보다 크면 목록을 자름
TEXT_MAX = 200  # 메시지·댓글 한 건 글자 수
LIST_MAX = 12  # 목록 섹션 항목 수
TIMEOUT = 20
QUEUES = ("msgs", "inbox")  # 소비형: 비교 없이 있으면 출력


def env_cmd(name: str, default: str) -> list:
    return (os.environ.get(name) or default).split()


def run(cmd: list, cwd=None) -> tuple:
    """(성공 여부, 출력 또는 오류 요약)"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as err:
        return False, f"{cmd[0]}: {err}"[:TEXT_MAX]
    if r.returncode != 0:
        return False, f"{' '.join(cmd[:3])}: {(r.stderr or r.stdout).strip()[:TEXT_MAX]}"
    return True, r.stdout


def load_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        # 경고 줄이 섞인 출력 대비: 첫 [ 또는 { 부터
        m = re.search(r"[\[{]", text)
        return json.loads(text[m.start():]) if m else None


def clip(s, n=TEXT_MAX) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def msgs(a, errs) -> list:
    cmd = env_cmd("LRM_DIGEST_ORCA", "orca") + ["orchestration", "check", "--run", a.run, "--terminal", a.terminal, "--json"]
    if a.peek:
        cmd.append("--peek")
    ok, out = run(cmd)
    if not ok:
        errs.append(out)
        return []
    data = load_json(out) or {}
    rows = data if isinstance(data, list) else data.get("messages") or data.get("rows") or data.get("result", {}).get("messages") or []
    res = []
    for m in rows if isinstance(rows, list) else []:
        if not isinstance(m, dict):
            continue
        res.append({k: v for k, v in {
            "from": m.get("from") or m.get("sender") or m.get("from_handle"),
            "type": m.get("type"),
            "text": clip(m.get("body") or m.get("text") or m.get("content") or m.get("subject")),
        }.items() if v})
    return res


def inbox(a, errs) -> list:
    path = os.environ.get("LRM_DIGEST_INBOX") or os.path.join(HERE, "main_inbox.py")
    cmd = [sys.executable, path, "read", "--since-offset", "--box", a.box, "--json"] + (["--peek"] if a.peek else [])
    ok, out = run(cmd)
    if not ok:
        errs.append(out)
        return []
    res = []
    for ln in out.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        res.append(clip(d.get("text") or d.get("body") or d) if isinstance(d, dict) else clip(d))
    return res


def board(a, errs) -> dict:
    bdir = os.path.expanduser(os.environ.get("LRM_DIGEST_BOARD_DIR") or "~/orca/board")
    bd = env_cmd("LRM_DIGEST_BD", "bd")
    res = {}
    ok, out = run([os.path.join(bdir, "bin", "board-stage"), a.epic], cwd=bdir)
    if ok:
        res["stage"] = [clip(x, 80) for x in out.splitlines() if x.strip()][:4]
    else:
        errs.append(out)
    ok, out = run(bd + ["list", "--parent", a.epic, "--json", "--brief", "--all"], cwd=bdir)
    if ok:
        rows = load_json(out) or []
        res["cards"] = [{"id": r.get("id"), "status": r.get("status"), "who": r.get("assignee") or "",
                         "title": clip(r.get("title"), 50)} for r in rows if isinstance(r, dict)]
    else:
        errs.append(out)
    ok, out = run(bd + ["comments", a.epic, "--json"], cwd=bdir)
    if ok:
        rows = load_json(out) or []
        last = rows[-1] if rows else {}
        res["comments"] = {"count": len(rows), "last": clip(f"{last.get('author', '')}: {last.get('text', '')}") if last else ""}
    else:
        errs.append(out)
    return res


def pr(a, errs) -> dict:
    cmd = env_cmd("LRM_DIGEST_GH", "gh") + ["pr", "view", str(a.pr), "--json",
                                            "state,isDraft,mergeStateStatus,reviewDecision,headRefOid,statusCheckRollup"]
    if a.repo:
        cmd += ["--repo", a.repo]
    ok, out = run(cmd)
    if not ok:
        errs.append(out)
        return {}
    d = load_json(out) or {}
    checks = {}
    failed = []
    for c in d.get("statusCheckRollup") or []:
        st = (c.get("conclusion") or c.get("state") or c.get("status") or "?").lower()
        checks[st] = checks.get(st, 0) + 1
        if st in ("failure", "error", "cancelled", "timed_out"):
            failed.append(c.get("name") or c.get("context") or "?")
    return {"state": d.get("state"), "draft": d.get("isDraft"), "merge": d.get("mergeStateStatus"),
            "review": d.get("reviewDecision") or "", "head": (d.get("headRefOid") or "")[:9],
            "checks": checks, "failed": failed[:LIST_MAX]}


def state_path(a) -> str:
    key = a.key or hashlib.sha1(json.dumps([a.run, a.terminal, a.epic, a.pr, a.repo, a.box]).encode()).hexdigest()[:12]
    base = os.path.expanduser(os.environ.get("LRM_DIGEST_DIR") or "~/.config/lrm-hubs/digest")
    return os.path.join(base, re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json")


def read_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_state(path: str, cur: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False)
    os.replace(tmp, path)


def shrink(out: dict) -> dict:
    """OUT_MAX 이하가 될 때까지 긴 목록을 반씩 자름"""
    while len(json.dumps(out, ensure_ascii=False).encode()) > OUT_MAX:
        lists = [(k, v) for k, v in out.items() if isinstance(v, list) and len(v) > 1]
        if not lists:
            break
        k, v = max(lists, key=lambda kv: len(json.dumps(kv[1], ensure_ascii=False)))
        out[k] = v[: len(v) // 2]
        out["truncated"] = "목록 일부 생략 — 전부는 --full 또는 개별 명령"
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hub_digest.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="허브 상태 확인 묶음(바뀐 것만)", epilog=__doc__)
    p.add_argument("--run", help="Orca Run id(--terminal 과 함께: 작업자 메시지 확인, 읽은 것은 처리됨으로 표시)")
    p.add_argument("--terminal", help="이 허브의 Orca 터미널 핸들")
    p.add_argument("--epic", help="작업판 기능 카드 id(단계·하위 카드·댓글)")
    p.add_argument("--pr", type=int, help="PR 번호")
    p.add_argument("--repo", help="PR 저장소 owner/name(생략 시 현재 폴더 저장소)")
    p.add_argument("--box", help="main_inbox 받은 편지함 이름")
    p.add_argument("--key", help="상태 파일 이름(기본: 인자 해시)")
    p.add_argument("--full", action="store_true", help="바뀐 것과 관계없이 전부 출력(상한 없음)")
    p.add_argument("--peek", action="store_true", help="메시지·편지함을 읽음 처리하지 않고 상태 파일도 갱신하지 않음")
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if bool(a.run) != bool(a.terminal):
        print("오류: --run 과 --terminal 은 함께 줌", file=sys.stderr)
        return 2
    if not (a.run or a.epic or a.pr or a.box):
        print("오류: 볼 대상 없음 — --run/--terminal·--epic·--pr·--box 중 하나 이상", file=sys.stderr)
        return 2
    errs, cur = [], {}
    if a.run:
        cur["msgs"] = msgs(a, errs)
    if a.box:
        cur["inbox"] = inbox(a, errs)
    if a.epic:
        cur.update(board(a, errs))
    if a.pr:
        cur["pr"] = pr(a, errs)
    path = state_path(a)
    prev = read_state(path)
    if a.full:
        out = dict(cur)
    else:
        out = {k: v for k, v in cur.items() if (v if k in QUEUES else prev.get(k) != v)}
    if errs:
        out["errors"] = errs
    if not a.peek:
        write_state(path, {k: v for k, v in cur.items() if k not in QUEUES})
    if not out:
        print(f"unchanged {time.strftime('%H:%M:%S')}")
        return 0
    out["at"] = time.strftime("%H:%M:%S")
    print(json.dumps(out if a.full else shrink(out), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
