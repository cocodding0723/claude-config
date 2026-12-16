"""draft PR 의 AI Review Gate 실패 판정. 저장소 Gate 는 draft 에서 일부러 실패해 병합을 막음(건너뜀은 필수 검사 통과로 계산됨)"""
import re

GATE = re.compile(r"^AI Review Gate\b")
DRAFT_MSG = "draft PR 입니다"


def is_draft_gate(name, draft=False, text=""):
    """CI 실패로 세지 않을 draft Gate 실패인가"""
    return bool(GATE.search(name or "")) and (bool(draft) or DRAFT_MSG in (text or ""))


def real_fails(names, draft=False):
    return [n for n in names if not is_draft_gate(n, draft)]
