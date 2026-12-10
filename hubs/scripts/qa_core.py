"""PR 스모크가 쓰는 QA 공용 저장소(12-10 되살림, 00b2cf66 이전에서 Store·키 형식만): 상태 파일·수정 큐 추가."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re

QUEUE_FILE = "fix-queue.jsonl"
# Jira 키(LRM-123)와 GitHub 키(접두사-번호, 예 AA-123)를 같은 형식으로 둬 브랜치 이름·허브 슬롯이 트래커와 무관하게 동작
KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,7}$")


class Store:
    def __init__(self, root: str) -> None:
        self.dir = os.path.join(root, "qa")
        self.path = os.path.join(self.dir, "state.json")
        self.queue = os.path.join(self.dir, QUEUE_FILE)

    @contextlib.contextmanager
    def edit(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(self.path + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                with open(self.path, encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                st = {"next": 1, "items": {}, "devices": {}, "last_version": ""}
            yield st
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def get(self, qid: int) -> dict:
        with self.edit() as st:
            return dict(st["items"].get(str(qid)) or {})

    def enqueue(self, entry: dict) -> None:
        """수정 큐에 한 줄 추가. 실행기가 같은 잠금으로 읽음"""
        os.makedirs(self.dir, exist_ok=True)
        with open(self.queue + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            with open(self.queue, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
