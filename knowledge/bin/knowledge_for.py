#!/usr/bin/env python3
"""작업판 카드에 맞는 지식 파일 경로 목록 출력. 본문은 싣지 않는다(토큰 절약).

카드 label(stage·size·file·project)을 knowledge/card-map.tsv 로 주제에 잇고, 주제는 topics.tsv 로 파일에 잇는다.
repo: label 이 있으면 그 저장소의 메모리 분류 색인(generated/memory-<이름>.md)이 있을 때 함께 싣는다.

사용:
  knowledge-for <카드 id>                 작업판(BOARD_DIR, 기본 ~/orca/board)에서 label 조회
  knowledge-for --labels stage:build,file:Assets/Game/Foo   label 직접 지정(작업판 없이)
  --json  {"topics":[...], "paths":[...]} 한 줄
종료 코드: 0 정상, 2 인자 오류, 3 카드 조회 실패
"""
import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
KDIR = os.path.dirname(HERE)
CFG_HOME = os.path.expanduser("~/.claude/knowledge")  # 설치 위치. 출력 경로는 이 기준이라 어느 작업 공간에서도 같음


def read_tsv(path, cols):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                rows.append((line.rstrip("\n").split("\t") + [""] * cols)[:cols])
    return rows


def card_labels(card):
    bd = os.environ.get("BOARD_BD") or shutil.which("bd") or "bd"
    cwd = os.environ.get("BOARD_DIR") or os.path.expanduser("~/orca/board")
    try:
        p = subprocess.run([bd, "show", card, "--json"], cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LookupError(f"bd 실행 실패({type(e).__name__}) — bd 설치·BOARD_DIR 확인")
    if p.returncode != 0:
        raise LookupError(f"카드 {card} 조회 실패: {(p.stderr or p.stdout).strip()[:200]} — 카드 id·BOARD_DIR 확인")
    data = json.loads(p.stdout or "null")
    if isinstance(data, list):
        data = data[0] if data else {}
    return list((data or {}).get("labels") or [])


def match_topics(labels, rules):
    vals = {}
    for lb in labels:
        k, _, v = lb.partition(":")
        vals.setdefault(k, []).append(v)
    out = []
    for kind, pat, topics in rules:
        if kind == "always":
            hit = True
        elif kind == "file":
            hit = any(v.lower().startswith(pat.lower()) for v in vals.get("file", []))
        else:
            hit = any(fnmatch.fnmatch(v.lower(), pat.lower()) for v in vals.get(kind, []))
        if hit:
            out += [t for t in topics.split(",") if t and t not in out]
    return out


def resolve(topics, labels, home):
    table = {r[0]: [x for x in r[1].split(",") if x] for r in read_tsv(os.path.join(KDIR, "topics.tsv"), 2)}
    paths = [os.path.join(home, "README.md")]
    for t in topics:
        paths += [os.path.join(home, f) for f in table.get(t, []) if os.path.join(home, f) not in paths]
    for lb in labels:
        if lb.startswith("repo:"):
            idx = f"generated/memory-{os.path.basename(lb[5:].rstrip('/'))}.md"
            if os.path.exists(os.path.join(KDIR, idx)) and os.path.join(home, idx) not in paths:
                paths.append(os.path.join(home, idx))
            break  # 첫 repo: 가 메인 체크아웃(작업 공간 repo: 는 뒤에 옴)
    unknown = [t for t in topics if t not in table]
    return paths, unknown


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("card", nargs="?")
    ap.add_argument("--labels", help="쉼표로 구분한 label. 지정하면 작업판을 보지 않음")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.card and a.labels is None:
        print("카드 id 또는 --labels 필요 — 예: knowledge-for lrm-9xgi.56", file=sys.stderr)
        return 2
    try:
        labels = [x for x in a.labels.split(",") if x] if a.labels is not None else card_labels(a.card)
    except LookupError as e:
        print(e, file=sys.stderr)
        return 3
    home = os.environ.get("KNOWLEDGE_HOME") or (CFG_HOME if os.path.isdir(CFG_HOME) else KDIR)
    topics = match_topics(labels, read_tsv(os.path.join(KDIR, "card-map.tsv"), 3))
    paths, unknown = resolve(topics, labels, home)
    for t in unknown:
        print(f"⚠️ card-map.tsv 의 주제 '{t}' 가 topics.tsv 에 없음", file=sys.stderr)
    if a.json:
        print(json.dumps({"topics": topics, "paths": paths}, ensure_ascii=False))
    else:
        print("\n".join(paths))
    return 0


if __name__ == "__main__":
    sys.exit(main())
