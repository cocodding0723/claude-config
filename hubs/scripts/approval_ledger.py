#!/usr/bin/env python3
"""승인 장부(pr-approve.jsonl). 항목 답·문서 사이트 승인이 남기고 pr_guard 가 읽음.

한 줄: {kind: pr-approve, key: card:<결정 번호>|pr:<저장소>#<번호>, source, head, at}
쓰기는 flock 아래에서 판정과 함께 함. 같은 키는 마지막 줄이 유효.
환경: LRM_HUB_DIR 작업 폴더(기본 ~/.config/lrm-hubs)
"""
from __future__ import annotations
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import card_actions as actions  # noqa: E402

NAME = "pr-approve.jsonl"
KIND = "pr-approve"
LOCK = "answer-store.lock"  # 옛 답 기록과 같은 잠금(설치 전환 중 두 판이 겹쳐도 한쪽만 씀)


class Ledger:
    def __init__(self, hub_dir: str | None = None) -> None:
        self.dir = hub_dir or os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
        self.path = os.path.join(self.dir, NAME)
        self.lock = os.path.join(self.dir, LOCK)

    def approve(self, key: str, source: str, now: float | None = None, since: float = 0.0, head: str = "") -> bool:
        """승인 한 줄. since 이후 같은 헤드 승인이 이미 있으면 False(먼저 온 것만 인정). 헤드가 다른 옛 승인은 낡은 것으로 보고 새로 기록"""
        with actions.flock(self.lock):
            rec = self.approvals().get(key)
            if rec and rec.get("at", 0) >= int(since) and rec.get("head", "") == head:
                return False
            line = {"kind": KIND, "key": key, "source": source, "head": head, "at": int(time.time() if now is None else now)}
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
        return True

    def approvals(self) -> dict:
        """키 → 가장 최근 승인. 깨진 줄은 건너뜀"""
        out = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d, dict) and d.get("kind") == KIND and isinstance(d.get("key"), str):
                        out[d["key"]] = d
        except OSError:
            pass
        return out
