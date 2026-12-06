"""Orca 봇 채팅(~/.orca/bots/<봇> 에서 시작한 세션)의 사용자 글을 PR 생성·ready·병합 승인으로 인정(12-06 사용자 지시 "PR 승인 훅을 풀어 달라").

왜: 승인 근거가 저장소 터미널 대화·결정 카드뿐이라, 봇 채팅에 '머지해' 라고 써도 훅이 막았음.
근거는 훅 입력 transcript_path 의 세션 기록 한 곳뿐(prompt_approval 과 같음). 별도 원장·명령이 없어 봇·에이전트가 승인을 쓸 길이 없음:
- 봇 홈 세션만: 기록 폴더 이름이 ~/.orca/bots/<봇> 을 Claude Code 방식으로 바꾼 이름. 봇이 띄운 작업자·허브 세션은 아님.
- 사람 줄만: type=user, isSidechain·isMeta·isCompactSummary 아님, Orca 채팅 입력(promptSource=sdk, entrypoint=orca) 또는 터미널 입력(origin.kind=human).
  세션 기록 쓰기는 plan-approval-write-guard 가 막아 모델이 사람 줄을 지어낼 수 없음.
- Orca 가 끼워 넣는 안내('[Orca: …]'·'<<< … >>>' 자료 블록)는 지우고 남은 글만 봄. 다른 세션 메일('──── From:')·[Payload 가 든 줄은 통째로 버림
  (메일 본문은 다른 에이전트가 쓴 글이라 owner 답 흉내를 낼 수 있음). 항목 답은 bot_merge·approval_request 가 항목을 직접 읽어 확인.
- PR 범위: 글에 #번호·URL 이 있으면 그 PR. 없으면 그 글 직전 TTL 안에 세션이 다룬 PR(사람 글·봇의 답·도구 호출에 나온 저장소#번호·/pull/번호) 중
  가장 최근 하나, '모두·전부' 가 있으면 그 범위 전부. 저장소는 글이나 세션 기록에서 같은 번호와 함께 나와야 함."""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import main_role  # noqa: E402
import prompt_approval as pa  # noqa: E402  문장 나누기·부정·질문 판정 재사용

TTL = datetime.timedelta(hours=3)  # '머지해' 뒤 CI 대기·충돌 해결이 이어지는 시간
BOTS_DIR = os.path.join(os.path.expanduser("~"), ".orca", "bots")

WORDS = {
    "merge": r"머지|병합|merge",
    # 병합 지시는 ready 를 포함(병합하려면 먼저 열어야 함)
    "ready": r"머지|병합|merge|ready|레디|리뷰\s*요청|검토\s*(?:요청|시작)|(?:draft|초안)\s*(?:해제|풀어)",
}
# 낱말 바로 뒤 요청 동사, 또는 문장이 그 낱말로 끝남('7건 모두 병합'). '병합 상태 알려줘' 같은 언급은 지시가 아님
VERBS = {k: re.compile(rf"(?:{w})\s*(?:해|하자|하고|하면|진행|ㄱㄱ|가자|시켜)|(?:{w})\W*$", re.I) for k, w in WORDS.items()}
ALL = re.compile(r"모두|전부|전체|다\s*(머지|병합|올려|열어)")
MAIL = re.compile(r"^──── From:|\[Payload:", re.M)
DATA = re.compile(r"<<<.*?>>>", re.S)
NOTE = re.compile(r"\[(?:Orca\b|Your SOUL\.md|Your MEMORY\.md)[^\]]*\]")
PR_REF = re.compile(r"(?:([\w.\-]+/[\w.\-]+)(?:#|/pull/))(\d+)\b|(?<![\w/])#(\d+)\b")


def bot_session(ev):
    """훅 입력의 세션 기록이 봇 홈 세션이면 그 경로, 아니면 ''"""
    tp = pa.transcript(ev)
    if not tp:
        return ""
    key = os.path.basename(os.path.dirname(tp))
    roots = {main_role.project_key(os.path.join(b, "")) for b in (BOTS_DIR, os.path.realpath(BOTS_DIR))}
    return tp if any(key.startswith(r) and len(key) > len(r) for r in roots) else ""


