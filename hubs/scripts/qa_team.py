"""QA 봇 사용 허가: Slack 사용자 그룹(handle) 구성원만 허용.

명단은 cache_s 동안 보관. 조회 실패 시 이전 명단 유지, 명단이 한 번도 없으면 전부 거부(실패 시 열지 않음).
"""
import threading
import time


class Team:
    def __init__(self, web, handle: str, cache_s: float = 600, clock=time.time) -> None:
        self.web, self.handle, self.cache_s, self.clock = web, handle, cache_s, clock
        self.members: frozenset = frozenset()
        self.loaded_at: float | None = None
        self.lock = threading.Lock()

    def allows(self, user: str) -> bool:
        if not user or not self.handle:
            return False
        with self.lock:
            if self.loaded_at is None or self.clock() - self.loaded_at >= self.cache_s:
                self.reload()
            return user in self.members

    def reload(self) -> None:
        try:
            groups = self.web.usergroups_list().get("usergroups", [])
            gid = next((g["id"] for g in groups if self.handle in (g.get("handle"), g.get("name"))), "")
            if not gid:
                return
            users = self.web.usergroups_users_list(usergroup=gid).get("users", [])
        except Exception:  # 네트워크·권한(usergroups:read 없음) 실패. 이전 명단으로 계속
            return
        self.members, self.loaded_at = frozenset(users), self.clock()
