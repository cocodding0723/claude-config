"""기능 PR 변경 문서 전송 기록 조회(12-03 도입, 12-09 dev 자동 병합 폐지 뒤 기록만. PR 마다 HTML·PDF 문서를 Orca 항목으로 보냄).
기록은 hubs/scripts/pr_doc_send.py 가 <작업 폴더>/pr-doc-sent.jsonl 에 남김. 줄마다 {repo, pr, file, sha256, ts}."""
import json
import os

LEDGER = "pr-doc-sent.jsonl"
KINDS = (".html", ".htm", ".pdf")


def ledger_path(hub_dir):
    return os.path.join(hub_dir, LEDGER)


def sent(repo, num, hub_dir):
    """repo#num 문서 전송 기록이 있으면 True. 기록 파일 없음·깨진 줄은 없음으로 봄"""
    key = ((repo or "").lower(), str(num))
    try:
        with open(ledger_path(hub_dir), encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and (str(d.get("repo", "")).lower(), str(d.get("pr", ""))) == key:
                    return True
    except OSError:
        return False
    return False