def _text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list) and all(isinstance(x, dict) and x.get("type") in ("text", "image") for x in c):
        return "\n".join(x.get("text") or "" for x in c if x.get("type") == "text")
    return None  # tool_result 등 도구 출력


def _time(d):
    try:
        t = datetime.datetime.fromisoformat(str(d.get("timestamp", "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


def owner_text(d):
    """사람이 친 글(안내·자료 블록을 지운 뒤). 사람 줄이 아니거나 메일이 섞였으면 None"""
    msg = d.get("message") or {}
    origin = d.get("origin") if isinstance(d.get("origin"), dict) else {}
    if (d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary")
            or msg.get("role") != "user"):
        return None
    if not (origin.get("kind") == "human" or (d.get("promptSource") == "sdk" and d.get("entrypoint") == "orca")):
        return None
    c = _text(msg.get("content"))
    if c is None or MAIL.search(c):
        return None
    return NOTE.sub("\n", DATA.sub("\n", c)).strip()


def refs(text):
    """글 속 PR 참조 [(저장소 또는 '', 번호)]"""
    return [((m.group(1) or "").lower(), m.group(2) or m.group(3)) for m in PR_REF.finditer(text or "")]


def asks(clause, kind):
    return (bool(VERBS[kind].search(clause)) and not pa.NEGATIVE.search(clause) and not pa.QUESTION.search(clause) and not pa.QUOTED.search(clause))


def scan(path, now):
    """TTL 안 (시각, 사람 글 또는 None, 그 줄에 나온 PR 참조) 목록"""
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = _time(d)
            if not t or not (-pa.SKEW <= now - t <= TTL):
                continue
            own = owner_text(d)
            # PR 범위는 사람 글과 봇 자신의 답·도구 호출에서만. 다른 세션 메일·도구 출력은 범위를 바꾸지 못하게 뺌
            seen = own if own is not None else (json.dumps((d.get("message") or {}).get("content"), ensure_ascii=False)
                                                if d.get("type") == "assistant" else "")
            out.append((t, own, refs(seen)))
    return out


def find(ev, kind, repo, num="", now=None):
    """봇 홈 세션에서 사람이 TTL 안에 repo#num 의 kind(pr·ready·merge)를 지시했으면 'bot-chat:<시각> <문장>', 아니면 ''.
    kind=pr 은 새 PR 이라 번호 없이 prompt_approval 규칙으로 판정. 세션 기록을 못 읽으면 OSError"""
    path = bot_session(ev)
    if not path or kind not in ("pr", "ready", "merge"):
        return ""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    rows = scan(path, now)
    repo, num = (repo or "").lower(), str(num or "")
    for i in range(len(rows) - 1, -1, -1):
        t, own, _ = rows[i]
        if not own:
            continue
        for c in pa.clauses(own):
            if kind == "pr":
                if pa.asks(c, "pr"):
                    return f"bot-chat:{t.isoformat(timespec='seconds')} {c[:80]}"
                continue
            if not asks(c, kind):
                continue
            named = refs(c) or refs(own)
            if named:
                ok = any(n == num and (r == repo or (not r and _seen(rows[:i + 1], repo, num))) for r, n in named)
            else:
                scope = [(r, n) for _, o, rs in rows[:i] for r, n in rs if r]  # 세션이 다룬 PR, 오래된 것부터
                if not scope:
                    continue
                ok = (repo, num) in scope if ALL.search(c) else scope[-1] == (repo, num)
            if ok:
                return f"bot-chat:{t.isoformat(timespec='seconds')} {c[:80]}"
    return ""


def _seen(rows, repo, num):
    """'#번호' 만 쓴 글: 그 저장소#번호가 세션 기록(그 글까지)에 나왔는지"""
    return any(r == repo and n == num for _, _, rs in rows for r, n in rs)
