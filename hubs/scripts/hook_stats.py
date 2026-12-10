#!/usr/bin/env python3
"""보호 훅 거부 집계: 최근 N일 세션 기록에서 훅이 거부한 도구 호출을 사유별로 셈.

왜: 훅이 일을 얼마나 막는지 숫자 없이는 풀 훅과 둘 훅을 가릴 수 없음. 거부는 많은데 막은 사고가 없는 사유를 주 1회 보고 좁힘(사용자 11-20).
세는 것: 도구 결과가 오류이고 본문이 'PreToolUse:<도구> hook error:' 로 시작하는 줄(훅 거부가 모델에게 돌아간 꼴). 사유는 첫 구절로 묶음.
묶는 키: 사유 코드(예: [find-wide]). 코드 없는 거부는 첫 구절.
세지 않는 것: 확인 창(ask)을 띄운 경우·훅 실행 시간. 세션 기록에 남지 않아 여기서는 알 수 없음.
읽기 전용: 세션 기록·장부를 고치지 않음. --report 일 때만 hub_report.py 로 보고 1건을 outbox 에 추가(전송은 report_sender).

사용: hook_stats.py [--days 7] [--top 8] [--json] [--report [--dry-run]]
예:   hook_stats.py --days 7
      hook_stats.py --days 30 --json | jq '.reasons[:5]'
      hook_stats.py --report --dry-run     # 보고 양식 검사까지만
환경: LRM_TRANSCRIPT_DIRS 세션 기록 폴더들(':' 구분, 기본 ~/.claude/projects 와 Orca 프로필) · LRM_HOOK_STATS_NOW 현재 시각 epoch 초(시험용)
      LRM_HUB_REPORT hub_report.py 경로(시험용)
종료 코드: 0 성공(거부 0건 포함), 1 세션 기록 폴더를 하나도 못 읽음·보고 기록 실패, 2 인자 오류
"""
import argparse
import json
import os
import re
import subprocess
import sys
import shlex
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "claude", "hooks", "lib"))
from prompt_approval import ORCA_NOTE  # noqa: E402  Orca 알림·전달 글 거르기 재사용

DENY_RE = re.compile(r"PreToolUse:(\w+) hook (?:blocking )?error[^:]*:\s*(.+)", re.S)
REASON_CUT = re.compile(r"\s+—\s+|[(:\n]")  # 사유의 첫 구절까지만(뒤는 경로·번호처럼 건마다 다른 값)
REASON_MAX = 40
CODE_RE = re.compile(r"\[([a-z0-9-]+)\] ")  # deny_hint.py 의 사유 코드
DEFAULT_DIRS = ("~/.claude/projects", "~/Library/Application Support/orca/claude-profiles")
BIG_BYTES = 20480  # big-output.sh 와 같은 기준
# 승인 지표(12-10 항목 522): 승인 훅을 걷은 뒤 막지 않고 셈
QUOTE_MARK = "승인 인용"  # pr_guard.MERGE_NOTE 와 같은 머리말
WAIT_MARK = "진행 중"  # dev_merge.WAIT: 기다리면 풀리는 거부
AGENT_TEXT = re.compile(r"orca_session_id:|=== TASK ===|<task-notification>|<teammate-message")  # 하위 지시문·에이전트 메일·작업 알림
VALUE_FLAGS = {"-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file", "--match-head-commit", "-A", "--author-email"}
OWNER_OK = re.compile(r"병합|머지|merge|ready|레디|ㄱㄱ|진행|올려", re.I)  # 사람 말에 ready·병합 승인 낱말
REPORT_HUB, REPORT_TASK, REPORT_KIND = "main", "없음", "info"
HUB_REPORT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "hub_report.py")


def now_ts() -> float:
    return float(os.environ.get("LRM_HOOK_STATS_NOW") or time.time())


