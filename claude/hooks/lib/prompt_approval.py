"""메인 대화의 사용자 직접 지시를 승인으로 인정(사용자 11-17 "앞으로 내가 PR올리라고하면 올려").
대상: draft PR 생성(pr_guard). 12-10 부터 ready 전환·병합도(사용자 "병합하고 빌드 ㄱㄱ" 가 훅에 막힌 뒤 "저 훅 풀어").
Jira 발급은 11-17 부터 승인 불필요라 대상 아님. 상태 변경·라이브 작업은 다루지 않음.
근거는 훅 입력 transcript_path 의 세션 기록 한 곳뿐이라 별도 원장·명령이 없음:
- 메인 세션 + 봇 세션(~/.orca/bots/<봇> 에서 시작, 12-10). 허브·작업자 세션의 사용자 줄은 코디네이터가 보낸 지시라 사람 승인이 아님.
  봇 세션의 사람 줄은 origin 없이 text 블록 목록으로 남음. Orca 가 넣는 알림('[Orca:'·'────' 머리)은 제외.
- 사람 줄만: type=user, isSidechain·isMeta 아님, origin.kind=human, 본문이 문자열. 도구 출력·다른 세션 메시지·작업 알림은 제외.
  세션 기록 쓰기는 plan-approval-write-guard 가 막아 모델이 사람 줄을 지어낼 수 없음.
- 붙여 넣은 글(<pasted_content>)·태그 블록·'[보낸 곳→메인]' 머리 줄(허브 보고·Slack 전달)은 지시로 보지 않음.
- 최근 TTL 안의 한 문장에 대상 낱말 + 요청 동사가 있고 부정·질문·인용("…라고")이 없어야 함."""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import main_role  # noqa: E402

TTL = datetime.timedelta(minutes=60)
SKEW = datetime.timedelta(minutes=2)  # 기록 시각이 지금보다 조금 뒤로 찍힌 경우(시계 차이) 허용

MERGE_WORD = r"병합|머지|merge"
GO = r"ㄱㄱ|해|하자|하고|진행|시켜|올려|바꿔|전환|go\b"
RULES = {
    "pr": (re.compile(r"PR|피알|풀\s*리퀘|pull\s*request", re.I),
           re.compile(r"올려|올리자|올리고|만들어|만들고|생성\s*해|생성하고|열어|게시\s*해|띄워")),
    # 12-10 허용 범위: 병합 지시(병합·머지 + 요청 동사·ㄱㄱ)는 병합과 ready 를, ready·검토 요청 지시는 ready 만.
    # 'PR 올려' 는 생성 지시라 ready 로 보지 않음. 부정·질문·인용 판정은 그대로
    "merge": (re.compile(MERGE_WORD, re.I), re.compile(GO, re.I)),
    "ready": (re.compile(rf"{MERGE_WORD}|ready|레디|검토\s*(요청|대기)|리뷰\s*요청", re.I), re.compile(GO, re.I)),
}
NUM = re.compile(r"#?(\d{2,})")  # 문장에 PR 번호가 있으면 그 번호에만
NEGATIVE = re.compile(r"말고|말아|마라|지\s*마|지\s*말|지\s*않|않|안\s*(올|만들|해|돼)|금지|보류|취소|멈춰|기다려|나중에")
QUESTION = re.compile(r"\?|(까|나|냐|니|건가|는지|어때|됨|임)\s*[.!]?\s*$")
QUOTED = re.compile(r"(라|다|냐|자)고")  # "PR 올리라고 하면" 같은 조건·전달 말투는 지금 내린 지시가 아님
ORCA_NOTE = re.compile(r"^\s*(\[[A-Z]|─)")  # Orca 가 봇 세션에 넣는 알림·전달 글([Orca: …]·[Your SOUL.md …]·────)
HEADER = re.compile(r"^\s*\[[^\]\n]*→[^\]\n]*\]")
BLOCK = re.compile(r"<([A-Za-z][\w-]*)[^>]*>.*?</\1[^>]*>", re.S)  # 닫는 태그에도 속성이 붙음(</pasted_content id="…">)
CLAUSE = re.compile(r"[^\n.!?。]+[.!?。]?")


def _config_projects():
    dirs = [os.path.expanduser("~/.claude")]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.append(os.environ["CLAUDE_CONFIG_DIR"])
    return {os.path.realpath(os.path.join(d, "projects")) for d in dirs}


def transcript(ev):
    """훅 입력의 세션 기록 경로. 설정 폴더 projects/<프로젝트>/<세션>.jsonl 형태가 아니면 ''"""
    tp = (ev or {}).get("transcript_path") or ""
    sid = str((ev or {}).get("session_id") or "")
    if not tp or not os.path.isfile(tp):
        return ""
    if sid and os.path.basename(tp) != sid + ".jsonl":
        return ""
    real = os.path.realpath(tp)
    if not any(os.path.dirname(os.path.dirname(real)) == top for top in _config_projects()):
        return ""
    return tp


