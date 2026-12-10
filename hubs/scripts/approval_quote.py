#!/usr/bin/env python3
"""병합된 PR 에 오너 승인 인용 한 줄을 댓글로 옮김(12-10 항목 555, merge-cleanup 훅이 부름).

인용 원문은 병합 명령의 --body '승인 인용: "<원문>" (항목 N)' 이고, 병합 관문(pr_guard.quote_why)이 항목 N 오너 댓글에
글자 그대로 있는지 확인한 것만 들어옴. 여기서는 추측하지 않고 그 줄을 그대로 옮김. 같은 줄이 이미 있으면 건너뜀.

사용: approval_quote.py <owner/repo#번호> --line '<승인 인용 줄>' [--dry-run]
종료 코드: 0 댓글 남김·이미 있음·줄 없음, 1 게시 실패(원문은 병합 커밋 본문에 남음), 2 인자 오류
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

TARGET = re.compile(r"^([\w.\-]+/[\w.\-]+)#(\d+)$")
LINE = re.compile(r'^승인 인용: ".+"( \(항목 \d+\))?$')


def gh(args: list) -> str:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise OSError(out.stderr.strip()[:200] or "gh 실패")
    return out.stdout


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    m = TARGET.match(argv[0]) if argv else None
    line = argv[argv.index("--line") + 1] if "--line" in argv[:-1] else ""
    if not m or (line and not LINE.match(line)):
        print("인자 오류 — approval_quote.py <owner/repo#번호> --line '승인 인용: \"<원문>\" (항목 N)' [--dry-run]", file=sys.stderr)
        return 2
    if not line:  # 관문을 거치지 않은 병합(self-merge 저장소 등)은 옮길 줄이 없음
        return 0
    repo, num = m.groups()
    try:
        bodies = json.loads(gh(["pr", "view", num, "-R", repo, "--json", "comments", "-q", "[.comments[].body]"]) or "[]")
        if line in bodies:
            return 0
        if "--dry-run" in argv:
            print(line)
        else:
            gh(["pr", "comment", num, "-R", repo, "--body", line])
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print(f"승인 인용 댓글 실패({repo}#{num}): {err} — 원문은 병합 커밋 본문에 남음, 필요하면 gh pr comment 로 옮길 것", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
