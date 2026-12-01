#!/usr/bin/env python3
"""Slack 이벤트 중복 판정. 재전송(3초 안 ack 실패·재연결)으로 같은 event_id 가 다시 와도 처리는 1번.

SQLite 한 파일에 받은 id 와 시각만 남김(본문 없음). 보관 기간이 지난 id 는 기록 때 지움.
"""
import os
import sqlite3
import threading
import time

KEEP_S = 7 * 24 * 3600  # Slack 재전송은 수 분 안이라 1주면 충분. 오래된 줄은 지워 파일이 안 커짐


class EventDedup:
    def __init__(self, path: str, keep_s: float = KEEP_S) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.keep_s = keep_s
        self.lock = threading.Lock()  # 수신 콜백이 여러 스레드에서 올 수 있음
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, at REAL NOT NULL)")
        self.db.commit()

    def first(self, event_id: str, now: float | None = None) -> bool:
        """처음 본 id 면 기록하고 True. 이미 본 id 면 False. 빈 id 는 판정 불가라 True(처리 계속)"""
        if not event_id:
            return True
        now = time.time() if now is None else now
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO seen (id, at) VALUES (?, ?)", (event_id, now))
            self.db.execute("DELETE FROM seen WHERE at < ?", (now - self.keep_s,))
            self.db.commit()
            return cur.rowcount == 1

    def close(self) -> None:
        with self.lock:
            self.db.close()