def transcript_dirs() -> list:
    raw = os.environ.get("LRM_TRANSCRIPT_DIRS")
    return [d for d in raw.split(":") if d] if raw else [os.path.expanduser(d) for d in DEFAULT_DIRS]


def transcripts(dirs: list, since: float) -> list:
    """since 뒤에 바뀐 세션 기록(.jsonl). 링크로 겹친 폴더는 실제 경로로 한 번만"""
    out = set()
    for top in dirs:
        for dp, _, names in os.walk(top):
            for n in names:
                if not n.endswith(".jsonl"):
                    continue
                p = os.path.join(dp, n)
                try:
                    if os.path.getmtime(p) >= since:
                        out.add(os.path.realpath(p))
                except OSError:
                    pass
    return sorted(out)


def reason_key(text: str) -> str:
    """사유 코드([코드], deny-hint.sh 가 붙임)가 있으면 코드로, 없으면 첫 구절로 묶음"""
    m = CODE_RE.match(text.strip())
    if m:
        return m.group(1)
    head = REASON_CUT.split(text.strip(), 1)[0].strip()
    return re.sub(r"\d+", "N", head)[:REASON_MAX] or "(사유 없음)"


def result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, list):
        return " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
    return str(c or "")


def scan(path: str, since: float) -> tuple:
    """(도구 호출 수, [(사유, 도구, 원문 앞부분)], 20KB 넘는 결과 수). 줄 시각이 since 전이면 건너뜀(시각 없는 줄은 셈)"""
    calls, denies, big = 0, [], 0
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return 0, [], 0
    with f:
        for ln in f:
            if '"tool_use"' not in ln and "hook" not in ln and len(ln) <= BIG_BYTES:
                continue
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            content = (d.get("message") or {}).get("content") if isinstance(d, dict) else None
            if not isinstance(content, list) or not recent(d.get("timestamp"), since):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    calls += 1
                elif b.get("type") == "tool_result":
                    text = result_text(b)
                    big += len(text.encode()) > BIG_BYTES
                    m = DENY_RE.match(text.strip()) if b.get("is_error") else None
                    if m:
                        denies.append((reason_key(m.group(2)), m.group(1), " ".join(m.group(2).split())[:160]))
    return calls, denies, big


def human_text(d: dict) -> str:
    """사람이 친 말. 도구 결과·서브에이전트·Orca 알림·에이전트 메일·하위 지시문은 ''"""
    origin = d.get("origin") if isinstance(d.get("origin"), dict) else {}
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta") or (origin and origin.get("kind") != "human"):
        return ""
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        c = " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict))
    if not isinstance(c, str) or ORCA_NOTE.match(c) or AGENT_TEXT.search(c):
        return ""
    return c


def pr_cmd(cmd: str):
    """gh pr merge|ready 명령 → (종류, 번호, 저장소). 아니면 None. -R 값 속 숫자를 번호로 잡지 않음"""
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    for i, t in enumerate(toks):
        if os.path.basename(t) != "gh":
            continue
        rest, pos, repo, k = toks[i + 1:], [], "", 0
        while k < len(rest) and rest[k] not in ("&&", "||", ";", "|"):
            t2 = rest[k]
            if t2 in ("-R", "--repo") and k + 1 < len(rest):
                repo, k = rest[k + 1], k + 2
                continue
            if t2.startswith("--repo="):
                repo = t2.split("=", 1)[1]
            elif t2 in VALUE_FLAGS:
                k += 1
            elif not t2.startswith("-"):
                pos.append(t2)
            k += 1
        if pos[:1] == ["pr"] and len(pos) > 1 and pos[1] in ("merge", "ready"):
            m = re.match(r"^https?://[^/]+/([\w.-]+/[\w.-]+)/pull/(\d+)", pos[2]) if len(pos) > 2 else None
            if m:
                return pos[1], m.group(2), m.group(1)
            num = pos[2].lstrip("#") if len(pos) > 2 else ""
            return pos[1], num if num.isdigit() else "?", repo
    return None


