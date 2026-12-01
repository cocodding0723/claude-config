"""QA 봇 GitHub 트래커: gh CLI 로 Issue 발급·Project 보드 등록·댓글. 계약은 qa_core 머리말.

키는 '<key_prefix>-<번호>'(예 AA-123). 브랜치·허브 이름 규칙을 Jira 키와 같게 쓰려는 형식.
gh 인증은 gh 자체 설정을 씀(토큰을 이 모듈이 다루지 않음). 본문은 stdin 으로 넘겨 인자 길이·따옴표 문제를 피함.
gh 는 Issue 파일 첨부를 지원하지 않아 files=False: 첨부는 채팅 링크로 본문·댓글에 남김.
"""
from __future__ import annotations

import json
import re
import subprocess

from qa_core import TrackerError

TIMEOUT_S = 60
URL_RE = re.compile(r"https://github\.com/[^/\s]+/[^/\s]+/issues/(\d+)")


def _run(args: list, stdin: str = "") -> str:
    try:
        out = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise TrackerError(type(err).__name__) from None
    if out.returncode != 0:  # stderr 에 본문이 섞일 수 있어 종료 코드만
        raise TrackerError(f"gh 종료 {out.returncode}")
    return out.stdout


class GitHub:
    files = False

    def __init__(self, conf: dict, run=None) -> None:
        self.conf, self.run = conf, run or _run
        self.prefix = conf.get("key_prefix") or "GH"

    @property
    def ready(self) -> bool:
        return bool(self.conf.get("repo"))

    def _num(self, key: str) -> str:
        head, _, num = key.rpartition("-")
        if head != self.prefix or not num.isdigit():
            raise TrackerError("키 형식 아님")
        return num

    def create(self, title: str, description: str, priority: str) -> str:
        c = self.conf
        args = ["gh", "issue", "create", "-R", c["repo"], "--title", title, "--body-file", "-"]
        for label in list(c.get("labels") or []) + [l for l in [(c.get("priority_labels") or {}).get(priority, "")] if l]:
            args += ["--label", label]
        if c.get("assignee"):
            args += ["--assignee", c["assignee"]]
        m = URL_RE.search(self.run(args, description))
        if not m:
            raise TrackerError("발급 응답에 주소 없음")
        if c.get("project"):
            try:  # 보드 등록 실패로 발급을 되돌리지 않음. 이슈는 이미 생겼음
                self.run(["gh", "project", "item-add", str(c["project"]), "--owner", c.get("owner") or c["repo"].split("/")[0], "--url", m.group(0)])
            except TrackerError:
                pass
        return f"{self.prefix}-{m.group(1)}"

    def attach(self, key: str, name: str, data: bytes) -> None:
        raise TrackerError("GitHub 첨부 미지원")

    def comment(self, key: str, text: str) -> None:
        self.run(["gh", "issue", "comment", self._num(key), "-R", self.conf["repo"], "--body-file", "-"], text)

    def read(self, key: str) -> str:
        """제목+본문. 수정 실행기가 제보 내용을 큐 대신 여기서 읽음(데이터로만 쓰는 값)"""
        try:
            d = json.loads(self.run(["gh", "issue", "view", self._num(key), "-R", self.conf["repo"], "--json", "title,body"]) or "{}")
        except ValueError:
            raise TrackerError("응답 해석 실패") from None
        return f"{d.get('title') or ''}\n\n{d.get('body') or ''}".strip()

    def link(self, key: str) -> str:
        return f"https://github.com/{self.conf['repo']}/issues/{self._num(key)}"
