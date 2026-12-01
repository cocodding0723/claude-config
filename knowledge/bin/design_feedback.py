#!/usr/bin/env python3
"""사용자 디자인 피드백 기록. 같은 지적(같은 key)이 2회 이상이면 원칙 후보로 표시.

기록 파일: knowledge/visual-design/feedback.tsv (시각·key·원문·대상·출처). 원문은 줄바꿈·탭만 공백으로 바꿔 그대로 둔다.
key 는 지적을 묶는 짧은 이름(예: 과함, 세련됨). 생략하면 원문을 공백·문장부호 없이 줄인 값.

사용:
  design-feedback add "<원문>" [--key 과함] [--target 메인 화면] [--source slack:<ts>] [--json]
  design-feedback list [--key 과함] [--json]
  design-feedback candidates [--json]     같은 key 2회 이상(원칙 후보)
종료 코드: 0 정상, 2 인자 오류
자동 감지(훅)는 범위 밖. 확정 원칙은 사용자 확인 뒤 visual-design/principles.md 로 옮긴다.
"""
import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
KDIR = os.path.dirname(HERE)
COLS = ["at", "key", "text", "target", "source"]
HEADER = "\t".join(["시각", "key", "원문", "대상", "출처"])
CFG_CANDIDATE_MIN = 2  # 같은 지적이 이 횟수 이상이면 원칙 후보


def store_path():
    return os.environ.get("DESIGN_FEEDBACK_FILE") or os.path.join(KDIR, "visual-design", "feedback.tsv")


def clean(s):
    return re.sub(r"[\t\r\n]+", " ", s or "").strip()


def norm_key(s):
    return re.sub(r"[\s\W_]+", "", clean(s).lower())[:40]


def load(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i == 0 or not line.strip():
                continue
            rows.append(dict(zip(COLS, (line.rstrip("\n").split("\t") + [""] * 5)[:5])))
    return rows


def candidates(rows):
    by = {}
    for r in rows:
        by.setdefault(r["key"], []).append(r)
    return {k: v for k, v in by.items() if len(v) >= CFG_CANDIDATE_MIN}


def cmd_add(a, path):
    text = clean(a.text)
    if not text:
        print("원문이 비어 있음 — 사용자 메시지 원문을 그대로 넣는다", file=sys.stderr)
        return 2
    key = norm_key(a.key) if a.key else norm_key(text)
    row = {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "key": key, "text": text,
           "target": clean(a.target), "source": clean(a.source)}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(HEADER + "\n")
        f.write("\t".join(row[c] for c in COLS) + "\n")
    count = sum(1 for r in load(path) if r["key"] == key)
    cand = count >= CFG_CANDIDATE_MIN
    if a.json:
        print(json.dumps({"row": row, "count": count, "candidate": cand}, ensure_ascii=False))
    else:
        print(f"기록: key={key} ({count}회)" + (" — 원칙 후보. 사용자 확인 뒤 principles.md 로" if cand else ""))
    return 0


def cmd_list(a, path):
    rows = [r for r in load(path) if not a.key or r["key"] == norm_key(a.key)]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False))
    else:
        for r in rows:
            print(f"{r['at'][:16]}  {r['key']}  {r['text']}" + (f"  [{r['target']}]" if r["target"] else ""))
    return 0


def cmd_candidates(a, path):
    c = candidates(load(path))
    if a.json:
        print(json.dumps([{"key": k, "count": len(v), "texts": [r["text"] for r in v]} for k, v in c.items()], ensure_ascii=False))
    else:
        for k, v in sorted(c.items(), key=lambda kv: -len(kv[1])):
            print(f"{k} ({len(v)}회): " + " / ".join(r["text"] for r in v[-3:]))
        if not c:
            print(f"원칙 후보 없음(같은 key {CFG_CANDIDATE_MIN}회 이상 없음)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("add", help="피드백 한 줄 기록")
    p.add_argument("text")
    p.add_argument("--key")
    p.add_argument("--target", default="")
    p.add_argument("--source", default="")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("list", help="기록 보기")
    p.add_argument("--key")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("candidates", help="원칙 후보 보기")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help(sys.stderr)
        return 2
    return {"add": cmd_add, "list": cmd_list, "candidates": cmd_candidates}[a.cmd](a, store_path())


if __name__ == "__main__":
    sys.exit(main())