def quoted(repo: str, num: str, cwd: str) -> bool:
    """병합된 PR 댓글에 '승인 인용' 이 있는지 gh 로 조회. 번호를 모르거나 조회 실패면 False(인용 없음으로 셈)"""
    if not num.isdigit():
        return False
    args = ["gh", "pr", "view", num, "--json", "comments"] + (["-R", repo] if repo else [])
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=20, cwd=cwd if cwd and os.path.isdir(cwd) else None)
        comments = json.loads(p.stdout).get("comments") or [] if p.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return any(QUOTE_MARK in str(c.get("body") or "") for c in comments)


def approval_scan(path: str, since: float) -> tuple:
    """(승인 뒤 거부 중 기다리면 풀림, 기다려도 안 풀림, [병합한 (저장소, 번호, cwd)]).
    승인 뒤 거부 = 사람이 ready·병합 낱말을 말한 뒤 같은 세션의 gh pr merge·ready 가 훅에 거부된 수.
    기다리면 풀림 = 거부 글에 '진행 중'(검사·AI 리뷰·병합 상태 계산). 목표 0 은 기다려도 안 풀림 쪽"""
    said, cmds, wait, stuck, merged = False, {}, 0, 0, []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return 0, 0, []
    with f:
        for ln in f:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(d, dict) or not recent(d.get("timestamp"), since):
                continue
            if OWNER_OK.search(human_text(d)):
                said = True
            for b in (d.get("message") or {}).get("content") or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    p = pr_cmd(str((b.get("input") or {}).get("command") or ""))
                    if p:
                        cmds[b.get("id")] = (*p, said, d.get("cwd") or "")
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in cmds:
                    kind, num, repo, ok, cwd = cmds.pop(b.get("tool_use_id"))
                    text = result_text(b).strip()
                    if b.get("is_error") and DENY_RE.match(text):
                        if ok and WAIT_MARK in text:
                            wait += 1
                        elif ok:
                            stuck += 1
                    elif not b.get("is_error") and kind == "merge":
                        merged.append((repo, num, cwd))
    return wait, stuck, merged


def recent(stamp, since: float) -> bool:
    if not isinstance(stamp, str):
        return True
    try:
        import datetime
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() >= since
    except ValueError:
        return True


def collect(days: int) -> dict:
    since = now_ts() - days * 86400
    dirs = [d for d in transcript_dirs() if os.path.isdir(d)]
    if not dirs:
        raise OSError("세션 기록 폴더 없음 — LRM_TRANSCRIPT_DIRS 또는 ~/.claude/projects 확인")
    calls, by, sessions, big = 0, {}, 0, 0
    wait = stuck = 0
    merged = {}  # (저장소, 번호) → cwd. 같은 PR 을 여러 세션이 세지 않게
    files = transcripts(dirs, since)
    for p in files:
        w, k, m = approval_scan(p, since)
        wait, stuck = wait + w, stuck + k
        merged.update({(r, n): c for r, n, c in m})
        c, denies, b = scan(p, since)
        calls += c
        big += b
        sessions += bool(denies)
        for key, tool, sample in denies:
            row = by.setdefault(key, {"reason": key, "coded": bool(CODE_RE.match(sample)), "count": 0, "tools": set(), "sample": sample})
            row["count"] += 1
            row["tools"].add(tool)
    reasons = sorted(({**r, "tools": sorted(r["tools"])} for r in by.values()), key=lambda r: (-r["count"], r["reason"]))
    total = sum(r["count"] for r in reasons)
    return {"days": days, "files": len(files), "calls": calls, "denies": total, "sessions_with_deny": sessions,
            "rate_pct": round(100 * total / calls, 2) if calls else 0.0, "big_outputs": big, "reasons": reasons,
            "denied_after_approval": stuck, "denied_after_approval_wait": wait,
            "merges": len(merged), "unquoted_merges": sum(1 for (r, n), c in merged.items() if not quoted(r, n, c))}


