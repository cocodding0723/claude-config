"""오너 통제 검사(12-16 항목 776): 병합·오너 질문 전에 오너가 볼 자료가 항목에 먼저 올라갔는지 판정하는 순수 함수.
입력은 항목 이벤트 목록(orca bot item show 의 events, 각 이벤트 at = 밀리초). 조회는 부르는 쪽이 함."""
import re

# 허용 범위(12-18 오너): 오너가 볼 검토 자료 = claude.ai 문서, PR 링크, PR 본문 이미지(user-attachments). 그 밖 링크는 자료 아님
REPORT = re.compile(r"https://claude\.ai/\S*artifact/[\w\-]+|https://github\.com/[\w.\-]+/[\w.\-]+/pull/\d+|https://github\.com/user-attachments/[\w/\-]+")
MEDIA = re.compile(r"https://\S+\.(?:png|jpe?g|gif|webp|mp4|mov|webm)\b|https://github\.com/user-attachments/assets/[\w\-]+|전·후|전/후|before.?after|녹화|스크린샷|그림", re.I)
UI_ASK = re.compile(r"UI|화면|프리팹|팝업|버튼|레이아웃|연출|그림|디자인", re.I)
LOCAL = re.compile(r"(?<![\w/])(?:/Users/|/private/|/tmp/|~/)\S+")
MAKE = "orca bot item comment <항목> --text '검토 자료: <PR 링크·PR 본문 이미지 주소·claude.ai 문서>' 또는 --file 첨부로 먼저 올린 뒤 다시 실행"


def _owner(e):
    return (e.get("actor") or {}).get("kind") == "owner"


def _text(e):
    d = e.get("data") or {}
    return str(d.get("text") or d.get("comment") or "")


def reports(events):
    """오너 아닌 댓글 중 claude.ai 문서 링크가 든 것 [(at, 글)]"""
    return [(int(e.get("at") or 0), _text(e)) for e in events
            if not _owner(e) and e.get("kind") == "commented" and REPORT.search(_text(e))]


def merge_why(events, said):
    """승인 인용이 담긴 오너 댓글보다 앞선 보고 문서 링크가 있나. said(글) → 인용이 그 글에 있는지. 통과면 ''"""
    approvals = [int(e.get("at") or 0) for e in events if _owner(e) and e.get("kind") == "commented" and said(_text(e))]
    if not approvals:
        return "승인 인용이 든 오너 댓글을 항목에서 찾지 못함"
    docs = [at for at, _ in reports(events)]
    if any(d < a for a in approvals for d in docs):
        return ""
    return "오너 승인보다 먼저 항목에 올라간 검토 자료(PR 링크·이미지·claude.ai 문서)가 없음 — 오너가 자료를 보고 승인한 기록이 아님. " + MAKE + \
        " 그리고 오너 승인을 다시 받는다"


def local_paths(text):
    return LOCAL.findall(text or "")


def ask_why(events, question):
    """오너 질문 전 조건. 통과면 ''"""
    docs = reports(events)
    if not docs:
        return "이 항목에 검토 자료(PR 링크·이미지·claude.ai 문서)가 없어 오너가 판단할 자료가 없음 — " + MAKE
    if UI_ASK.search(question or "") and not MEDIA.search(max(docs)[1]):
        return ("화면 변경에 관한 질문인데 직전 보고 문서 댓글에 전·후 그림이나 녹화 표시가 없음 — 문서에 전·후 그림·녹화를 넣고 "
                "댓글에 '전·후 그림 포함' 또는 그림 주소를 함께 적어 다시 올린 뒤 질문")
    return ""
