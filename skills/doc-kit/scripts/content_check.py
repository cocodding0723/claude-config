"""HTML 문서(아티팩트 게시본) 내용 검사 — Claude 문서 검사(docs_skeleton·plain_lang)와 같은 규칙(12-16 항목 792).
PUML 코드 블록, (변경 문서) 화면 전·후 캡처, 영상 없는 녹화 언급, 본문 내부 기호·로컬 경로·빈 칸. 참고(<details>)·코드(<pre>) 안은 기호 검사 밖."""
import re

import docs_skeleton
import plain_lang

LANG_RE = re.compile(r"class=['\"][^'\"]*language-(?:plantuml|puml)\b", re.I)
FACT_UNKNOWN_RE = re.compile(r"<code\b[^>]*>\?[^<]*</code>|<code\b[^>]*class=['\"](?:language-[\w-]+|[cmvfn])['\"][^>]*>.*?</code>", re.S)  # extract_facts 가 채운 사실 칸(코드 이름·못 찾은 '?')
REF_SECTION_RE = re.compile(r"<h([23])\b[^>]*>\s*(?:" + "|".join(map(re.escape, plain_lang.REF_HEADS)) + r").*?(?=<h[23]\b|\Z)", re.S)
SKIP_RE = re.compile(r"<(script|style|pre|details)\b.*?</\1>|<ul\b[^>]*class=['\"][^'\"]*\btree\b.*?</ul>", re.S | re.I)


def recording_fails(html):
    flat = docs_skeleton.flat(SKIP_RE.sub(" ", html))
    if docs_skeleton.RECORDING_RE.search(flat) and not docs_skeleton.VIDEO_RE.search(html):
        return ["녹화를 말하지만 영상이 없음 — 녹화를 아티팩트 자산으로 올려 <video> 로 넣거나 '녹화 없음 — 이유'로"]
    return []


def fails(html, kind="", screens=True):
    """screens=False: 캡처·녹화는 묶음 전체로 따로 봄(change_doc check)"""
    out = []
    if docs_skeleton.PUML_CODE_RE.search(html) or LANG_RE.search(html):
        out.append("PUML 이 코드 블록 글자로 들어 있음 — plantuml -tsvg 로 그린 SVG 를 넣는다")
    if kind == "change" and screens:
        out += docs_skeleton.screen_fails(html)
    if kind in docs_skeleton.PLAIN_KINDS and screens:
        out += recording_fails(html)
    body = plain_lang.URL.sub(" ", plain_lang.TAG.sub(" ", plain_lang.BLOCK_END.sub("\n", re.sub(r"</(p|li|td|th|h[1-6]|div)>", "\n", SKIP_RE.sub(" ", REF_SECTION_RE.sub(" ", FACT_UNKNOWN_RE.sub(" ", html)))))))
    return out + (plain_lang.body_fails(body) if kind in docs_skeleton.PLAIN_KINDS else [])
