#!/usr/bin/env python3
"""폴링·문맥 지표: 우편 확인·PR 보기·sleep 호출 수(세션 종류별)와 기능 코디네이터 문맥·압축 수. poll-guard(12-09) 전후 비교용.
중복 제거: Claude 프로필 폴더 여러 개가 같은 ~/.claude/projects 를 가리키므로 실제 경로(realpath)로 한 번만 읽고,
같은 세션 id(파일 이름)는 한 번만 셈. 서브에이전트(subagents/)는 부모 세션 종류로 셈.
세는 단위: Bash 도구 호출 1번(한 명령에 여러 개가 있어도 종류별 1). 기간은 줄의 timestamp(UTC) 기준.
사용: poll.py --since YYYY-MM-DD --until YYYY-MM-DD [--root 경로 ...] [--json]
예:   python3 tools/metrics/poll.py --since 2026-11-24 --until 2026-12-08
종료 코드: 0 성공, 2 인자 오류"""
import argparse
import collections
import datetime as D
import glob
import json
import os
import re
import sys

PAT = {
    "mail": re.compile(r"\borca\s+orchestration\s+(?:check|inbox)\b|hub_wait"),
    "pr": re.compile(r"\bgh\s+pr\s+(?:view|checks|status)\b"),
    "sleep": re.compile(r"(?:^|[;&|(\s])sleep\s+\d"),
}


def kind(folder):
    """폴더 이름으로 세션 종류. coord-feat = 기능 코디네이터, coord-*-hub = 허브, orca-bots = 봇, 나머지 작업자"""
    f = folder.lower()
    if "coord-feat" in f:
        return "feat"
    if "coord-" in f and "hub" in f:
        return "hub"
    if "orca-bots" in f:
        return "bot"
    return "worker"


def files(roots):
    """(실제 경로, 세션 종류, 세션 id) — 같은 실제 경로·세션 id 는 한 번"""
    seen_path, seen_sid = set(), set()
    for root in roots:
        for f in glob.glob(os.path.join(root, "*", "*.jsonl")) + glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl")):
            real = os.path.realpath(f)
            rel = os.path.relpath(f, root).split(os.sep)
            sid = os.path.splitext(rel[-1])[0]
            if real in seen_path or sid in seen_sid:
                continue
            seen_path.add(real)
            seen_sid.add(sid)
            yield real, kind(rel[0]), sid


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True)
    ap.add_argument("--root", action="append", help="transcript 폴더(기본 ~/.claude/projects + Orca 프로필 projects)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        lo = D.datetime.fromisoformat(a.since).isoformat()
        hi = (D.datetime.fromisoformat(a.until) + D.timedelta(days=1)).isoformat()
    except ValueError:
        print("오류: 날짜는 YYYY-MM-DD", file=sys.stderr)
        return 2
    roots = a.root or [os.path.expanduser("~/.claude/projects")] + glob.glob(
        os.path.expanduser("~/Library/Application Support/orca/claude-profiles/*/home/projects"))
    calls = collections.Counter()
    feat = {"sessions": 0, "calls": 0, "ctx": 0, "compacts": 0, "compacted_sessions": 0}
    for path, k, _ in files(roots):
        n = ctx = cmp_ = 0
        try:
            fh = open(path, errors="ignore")
        except OSError:
            continue
        with fh:
            for line in fh:
                m = re.search(r'"timestamp"\s*:\s*"([^"]+)"', line)
                if not m or not (lo <= m.group(1)[:19] < hi):
                    continue
                if k == "feat":
                    if '"compact_boundary"' in line:
                        cmp_ += 1
                    if '"usage"' in line and '"assistant"' in line:
                        try:
                            u = json.loads(line)["message"]["usage"]
                        except (ValueError, KeyError, TypeError):
                            u = None
                        if u:
                            n += 1
                            ctx += u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                if '"Bash"' not in line:
                    continue
                try:
                    c = (json.loads(line).get("message") or {}).get("content")
                except ValueError:
                    continue
                for b in c if isinstance(c, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash":
                        cmd = (b.get("input") or {}).get("command") or ""
                        for name, p in PAT.items():
                            if p.search(cmd):
                                calls[(name, k)] += 1
        if k == "feat" and n:
            feat["sessions"] += 1
            feat["calls"] += n
            feat["ctx"] += ctx
            feat["compacts"] += cmp_
            feat["compacted_sessions"] += cmp_ > 0
    out = {"since": a.since, "until": a.until,
           "calls": {name: {"total": sum(v for (x, _), v in calls.items() if x == name),
                            **{k: v for (x, k), v in calls.items() if x == name}} for name in PAT},
           "feat_coord": {**{k: v for k, v in feat.items() if k != "ctx"},
                          "avg_ctx_per_call": feat["ctx"] // max(feat["calls"], 1)}}
    if a.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        for name, v in out["calls"].items():
            print(f"{name}: " + " · ".join(f"{k} {n:,}" for k, n in v.items()))
        f = out["feat_coord"]
        print(f"기능 코디네이터: 세션 {f['sessions']:,} · 호출 {f['calls']:,} · 호출당 평균 문맥 {f['avg_ctx_per_call']:,} · "
              f"압축 {f['compacts']:,} · 압축된 세션 {f['compacted_sessions']:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
