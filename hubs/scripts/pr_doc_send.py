#!/usr/bin/env python3
"""기능 PR 변경 문서(doc-kit HTML·PDF)를 Orca 봇 항목 첨부로 보내고 전송 기록을 남김.
dev 자동 병합 PR 은 이 기록이 있어야 pr-draft-guard 가 ready 를 허용함(사용자 12-03).
경로: hub_report.py add --file → 기능 보고 옮기기(orca_item drain) → orca bot item comment --file → Orca 모바일.
사용: pr_doc_send.py --repo <owner/name> --pr <번호> --file <문서.html|pdf> --hub <허브 slug> [--card <epic>] [--ws <작업 공간>] [--dry-run]
종료: 0 전송·기록 / 1 보고 기록 실패 / 2 인자·파일 오류"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import pr_doc  # noqa: E402


def hub_dir():
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def file_problem(path):
    if not os.path.isfile(path):
        return f"문서 없음: {path}"
    if not path.lower().endswith(pr_doc.KINDS):
        return f"HTML·PDF 만 보냄(모바일에서 열리는 형식): {path}"
    if os.path.getsize(path) == 0:
        return f"빈 문서: {path}"
    return ""


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--file", required=True)
    p.add_argument("--hub", required=True)
    p.add_argument("--card")
    p.add_argument("--ws")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    path = os.path.realpath(a.file)
    why = file_problem(path)
    if why:
        print(f"오류: {why}. doc-kit 으로 문서를 만든 뒤 다시 실행", file=sys.stderr)
        return 2
    cmd = [sys.executable, os.environ.get("LRM_HUB_REPORT") or os.path.join(HERE, "hub_report.py"), "add",
           "--hub", a.hub, "--task", "없음", "--kind", "info", "--file", path, "--broadcast",
           "--text", f"{a.repo}#{a.pr} 변경 문서(병합 전 확인용, 답 기다리지 않음)"]
    if a.card:
        cmd += ["--card", a.card]
    if a.ws:
        cmd += ["--ws", a.ws]
    if a.dry_run:
        print(" ".join(cmd))
        return 0
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"오류: 보고 기록 실패({r.returncode}) {r.stderr.strip()[:300]}. 원인 해소 뒤 다시 실행", file=sys.stderr)
        return 1
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    rec = {"repo": a.repo, "pr": a.pr, "file": path, "sha256": digest, "ts": int(time.time())}
    os.makedirs(hub_dir(), exist_ok=True)
    with open(pr_doc.ledger_path(hub_dir()), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"보냄: {a.repo}#{a.pr} {os.path.basename(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
