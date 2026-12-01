"""QA 봇 공용 핵심: 상태 값·저장소·수정 큐·제외 판정·트래커 선택. 채팅(Slack·Discord)과 트래커(Jira·GitHub)에 묶이지 않음.

트래커 계약(qa_jira.Jira·qa_github.GitHub 가 따름):
  ready(속성)·create(title, description, priority) -> 키·attach(key, name, data)·comment(key, text)·read(key)·link(key)
  files(속성): 파일 업로드 지원 여부. False 면 첨부는 링크로 본문·댓글에 남김.
실패는 TrackerError(종류·코드만, 값 없음).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import time

import qa_policy

WAIT, MORE, DONE, REJECT, BUSY = "검수 대기", "보완 요청", "발급", "반려", "발급 중"
QUEUE_FILE = "fix-queue.jsonl"
# Jira 키(LRM-123)와 GitHub 키(접두사-번호, 예 AA-123)를 같은 형식으로 둬 브랜치 이름·허브 슬롯이 트래커와 무관하게 동작
KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,7}$")


class TrackerError(Exception):
    pass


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


def queue_fix(store: Store, tracker, policy_path: str, key: str, row: dict, hits, log) -> None:
    """발급 성공 직후 호출. 큐에는 본문 없이 식별 값만(실행기가 트래커에서 읽음, 제보 본문은 데이터로만 취급).
    hits(pol) -> 제외 사유 목록. 표를 못 읽으면 기능 꺼짐 쪽으로 건너뜀. 발급 흐름은 어떤 경우에도 막지 않음"""
    try:
        hit = hits(qa_policy.Policy(policy_path))
        if hit:
            tracker.comment(key, f"자동 수정 대상 아님 — 사람 확인 필요 ({', '.join(hit)})")
            return
        store.enqueue(dict(row, key=key, at=int(time.time())))
    except qa_policy.PolicyError as err:
        log(f"{key} 수정 큐 건너뜀 — {err}")
    except (TrackerError, OSError) as err:
        log(f"{key} 수정 큐 처리 실패 {type(err).__name__}")


def make_tracker(conf: dict, env: dict, run=None):
    """conf["tracker"]: jira(기본)·github. 토큰·담당자 ID 는 환경 파일 값만 씀"""
    kind = conf.get("tracker", "jira")
    if kind == "github":
        import qa_github
        return qa_github.GitHub(conf.get("github") or {}, run=run)
    import qa_jira
    jconf = dict(conf.get("jira") or {}, assignee=env.get("JIRA_ASSIGNEE") or (conf.get("jira") or {}).get("assignee", ""))
    return qa_jira.Jira(jconf, env.get("JIRA_EMAIL", ""), env.get("JIRA_TOKEN", ""))
