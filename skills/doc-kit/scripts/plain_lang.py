"""쉬운 말 검사(12-16 항목 776): 보고·변경 문서 본문의 내부 기호와 3줄 요약 꼴. 참고 절(참고·근거·용어) 안은 허용.
docs_skeleton.py check 가 report·change 에 덧붙여 부름. 입력은 read 결과(XML) 또는 markdown."""
import re

REF_HEADS = ("참고", "근거·용어", "용어")
CODES = [
    (re.compile(r"\bctx_\w+"), "작업 지시 번호(ctx_…)"),
    (re.compile(r"\bdispatch:\S*", re.I), "지시 표지(dispatch:)"),
    (re.compile(r"\bfixup\b", re.I), "fixup"),
    (re.compile(r"\bP[0-3]\b"), "우선순위 기호(P0~P3)"),
    (re.compile(r"\bD-[A-Z][A-Z0-9]{2,}\b"), "결정 번호(D-…)"),
    (re.compile(r"\b[0-9a-f]{40}\b"), "40자 커밋 해시"),
    (re.compile(r"\S*\.\.\.?HEAD\b|\b(?:origin|upstream)/[\w./-]+\.\.\.?\S+"), "커밋 범위"),
    (re.compile(r"/Users/\S+|/private/\S+|/tmp/\S+|(?<![\w/])~/\S+|\.scratch\b"), "로컬 경로"),
    (re.compile(r"orca_session_id\S*|\bsession[_ ]?id\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "세션 ID"),
]
HASH = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b")
BLANK = re.compile(r"(?:^[ \t]*|[—:]\s*)(?:\?|진행 중|미정|TBD|TODO)(?=\s*(?:$|[,.(]))", re.M)
URL = re.compile(r"\]\([^)\s]*\)|https?://\S+")
BLOCK_END = re.compile(r"</(?:paragraph|listItem|cell)>")
ABBR = re.compile(r"\b[A-Z]{2,6}\b")
COMMON = {"PR", "UI", "AI", "CI", "QA", "API", "URL", "PUML", "PNG", "GIF", "MP4", "OK", "FAIL", "PASS", "ID", "PC", "iOS", "AOS", "DEV"}
ABBR_MAX = 6
SUMMARY_KEYS = (("무엇", "지금", "바뀐"), ("왜", "그래서", "이유"), ("할 일", "할일", "결정", "오너"))
TAG = re.compile(r"<[^>]+>")


def body_without_refs(text, heads):
    """참고 절 범위를 뺀 본문 글자"""
    cut, keep = [], text
    for i, (start, _, h) in enumerate(heads):
        if any(r in h for r in REF_HEADS):
            stop = heads[i + 1][0] if i + 1 < len(heads) else len(text)
            cut.append((start, stop))
    for s, e in sorted(cut, reverse=True):
        keep = keep[:s] + keep[e:]
    return URL.sub(" ", TAG.sub(" ", BLOCK_END.sub("\n", keep)))


def body_fails(body):
    """본문 글자의 내부 기호·해시 나열·빈 칸·약어. Claude 문서와 HTML 문서가 같이 씀"""
    out = []
    for rx, name in CODES:
        m = rx.search(body)
        if m:
            out.append(f"쉬운 말: 본문에 {name} '{m.group(0)}' — 풀어 쓰거나 맨 아래 참고 절로 옮긴다")
    hashes = sorted(set(HASH.findall(body)))
    if len(hashes) >= 2:
        out.append(f"쉬운 말: 본문에 커밋 해시 나열({', '.join(hashes[:3])}…) — 무엇이 바뀌었는지 말로, 해시는 참고 절로")
    m = BLANK.search(body)
    if m:
        out.append(f"빈 칸: '{m.group(0).strip()}' — 결과를 채우거나 '없음 — 이유'로. 끝나지 않은 일은 미확인·위험 절에 확인 방법과 함께")
    abbr = sorted({a for a in ABBR.findall(body) if a not in COMMON})
    if len(abbr) > ABBR_MAX:
        out.append(f"쉬운 말: 영어 약어 {len(abbr)}종({', '.join(abbr[:8])}…) — {ABBR_MAX}종 이하로, 처음 나올 때 풀어 쓴다")
    return out


def fails(text, heads, summary):
    """실패 문장 목록. heads=[(시작, 끝, 제목)], summary=3줄 요약 줄 목록 또는 None"""
    out = body_fails(body_without_refs(text, heads))
    if summary is None:
        out.append("쉬운 말: 3줄 요약 절 없음 — 무엇이 바뀌었나·왜·오너가 할 일 3줄")
    elif len(summary) >= 3:
        lines = [TAG.sub(" ", "<" + s) for s in summary[:3]]
        for keys, line in zip(SUMMARY_KEYS, lines):
            if not any(k in line for k in keys):
                out.append(f"쉬운 말: 3줄 요약 '{line.strip()[:30]}' 에 머리말({'·'.join(keys)}) 없음 — '무엇:'·'왜:'·'할 일:' 로 시작")
    return out