def human_prompts(path, now, bot=False, ttl=TTL, notes=False):
    """ttl 안에 사람이 입력한 프롬프트 (시각, 본문) 목록. ttl=None 이면 시간 제한 없이 now 이전 전부(병합 인용, 12-10 항목 555).
    notes=True 면 봇 세션의 Orca 알림 머리 턴도 버리지 않음(알림은 호출처가 drop_notes 로 잘라 냄)"""
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"human"' not in line and not bot:  # 봇 세션 사람 줄엔 origin 이 없음
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            msg = d.get("message") or {}
            c = msg.get("content")
            origin = d.get("origin") if isinstance(d.get("origin"), dict) else {}
            if bot and isinstance(c, list) and c and all(isinstance(b, dict) and b.get("type") == "text" for b in c) \
                    and not origin and "toolUseResult" not in d:
                c = "\n".join(b.get("text") or "" for b in c)
                if ORCA_NOTE.match(c) and not notes:
                    continue
            elif origin.get("kind") != "human":
                continue
            if (d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta")
                    or msg.get("role") != "user" or not isinstance(c, str)):
                continue
            try:
                t = datetime.datetime.fromisoformat(str(d.get("timestamp", "")).replace("Z", "+00:00"))
            except ValueError:
                continue
            age = now - t if t.tzinfo else None
            if age is None or (not (-SKEW <= age <= ttl) if ttl else age < datetime.timedelta(0)):
                continue
            out.append((t, c))
    return out


def clauses(text):
    body = BLOCK.sub("\n", text)
    if HEADER.match(body):
        return []
    return [m.group(0).strip() for m in CLAUSE.finditer(body) if m.group(0).strip()]


def asks(clause, kind, num=""):
    target, verb = RULES[kind]
    nums = NUM.findall(clause)
    if num and nums and str(num) not in nums:
        return False
    return (bool(target.search(clause)) and bool(verb.search(clause))
            and not NEGATIVE.search(clause) and not QUESTION.search(clause) and not QUOTED.search(clause))


def bot_session(ev):
    """봇 세션(~/.orca/bots/<봇> 에서 시작). 세션 기록의 프로젝트 폴더 이름으로 판별(cd 로 안 바뀜)"""
    tp = (ev or {}).get("transcript_path") or ""
    key = os.path.basename(os.path.dirname(tp))
    return bool(tp) and key.startswith(main_role.project_key(os.path.expanduser("~/.orca/bots")) + "-")


def find(ev, kind, now=None, num=""):
    """메인·봇 세션에서 사람이 TTL 안에 kind(pr·ready·merge)를 직접 지시했으면 'prompt:<시각> <문장>', 아니면 ''.
    num 이 있으면 다른 번호를 적은 문장은 제외. 세션 기록을 못 읽으면 OSError"""
    bot = bot_session(ev)
    if kind not in RULES or not (main_role.is_main(ev) or bot):
        return ""
    path = transcript(ev)
    if not path:
        return ""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for t, text in reversed(human_prompts(path, now, bot)):
        for c in clauses(text):
            if asks(c, kind, num):
                return f"prompt:{t.isoformat(timespec='seconds')} {c[:80]}"
    return ""


NOTE_BLOCKS = re.compile(r"^\[Orca:.*?\]\s*$|^\[Your\b.*?(?:\n\s*\n|\Z)", re.S | re.M)  # 알림 블록·'[Your …]' 문단
MAIL = re.compile(r"^─", re.M)  # 이 줄부터 턴 끝까지 Orca 가 붙인 메일 블록


def drop_notes(text):
    """봇 턴에 붙은 Orca 알림·메일 블록을 잘라 낸 사람 본문"""
    m = MAIL.search(text)
    return NOTE_BLOCKS.sub("\n", text[:m.start()] if m else text)


def said_here(ev, quote, now=None):
    """같은 메인·봇 세션에서 사람이 now 이전에 quote 를 한 줄 그대로 말했는지(앞뒤 공백 무시, 시간 제한 없음, 12-10 항목 555).
    붙여 넣은 글·태그 블록·'[보낸 곳→메인]' 전달 줄·도구 출력·에이전트 메일은 제외. 세션 기록을 못 읽으면 OSError"""
    bot = bot_session(ev)
    q = (quote or "").strip()
    path = transcript(ev) if q and (main_role.is_main(ev) or bot) else ""
    if not path:
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for _, text in human_prompts(path, now, bot, ttl=None, notes=True):
        body = BLOCK.sub("\n", drop_notes(text))
        if not HEADER.match(body) and any(q == line.strip() for line in body.splitlines()):
            return True
    return False