def text_report(res: dict, top: int) -> str:
    lines = [f"훅 거부 집계(최근 {res['days']}일): 도구 호출 {res['calls']}번 중 거부 {res['denies']}번({res['rate_pct']}%) · 거부 있는 세션 {res['sessions_with_deny']}개 · 세션 기록 {res['files']}개"]
    for r in res["reasons"][:top]:
        lines.append(f"  {r['count']:>4}  {r['reason']}  [{'·'.join(r['tools'])}]")
    if len(res["reasons"]) > top:
        lines.append(f"  … 사유 {len(res['reasons']) - top}개 더(--top 으로 늘림)")
    lines.append(f"20KB 넘는 도구 결과: {res['big_outputs']}번(주간 비교용, 줄이기 안내는 big-output.sh 훅)")
    lines.append(f"승인 뒤 거부: 기다려도 안 풀림 {res['denied_after_approval']}번(목표 0) · 기다리면 풀림 {res['denied_after_approval_wait']}번 · 인용 없는 병합: {res['unquoted_merges']}/{res['merges']}번")
    lines.append("확인 창(ask)과 훅 실행 시간은 세션 기록에 없어 세지 않음")
    return "\n".join(lines)


def slack_text(res: dict) -> str:
    """보고 본문. hub_report 양식(3줄, 한 줄에 사실 하나)에 맞춰 가장 많은 사유 하나만 싣고 나머지는 명령으로 안내"""
    first = res["reasons"][0] if res["reasons"] else None
    most = f"{first['reason']} {first['count']}번" if first else "없음"
    return (f"훅 거부 주간 집계: 최근 {res['days']}일 도구 호출 {res['calls']}번 중 {res['denies']}번 거부({res['rate_pct']}%)\n"
            f"- 가장 많은 사유: {most}, 20KB 넘는 도구 결과 {res['big_outputs']}번, 승인 뒤 막힘 {res['denied_after_approval']}번(목표 0), 인용 없는 병합 {res['unquoted_merges']}/{res['merges']}번\n- 볼 것: `hook_stats.py --days {res['days']}` 의 사유별 목록에서 막은 사고가 없는 훅을 좁힘")


def report(res: dict, dry: bool) -> int:
    cmd = [sys.executable, os.environ.get("LRM_HUB_REPORT") or HUB_REPORT, "add", "--hub", REPORT_HUB, "--task", REPORT_TASK,
           "--kind", REPORT_KIND, "--auto", "--text", slack_text(res)] + (["--dry-run"] if dry else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        print(f"오류: 보고 기록 실패({err}) — hub_report.py 위치·LRM_HUB_REPORT 확인", file=sys.stderr)
        return 1
    if r.returncode != 0:
        print(f"오류: 보고 기록 실패 — {(r.stderr or r.stdout).strip()[:300]}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hook_stats.py", formatter_class=argparse.RawDescriptionHelpFormatter, description="보호 훅 거부 집계(읽기 전용)", epilog=__doc__)
    p.add_argument("--days", type=int, default=7, help="볼 기간(일, 기본 7)")
    p.add_argument("--top", type=int, default=8, help="글 출력에 보일 사유 수(기본 8)")
    p.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력(사유 전부)")
    p.add_argument("--report", action="store_true", help="요약 1건을 hub_report.py 로 outbox 에 추가(주간 예약 실행용)")
    p.add_argument("--dry-run", action="store_true", help="--report 와 함께: 보고 양식 검사까지만 하고 기록하지 않음")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.days < 1 or args.top < 1:
        print("오류: --days·--top 은 1 이상", file=sys.stderr)
        return 2
    try:
        res = collect(args.days)
    except OSError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False) if args.json else text_report(res, args.top))
    return report(res, args.dry_run) if args.report else 0


if __name__ == "__main__":
    sys.exit(main())
