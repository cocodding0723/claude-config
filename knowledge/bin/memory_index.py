#!/usr/bin/env python3
"""Claude 메모리를 지식 주제별로 분류한 색인(Markdown) 생성.

원본 메모리는 읽기만 한다. 색인에는 파일 경로와 description 한 줄만 쓴다(사본 아님).
분류 기준은 knowledge/topics.tsv 의 memory_regex. 여러 주제에 걸리면 모두 싣고, 하나도 안 걸리면 '미분류'.

사용: memory_index.py --repo ~/orca/LoveRevolutionMaker [--out <파일>] [--json]
종료 코드: 0 정상, 2 인자 오류·메모리 폴더 없음
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
KDIR = os.path.dirname(HERE)
UNSORTED = "미분류"


def project_key(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def load_topics(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            topic, files, rx, desc = (line.rstrip("\n").split("\t") + [""] * 4)[:4]
            rows.append({"topic": topic, "files": [x for x in files.split(",") if x], "rx": re.compile(rx, re.I), "desc": desc})
    return rows


def read_memory(path):
    """frontmatter 의 name·description·type 만 추림."""
    meta = {"file": path, "name": os.path.basename(path)[:-3], "description": "", "type": ""}
    with open(path, encoding="utf-8") as f:
        text = f.read(4000)
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    if m:
        for line in m.group(1).split("\n"):
            k, _, v = line.strip().partition(":")
            if k in ("name", "description", "type") and v.strip():
                meta[k] = v.strip().strip('"').replace('\\"', '"')
    return meta


def classify(mems, topics):
    out = {t["topic"]: [] for t in topics}
    out[UNSORTED] = []
    for m in mems:
        hay = m["name"] + " " + m["description"]
        hits = [t["topic"] for t in topics if t["rx"].search(hay)]
        for h in hits or [UNSORTED]:
            out[h].append(m)
    return out


def render(repo, groups, topics, total):
    desc = {t["topic"]: t["desc"] for t in topics}
    lines = [f"# 메모리 색인 — {os.path.basename(repo)}", "",
             f"생성물. `knowledge/bin/memory_index.py` 가 만든다. 원본 {total}개는 그대로 두고 경로·요약만 싣는다. 한 메모리가 여러 주제에 걸릴 수 있다.", ""]
    for topic, mems in groups.items():
        if not mems:
            continue
        lines.append(f"## {topic} ({len(mems)}) {desc.get(topic, '')}".rstrip())
        lines.append("")
        for m in sorted(mems, key=lambda x: x["name"]):
            tag = f" `{m['type']}`" if m["type"] else ""
            lines.append(f"- [{m['name']}]({m['file']}){tag} — {m['description'][:120]}")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True, help="메인 체크아웃 경로(메모리 키 계산용)")
    ap.add_argument("--projects", default=os.path.expanduser(os.environ.get("CLAUDE_PROJECTS_DIR", "~/.claude/projects")))
    ap.add_argument("--topics", default=os.path.join(KDIR, "topics.tsv"))
    ap.add_argument("--out", help="기본: knowledge/generated/memory-<저장소 이름>.md")
    ap.add_argument("--json", action="store_true", help="주제별 개수를 JSON 한 줄로 출력")
    a = ap.parse_args(argv)
    repo = os.path.realpath(os.path.expanduser(a.repo)).rstrip("/")
    mdir = os.path.join(a.projects, project_key(repo), "memory")
    if not os.path.isdir(mdir):
        print(f"메모리 폴더 없음: {mdir} — --repo 가 메인 체크아웃 경로인지 확인", file=sys.stderr)
        return 2
    topics = load_topics(a.topics)
    mems = [read_memory(os.path.join(mdir, n)) for n in sorted(os.listdir(mdir)) if n.endswith(".md") and n != "MEMORY.md"]
    groups = classify(mems, topics)
    out = a.out or os.path.join(KDIR, "generated", f"memory-{os.path.basename(repo)}.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render(repo, groups, topics, len(mems)))
    counts = {k: len(v) for k, v in groups.items()}
    if a.json:
        print(json.dumps({"out": out, "total": len(mems), "counts": counts}, ensure_ascii=False))
    else:
        print(f"{out} — 메모리 {len(mems)}개, 미분류 {counts[UNSORTED]}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
