"""수정 결과 알림: QA 글 스레드(채널·글 ts)에 제보자 멘션과 함께 올리고 Jira 에 댓글을 남김.

알림에 싣는 값은 수정 작업 결과(요약·PR 주소·이미지)와 사유 종류뿐. 제보 본문·내부 경로·토큰은 싣지 않음.
수정 요약은 모델이 쓴 값이라 멘션·링크 문법을 무력화하고 길이를 자름. 이미지는 실제 파일일 때만 올림.
Slack·Jira 실패는 로그(종류만)에 남기고 호출자를 멈추지 않음.
"""
import os
import re

PR_RE = re.compile(r"^https://[A-Za-z0-9.-]+/[^\s<>|]+$")
NO_IMAGE = "이미지 없음"


def clean(text: str, limit: int) -> str:
    """Slack 멘션·링크 문법(< > &)을 풀어 알림 본문이 멘션을 만들지 못하게 함"""
    t = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return " ".join(t.split())[:limit]


class Notifier:
    def __init__(self, web, jira, summary_max: int, images_max: int, log) -> None:
        self.web, self.jira, self.summary_max, self.images_max, self.log = web, jira, summary_max, images_max, log

    def done(self, row: dict, summary: str, pr_url: str, images: list) -> None:
        key, text = row["key"], clean(summary, self.summary_max) or "(요약 없음)"
        pr = pr_url if PR_RE.match(pr_url or "") else ""
        pr_line = f"수정 PR(draft): <{pr}|{key}>" if pr else "PR 링크 없음 — 확인 필요"
        files = [p for p in (images or []) if isinstance(p, str) and os.path.isfile(p)][:self.images_max]
        slack = f"<@{row.get('reporter', '')}> {key} 자동 수정 완료\n{text}\n{pr_line}" + ("" if files else f"\n{NO_IMAGE}")
        self.post(row, slack)
        for i, path in enumerate(files, 1):
            self.upload(row, path, f"수정 화면 {i}")
        self.comment(key, f"자동 수정 완료 — {text}\n" + (f"draft PR: {pr}" if pr else "PR 링크 없음"))

    def started(self, row: dict) -> None:
        """수정 담당(기능 코디네이터)이 열린 시점. 허브 이름·경로는 싣지 않음"""
        self.post(row, f"<@{row.get('reporter', '')}> {row['key']} 수정 담당이 배정됨 — 계획 승인·검수를 거쳐 draft PR 로 알림")
        self.comment(row["key"], "자동 수정 시작 — 수정 담당(기능 코디네이터)이 배정됨. 계획 승인·검수를 거침")

    def failed(self, row: dict, kind: str) -> None:
        """kind: 사유 종류(제한 시간 초과·예외 이름 등). 상세는 호출자가 로그에만 남김"""
        k = clean(kind, 60) or "알 수 없음"
        self.post(row, f"<@{row.get('reporter', '')}> {row['key']} 자동 수정 실패 ({k}) — 사람이 확인 필요")
        self.comment(row["key"], f"자동 수정 실패 ({k}) — 사람 확인 필요")

    def excluded(self, row: dict, why: str) -> None:
        w = clean(why, 60)
        self.post(row, f"{row['key']} 자동 수정 대상 아님 ({w}) — 사람 확인 필요")
        self.comment(row["key"], f"자동 수정 대상 아님 ({w}) — 사람 확인 필요")

    def post(self, row: dict, text: str) -> None:
        if not (row.get("channel") and row.get("ts")):
            self.log(f"{row['key']} 스레드 알림 생략 — 채널·글 정보 없음")
            return
        try:
            self.web.chat_postMessage(channel=row["channel"], thread_ts=row["ts"], text=text,
                                      blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}])
        except Exception as err:
            self.log(f"{row['key']} 스레드 알림 실패 {type(err).__name__}")

    def upload(self, row: dict, path: str, title: str) -> None:
        if not (row.get("channel") and row.get("ts")):
            return
        try:
            self.web.files_upload_v2(channel=row["channel"], thread_ts=row["ts"], file=path, title=title)
        except Exception as err:
            self.log(f"{row['key']} 이미지 올리기 실패 {type(err).__name__}")

    def comment(self, key: str, text: str) -> None:
        try:
            self.jira.comment(key, text)
        except Exception as err:
            self.log(f"{key} Jira 댓글 실패 {type(err).__name__}")
