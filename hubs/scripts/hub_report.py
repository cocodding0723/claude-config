#!/usr/bin/env python3
"""허브 진행 보고 기록 CLI. 허브가 메인 세션을 거치지 않고 보고를 outbox 에 한 줄 남김.

Slack 을 부르지 않음. 토큰을 가진 report_sender.py 가 outbox 를 읽어 작업 번호의 주제 스레드에 올림.
outbox: 한 줄 = 보고 1건(JSON). 쓰기는 flock 아래 추가 전용이라 허브 여러 개가 동시에 기록해도 줄이 섞이지 않음.
같은 내용(허브·작업·종류·본문·증거·결정 필드)은 id 가 같아 두 번째부터 무시함. 비밀 값(hub_status 와 같은 패턴)이 있으면 거부.

첨부 복사: 전송기는 launchd 백그라운드에서 돌아 macOS 개인정보 보호(TCC)가 ~/Documents·~/Desktop·~/Downloads 읽기를 막음(curl 종료 코드 26).
이 CLI 는 사용자 터미널·허브 세션에서 돌아 읽을 수 있으므로, add 가 접수 때 첨부를 <outbox 폴더>/outbox-files/<보고 id>/<번호>/<원본 이름> 으로 복사하고
기록의 staged(원본 경로 → 복사본 경로)에 남김. 전송기는 복사본을 올리고 끝나면 지움.
카드 주제(--card): 작업판 카드 하나 = Slack 스레드 하나. 같은 카드의 보고는 그 카드 스레드의 답글로 감(전송기가 첫 보고 때 스레드를 열고 카드에 label slack-thread:<ts> 를 붙임).
결정 카드(decide)도 --card 를 주면 그 스레드 안에 올라감.
알림: 스레드 답글은 팔로우해야 알림이 옴. BROADCAST_KINDS 의 보고와 --broadcast 를 준 보고는 DM 목록에도 보임. 진행 보고(info)는 스레드에만.
스레드 답글 본문은 전송기가 사용자를 불러(--mention) 어느 스레드에 달렸는지 보이게 함.
작업 공간 카드는 --ws 로 담당 작업 공간 경로를 같이 남김(스레드 답을 그 세션에 전달하는 근거). 봇 토큰은 이 CLI 도 작업자도 보지 않음.
환경: LRM_HUB_DIR 작업 폴더(기본 ~/.config/lrm-hubs) · LRM_REPORT_OUTBOX outbox 경로(기본 <작업 폴더>/hub-reports.jsonl) · LRM_REPORT_FILES 첨부 복사 폴더(기본 <outbox 폴더>/outbox-files)
종료 코드: 0 기록(중복 무시 포함), 1 파일 읽기·쓰기 실패, 2 인자·입력 오류(비밀 값 포함)
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # -I 실행·복사 설치에서도 같은 폴더의 hub_status 를 찾음
import board_cards  # noqa: E402
import decide_card  # noqa: E402
import hub_status  # noqa: E402
import request_origin  # noqa: E402

HUB_DIR = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
OUTBOX_NAME = "hub-reports.jsonl"
NO_TASK = "없음"
TASK_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,23}$")
# 종류 → (이모지, 라벨, slack_notify.sh --kind)
KINDS = {
    "done": ("✅", "완료", "done"),
    "block": ("⚠️", "차단", "warn"),
    "decide": ("🙋", "결정", "decide"),
    "info": ("🔄", "정보", "progress"),
    "warn": ("⚠️", "경고", "warn"),
}
THREAD_KINDS = ("info", "done", "warn")  # --thread(지정 스레드)에 답글로 올릴 수 있는 종류. Slack 에서 온 질문의 답(info·done·warn)이 그 스레드로 감. decide 는 --card 스레드로만
ORIGIN_KINDS = ("decide", "done")  # 작업 번호·출처 카드가 없으면 거부하는 종류. 나머지는 경고만
FEATURE_HUB = "feat-"  # feature_open.sh 가 만드는 기능 허브 이름 머리. 출처는 기능 epic
BROADCAST_KINDS = ("decide", "done", "warn", "block")  # 사용자가 봐야 하는 보고. 스레드 답글이어도 DM 목록에 함께 보임. info 는 --broadcast 를 줄 때만
DECISION_ID_RE = re.compile(r"D-[0-9A-Za-z]{1,16}", re.A)  # slack_notify.sh 의 decision_id 규칙과 같은 정의. 접수·전송 양쪽이 이걸 씀
DECISION_ID_ERR = "--decision-id 형식 오류: D-영문·숫자 1~16자 — 예 D-0001"
TS_RE = re.compile(r"^\d{1,12}\.\d{1,9}$")
CARD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")  # 작업판 카드 id(예 lrm-q5o.4)
MAX_LINES, MAX_CHARS, MAX_TITLE = 3, 400, 40  # 본문 3줄 이내. decide 첫 줄은 양식 A 제목 상한
MAX_FILES = 5
STAGE_NAME = "outbox-files"
MAX_FILE_BYTES = 50 * 1024 * 1024  # 첨부 1건 크기 상한. 넘으면 전송기가 첨부 실패로 처리
# 문서·이미지·영상 확장자. 본문 경로 판정(local_paths)을 접수·전송·알림 스크립트가 한 곳에서 씀
DOC_EXTS = ("html", "htm", "md", "pdf", "txt", "csv", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "png", "jpg", "jpeg", "gif", "webp", "svg", "mp4", "mov", "webm", "mkv")
STRICT_EXTS = ("html", "htm", "png", "jpg", "jpeg", "gif", "mp4", "pdf")  # 이 확장자의 폴더가 있는 경로가 첨부 없이 본문에 있으면 거부(나머지·파일명만은 경고)
_EXT = "(?:" + "|".join(DOC_EXTS) + r")(?![A-Za-z0-9_/])"
# 절대(/…)·홈(~/…)·./ ../ 경로는 공백·괄호 허용('~/결과 보고서.pdf'), 쉼표에서 끊김. 폴더가 있는 상대 경로는 마지막 이름에만 공백 허용('docs/결과 보고서.pdf').
# 파일명만 있으면 공백 없이. 앞이 / 글자면 시작하지 않고 ':' 는 허용('참고:/tmp/a.pdf'). URL 의 '://' 는 _SKIP_RE 가 먼저 뺌
LOCAL_PATH_RE = re.compile(
    r"(?<![\w/.~-])(?:~/|/|\.{1,2}/)[\w.\-()가-힣 /]*?\." + _EXT
    + r"|(?<![\w/.~-])(?:[\w.\-가-힣](?:[\w.\-()가-힣]*[\w.\-가-힣])?/)+[\w.\-()가-힣 ]*?\." + _EXT  # 폴더 이름은 '(' 로 끝나지 않음('경로(/a/b.pdf' 의 '경로(' 를 폴더로 먹지 않게)
    + r"|(?<![\w/.~-])[\w\-가-힣][\w.\-()가-힣]*\." + _EXT, re.I)
# 경로 판정에서 먼저 빼는 구간: 코드 블록·인라인 코드(`path` 는 참조일 뿐), Slack <링크>, URL 전체(쿼리·#조각 안 파일명 포함)
_SKIP_RE = re.compile(r"```.*?```|`[^`\n]*`|<[^<>\n]*>|[a-z][a-z0-9+.\-]*://[^\s<>\"']*", re.S | re.I)
SECRET_NAME_RE = re.compile(
    r"(\.env(\.|$)|\.(pem|key|p8|p12|pfx|crt|cer|der|keystore|jks|gpg|asc|ppk|kdbx)$|^id_(rsa|dsa|ecdsa|ed25519)"
    r"|^\.?(token|tokens|secret|secrets|credentials?|netrc|npmrc|pgpass|htpasswd|git-credentials)(\.|$)|^kubeconfig$)", re.I)
SECRET_DIRS = frozenset({".ssh", ".aws", ".gnupg", ".kube", ".docker"})
NO_DOC_ERR = "decide 는 문서 첨부(--file) 필요 — 결정 근거 문서를 --file 로 첨부하거나, 문서 없는 결정이면 --no-doc 를 명시"
REVERSIBLE = ("쉬움", "보통", "어려움")
ANSWER_LINE_RE = re.compile(r"^(?:[-•]\s*)?(?:👉|:point_right:)\s*답\s*:")
ANSWER_LINE_ERR = "decide 본문에 '👉 답:' 줄이 있음 — 답 줄은 도구가 만듦. 본문에는 제목과 배경만 씀"
OPTION_MAX = 80
OPTION_FAKE = re.compile(r"(?<!\w):[\w+\-]{1,40}:(?!\w)|👉|✅|❌|[0-9#*]️?⃣")
OPTION_BAD_CATS = ("Cc", "Cs", "Co", "Cn", "Zl", "Zp")
OPTION_BAD_CHARS = frozenset("‪‫‬‭‮⁦⁧⁨⁩‎‏؜�")
EXIT_IO, EXIT_USAGE = 1, 2


class ReportError(Exception):
    """원인 — 조치 문장과 종료 코드를 함께 나르는 오류"""

    def __init__(self, msg: str, code: int = EXIT_USAGE) -> None:
        super().__init__(msg)
        self.code = code


def outbox_path() -> str:
    return os.environ.get("LRM_REPORT_OUTBOX") or os.path.join(HUB_DIR, OUTBOX_NAME)


def reuse_check(did: str, title: str) -> None:
    """이미 다른 질문에 쓰인 결정 번호면 ReportError. 판정은 decide_card.reuse_problem 한 곳(접수와 slack_notify.sh 가 같이 씀).
    원천: 이 outbox(허브 보고)·보낸 카드 기록(slack-sent.jsonl). 기록을 못 읽으면 경고만.
    전송 때는 제목의 티켓·커밋 번호가 참고 줄로 빠져 있어, outbox 제목은 번호를 뺀 모양도 같은 질문으로 봄(자기 기록과 어긋나 거부되지 않게)"""
    def asked(shape):
        return lambda r: decide_card.first_line(shape(str(r.get("text") or ""))) if r.get("kind") == "decide" else ""
    why, warn = decide_card.reuse_problem(did, title, [
        (outbox_path(), asked(bullet_body)),
        (outbox_path(), asked(str)),  # 거부 안내에는 번호가 든 원래 제목이 보이게 뒤에 둠
        (os.path.join(HUB_DIR, "slack-sent.jsonl"), lambda r: r.get("title"))])
    if warn:
        print(warn, file=sys.stderr)
    if why:
        raise ReportError(why)


def check_decision_id(did) -> None:
    """형식이 틀리면 ReportError(종료 코드 2). 비밀 검사 뒤에 호출해 입력 값을 메시지에 되비추지 않음"""
    if not DECISION_ID_RE.fullmatch(did or ""):
        raise ReportError(DECISION_ID_ERR)


def bullet(line: str) -> str:
    """항목 한 줄을 '- ' 로 시작하게 함. 이미 '- '·'• ' 로 시작하면 머리만 통일. 전송기와 알림 스크립트(직접 호출)가 같이 씀"""
    return "- " + line.lstrip().removeprefix("- ").removeprefix("• ").lstrip()


REF_PREFIX = "참고:"  # 양식 A: 티켓·커밋 번호·파일명은 맨 아래 '참고:' 줄. 머리표를 붙이면 검사기가 참고 줄로 못 알아봄


_KEEP_RE = re.compile(r"`[^`\n]*`|https?://\S+")  # 코드·URL 안의 번호는 양식 검사도 보지 않으므로 그대로 둠


def move_refs(lines) -> "tuple[list, list]":
    """본문 줄의 티켓·커밋 번호를 빼서 (정리된 줄, 뺀 번호) 로 돌려줌. 양식 검사가 본문 번호를 거부해 보고가 영구 중단되던 것을 막음"""
    found, out = [], []

    def strip(seg: str) -> str:
        for rx in (board_cards.TICKET_RX, board_cards.HEX_RX):
            found.extend(m.group(0) for m in rx.finditer(seg))
            seg = rx.sub("", seg)
        return seg

    for ln in lines:
        if ln.lstrip().startswith(REF_PREFIX):
            out.append(ln)
            continue
        parts, last = [], 0
        for m in _KEEP_RE.finditer(ln):
            parts += [strip(ln[last:m.start()]), m.group(0)]
            last = m.end()
        new = "".join(parts + [strip(ln[last:])])
        if new != ln:
            new = re.sub(r"\(\s*[,·]?\s*\)|\[\s*\]", "", new)
            new = re.sub(r"[ \t]{2,}", " ", new).strip(" ,·:")
        if new.strip():
            out.append(new)
    return out, list(dict.fromkeys(found))


def bullet_items(lines) -> list:
    """항목 줄은 '- ' 머리표, '참고:' 줄은 머리표 없이 맨 아래에 빈 줄 하나 뒤로 모음. 답 줄(👉)·표·인용은 그대로 둠.
    본문의 티켓·커밋 번호는 참고 줄로 옮김"""
    lines, moved = move_refs(lines)
    keep = ("👉", ":point_right:", "|", ">", ":one:", ":two:", ":three:", ":four:", "1\ufe0f\u20e3", "2\ufe0f\u20e3", "3\ufe0f\u20e3", "4\ufe0f\u20e3")  # 선택지 줄은 알림 스크립트가 경고하도록 그대로
    items = [ln if ln.lstrip().startswith(keep) else bullet(ln) for ln in lines if not ln.lstrip().startswith(REF_PREFIX)]
    # 참고 줄은 하나로 합침. 양식 검사는 마지막 참고 줄부터만 참고로 보므로 둘로 나뉘면 앞 줄 번호가 본문으로 걸림
    refs = [ln.strip()[len(REF_PREFIX):].strip() for ln in lines if ln.lstrip().startswith(REF_PREFIX)] + moved
    refs = [f"{REF_PREFIX} {' · '.join(dict.fromkeys(r for r in refs if r))}"] if any(refs) else []
    return items + (([""] if items else []) + refs)


def bullet_body(text: str) -> str:
    """결정 카드 본문 양식: 첫 줄은 제목, 이어지는 줄은 빈 줄 하나 뒤 항목, 참고 줄은 맨 아래. 전송기·알림 스크립트(직접 호출)가 같이 씀"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return text
    head, moved = move_refs(lines[:1])
    lines = (head or [lines[0]]) + lines[1:] + ([f"{REF_PREFIX} {' · '.join(moved)}"] if moved else [])
    rest = bullet_items(lines[1:])
    return "\n".join([lines[0]] + ([""] + rest if rest else []))


def local_paths(text: str, strict: bool = False) -> list:
    """본문에 적힌 로컬 파일 경로 후보. 코드 참조(`…`)·URL·<링크> 는 제외. strict 면 폴더가 있는 경로 중 STRICT_EXTS 만"""
    found = [m.group(0) for m in LOCAL_PATH_RE.finditer(_SKIP_RE.sub(" ", text or ""))]
    if strict:
        found = [f for f in found if "/" in f and f.rsplit(".", 1)[-1].lower() in STRICT_EXTS]
    return found


def unattached_paths(text: str, files) -> list:
    """--file 첨부 없이 본문에만 적힌 경로(경고용, 파일명만 있는 것 포함). 첨부가 하나라도 있으면 빈 목록"""
    return [] if files else local_paths(text)


def _same_file(path: str, files) -> bool:
    """본문 경로가 첨부 중 하나와 같은 파일인가: 정규화 경로가 같거나 파일 이름이 같음"""
    full = os.path.abspath(os.path.expanduser(path))
    return any(os.path.abspath(os.path.expanduser(f)) == full or os.path.basename(f) == os.path.basename(path) for f in files)


def path_problem(text: str, files) -> str:
    """거부 판정: 본문·참고에 로컬 문서·이미지·영상 경로가 있는데 같은 파일이 첨부로 오지 않음 → 원인·조치 한 줄. 문제없으면 빈 문자열.
    첨부 파일의 전체 경로·이름은 먼저 본문에서 빼서 공백 든 이름('결과 보고서.pdf')도 첨부와 짝지음"""
    files = list(files or [])
    rest = text or ""
    for f in sorted({*files, *(os.path.basename(f) for f in files)}, key=len, reverse=True):
        if f:
            rest = rest.replace(f, " ")
    miss = [p for p in local_paths(rest, strict=True) if not _same_file(p, files)]
    if not miss:
        return ""
    return f"본문에 로컬 경로({', '.join(miss[:3])})가 있는데 같은 파일이 --file 첨부로 오지 않음 — 사용자는 경로를 열 수 없으니 --file 로 첨부하거나 본문에서 경로를 뺌"


MENTION_RE = re.compile(r"(?<![0-9A-Za-z-])D-[0-9A-Za-z]{1,16}(?![0-9A-Za-z])", re.A)
WAIT_RE = re.compile(r"대기|선택(?!됨|했|함|\s*완료)|눌러|누르|고르|답해")  # 같은 줄에 결정 번호와 함께 있으면 '아직 답을 기다림' 표기로 봄
ANSWER_BRIEF = 30


def mention_check(text: str, hub_dir: str = "") -> tuple:
    """본문(참고 줄 포함)이 언급한 결정 번호의 카드 상태 판정. (links, warns) — 둘 다 문자열 목록, 전송기·slack_notify.sh 가 같이 씀(판정 한 곳).
    links: 가장 최근 카드가 열려 있는 [(카드 ts, 번호)] — 호출자가 chat.getPermalink 로 링크를 붙임.
    warns: 가장 최근 카드가 이미 답으로 닫혔는데 같은 줄에 대기 표현이 있는 경고 문장. 카드가 없으면 어느 쪽에도 없음.
    기록을 못 읽으면 빈 결과(전송을 막지 않음)"""
    seen = []
    for m in MENTION_RE.finditer(text or ""):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    if not seen:
        return [], []
    import answer_store  # 늦은 import: 접수(add)는 이 모듈을 안 씀
    try:
        store = answer_store.AnswerStore(hub_dir or HUB_DIR)
        cards = {}
        for c in store.cards():
            cards[c["decision_id"]] = c  # 오래된 순이라 마지막이 가장 최근 카드
    except (OSError, ValueError, KeyError):
        return [], []
    links, warns = [], []
    for did in seen:
        c = cards.get(did)
        if not c:
            continue
        if not c["by"]:
            links.append((c["ts"], did))
            continue
        if not any(did in ln and WAIT_RE.search(ln) for ln in text.splitlines()):
            continue
        rec = store.find_answer(did, c["ts"])[1]
        said = str(rec.get("option_text") or "카드 닫힘")
        said = said if len(said) <= ANSWER_BRIEF else said[:ANSWER_BRIEF - 1] + "…"
        at = rec.get("received_at")
        day = time.strftime("%m-%d", time.localtime(at)) if isinstance(at, (int, float)) else "?"
        warns.append(f"{did} 는 {day} 에 답함({said}) — 대기로 쓰지 말 것")
    return links, warns


def secret_file_problem(path: str) -> str:
    """비밀 파일 첨부 거부 사유(이름·확장자·민감 폴더). 심볼릭 링크 대상(realpath)도 검사. 경로는 되비추지 않음"""
    base = os.path.abspath(os.path.expanduser(path))
    for cand in {base, os.path.realpath(base)}:
        if SECRET_DIRS & set(cand.split(os.sep)) or SECRET_NAME_RE.search(os.path.basename(cand)):
            return "민감 파일(키·토큰·인증서·.env·민감 폴더)은 첨부하지 않음"
    return ""


def file_problem(path: str) -> str:
    """첨부할 수 없는 사유(없음·폴더·크기 초과). 올릴 수 있으면 빈 문자열. 입력 문제라 재시도해도 같은 결과"""
    if why := secret_file_problem(path):
        return why
    p = os.path.expanduser(path)
    try:
        st = os.stat(p)
    except OSError:
        return "파일 없음"
    if not os.path.isfile(p):
        return "파일이 아님"
    if st.st_size > MAX_FILE_BYTES:
        return f"크기 초과({st.st_size // (1024 * 1024)}MB > {MAX_FILE_BYTES // (1024 * 1024)}MB)"
    return ""


def stage_dir(outbox: str) -> str:
    """첨부 복사본 폴더. 기본은 outbox 와 같은 폴더 아래라 시험·다른 outbox 가 실제 작업 폴더를 건드리지 않음"""
    return os.environ.get("LRM_REPORT_FILES") or os.path.join(os.path.dirname(os.path.abspath(outbox)), STAGE_NAME)


def stage_files(outbox: str, rep_id: str, files) -> dict:
    """첨부를 복사본으로 보관 → {원본 경로: 복사본 경로}. 올릴 수 없는 파일(file_problem)·복사 실패는 빼고 경고만 함(전송기가 원본으로 시도·안내).
    같은 이름이 둘이어도 안 겹치게 번호 폴더를 하나 더 둠. 이름은 그대로"""
    out = {}
    root = os.path.join(stage_dir(outbox), rep_id)
    for i, f in enumerate(files):
        if file_problem(f):
            continue
        dst = os.path.join(root, str(i), os.path.basename(f))
        try:
            os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
            shutil.copyfile(os.path.expanduser(f), dst)
            os.chmod(dst, 0o600)
        except OSError as err:
            sys.stderr.write(f"경고: --file 복사 실패({err.strerror}) — 전송기가 원본을 직접 읽어야 해 보호 폴더(Documents 등)면 첨부가 안 갈 수 있음\n")
            shutil.rmtree(os.path.dirname(dst), ignore_errors=True)
            continue
        out[f] = dst
    return out


def resolve_file(path: str) -> str:
    """접수 시점 경로 정규화. 존재하는 경로만 ~·상대를 절대 경로로(전송기는 다른 작업 폴더에서 돎). 없는 경로는 그대로 둠"""
    p = os.path.abspath(os.path.expanduser(path))
    return p if os.path.exists(p) else path


def has_secret(*texts: str) -> bool:
    return any(hub_status.SECRET_RE.search(t) for t in texts)


def line_gaps_split(text: str, kind: str) -> tuple:
    """(거부 문구, 경고 문구) — 줄 가독성 판정은 board_cards.text_gaps 한 곳(알림 스크립트와 같음). decide 는 첫 줄이 제목이라 제외"""
    gaps = board_cards.text_gaps(text, skip_first=kind == "decide")
    return (board_cards.gap_message([g for g in gaps if g[2] == "reject"], text),
            board_cards.gap_message([g for g in gaps if g[2] == "warn"], text))


_CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.S)  # 인라인 코드 = 사용자가 따라 칠 명령일 수 있어 거부 검사 제외


def plain_words_path() -> str:
    """설치 위치에선 hub_report.py 가 복사본, 표는 같은 폴더 링크. 저장소에선 hubs/ 아래"""
    here = os.path.dirname(os.path.realpath(__file__))
    for cand in (os.environ.get("LRM_PLAIN_WORDS"), os.path.join(here, "plain_words.tsv"),
                 os.path.join(os.path.dirname(here), "plain_words.tsv")):
        if cand and os.path.exists(cand):
            return cand
    raise ReportError("쉬운 말 표(plain_words.tsv) 없음 — install.sh 실행 또는 LRM_PLAIN_WORDS 지정", EXIT_IO)


def plain_words(path: str = "") -> tuple:
    """(바꾸기 [(정규식, 바꿀 말)], 거부 [(정규식, 예시)]). 표 한 줄·표 전체가 깨져도 보고는 살림(검사보다 전달이 우선)"""
    rewrite, reject = [], []
    try:
        with open(path or plain_words_path(), encoding="utf-8") as f:
            rows = f.read().splitlines()
    except (OSError, UnicodeDecodeError, ReportError) as e:
        print(f"경고: 쉬운 말 표 못 읽음({e}) — 검사 없이 보냄. install.sh 실행 또는 LRM_PLAIN_WORDS 확인", file=sys.stderr)
        return rewrite, reject
    for n, line in enumerate(rows, 1):
        parts = line.split("\t")
        if len(parts) < 3 or parts[0].lstrip().startswith("#") or parts[0] not in ("rewrite", "reject"):
            continue
        try:
            (rewrite if parts[0] == "rewrite" else reject).append((re.compile(parts[1], re.M), parts[2]))
        except re.error as e:
            print(f"경고: 쉬운 말 표 {n}행 정규식 오류({e}) — 그 줄만 건너뜀. plain_words.tsv 수정", file=sys.stderr)
    return rewrite, reject


_PLAIN_KEEP_RE = re.compile(r"(`[^`\n]*`|https?://\S+|\S*/\S*)")  # 코드·URL·경로는 바꾸지도 감싸지도 않음. 바꾸면 명령·링크·경로가 깨짐


def _outside_keep(text: str, fn) -> str:
    parts = _PLAIN_KEEP_RE.split(text)
    return "".join(part if i % 2 else fn(part) for i, part in enumerate(parts))


def plain_rewrite(text: str, rules=None) -> str:
    rules = rules if rules is not None else plain_words()[0]
    for pat, to in rules:
        text = _outside_keep(text, lambda part: pat.sub(to, part))
    return text


def plain_hits(text: str, rules=None, code_ok: bool = True) -> list:
    """거부 패턴에 걸린 (낱말, 예시). code_ok 면 백틱 코드 안은 제외"""
    body = _CODE_RE.sub(" ", text) if code_ok else text
    return [(m[0].strip(), to) for pat, to in (rules if rules is not None else plain_words()[1]) if (m := pat.search(body))]


_WRAP_KEEP_RE = re.compile(r"(`[^`\n]*`|https?://\S+)")  # 링크는 감싸면 눌리지 않아 그대로 둠


def _wrap_part(part: str, pat) -> str:
    out, pos = [], 0
    for m in pat.finditer(part):
        a, b = m.start(), m.end()
        while a < b and part[a].isspace():
            a += 1
        while b > a and part[b - 1].isspace():
            b -= 1
        if a == b or a < pos:
            continue
        ta = max(part.rfind(c, 0, a) for c in " \t") + 1
        tb = min([i for i in (part.find(" ", b), part.find("\t", b)) if i >= 0] or [len(part)])
        if "/" in part[ta:tb] and ta >= pos:  # 경로 토큰은 통째로. 반만 감싸면 경로가 갈라짐
            a, b = ta, tb
        out += [part[pos:a], "`", part[a:b].replace("`", ""), "`"]
        pos = b
    return "".join(out) + part[pos:]


def plain_wrap(text: str, rules=None) -> str:
    """걸린 낱말만 백틱으로 감쌈. 줄을 빼면 경고·결정 내용이 말없이 사라져서 감싸서라도 보냄"""
    rules = rules if rules is not None else plain_words()[1]
    for pat, _ in rules:
        parts = _WRAP_KEEP_RE.split(text)
        text = "".join(part if i % 2 else _wrap_part(part, pat) for i, part in enumerate(parts))
    return text


def plain_filter(lines: list, strict: bool) -> "tuple[list, list]":
    """바꾸기 뒤 남은 내부 용어를 감쌈. (줄, 걸린 (낱말, 예시)). '참고:' 줄은 내부 번호를 두는 자리라 제외.
    strict(사람이 쓴 보고)면 다시 쓰라는 안내를 stderr 로. 거부하면 호출부가 >/dev/null·|| : 로 가려 보고가 사라졌음"""
    rewrite, reject = plain_words()
    out, found, fence = [], [], False
    for line in lines:
        if fence or line.startswith("```"):  # 여러 줄 코드 블록은 그대로 둠
            if line.count("```") % 2:
                fence = not fence
            out.append(line)
            continue
        line = plain_rewrite(line, rewrite)
        if not line.startswith(REF_PREFIX) and (hits := plain_hits(line, reject)):
            found += hits
            line = plain_wrap(line, reject)
        out.append(line)
    if found and strict:
        shown = ", ".join(f"'{w}' → {to}" for w, to in found[:3])
        print(f"경고: 본문에 내부 용어({shown}) — 백틱으로 감싸 보냄. 다음부터 쉬운 말로 씀", file=sys.stderr)
    return out, found


def make_report(hub, task, kind, text, files, options=None, recommend=None, decision_id=None, reversible=None,
                thread=None, no_doc=False, card=None, ws=None, broadcast=False, top=False, strict=True, tier=None) -> dict:
    """입력 검증 → 보고 dict(id·at 제외). 잘못되면 ReportError.
    비밀 검사는 모든 입력 필드(hub·task·kind 포함)에 가장 먼저 함. 형식 오류 메시지가 입력을 되비추기 전에 걸러야 비밀이 출력·로그로 새지 않음.
    내부 용어는 거부·줄 빼기 없이 백틱으로 감쌈(plain_filter). strict=False(자동 감시기)는 stderr 안내도 생략"""
    if has_secret(*[str(v) for v in (hub, task, kind, text, options, recommend, decision_id, reversible, thread, card, ws, *(files or [])) if v]):
        raise ReportError("비밀 값(토큰·키·비밀번호)으로 보이는 내용 포함 — 기록 안 함. 값을 빼고 다시 기록")
    if not hub_status.SLUG_RE.match(hub or ""):
        raise ReportError(f"--hub '{hub}' 형식 오류 — 소문자·숫자·하이픈(예: ui-layer)")
    if task != NO_TASK and not TASK_RE.match(task or ""):
        raise ReportError(f"--task '{task}' 형식 오류 — 작업 번호(예: C0012) 또는 '{NO_TASK}'")
    if kind not in KINDS:
        raise ReportError(f"--kind '{kind}' 오류 — {'|'.join(KINDS)} 중 하나")
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
    if not lines:
        raise ReportError("--text 비어 있음 — 보고 내용을 3줄 이내로 지정")
    lines, _ = plain_filter(lines, strict)
    max_lines, max_chars = (decide_card.MAX_LINES, decide_card.MAX_CHARS) if kind == "decide" else (MAX_LINES, MAX_CHARS)
    if len(lines) > max_lines or len("\n".join(lines)) > max_chars:
        raise ReportError(f"--text 가 {len(lines)}줄·{len(' '.join(lines))}자 — {max_lines}줄·{max_chars}자 이내로 줄이고 상세는 --file 증거로")
    files = [f.strip() for f in files or []]
    if any(not f or "\n" in f for f in files) or len(files) > MAX_FILES:
        raise ReportError(f"--file 오류 — 한 줄 경로 {MAX_FILES}개 이하")
    for f in files:
        if why := secret_file_problem(f):
            raise ReportError(f"--file 거부 — {why}")
    if why := path_problem("\n".join(lines), files):
        raise ReportError(why)
    if why := line_gaps_split("\n".join(lines), kind)[0]:
        raise ReportError(why)
    extra = [options, recommend, decision_id, reversible]
    rep = {"hub": hub, "task": task, "kind": kind, "text": "\n".join(lines), "files": files}
    if kind == "decide":
        if not (options and recommend and decision_id):
            raise ReportError("decide 는 --options '1=문구,2=문구' --recommend N --decision-id D-xxxx 필요 — 버튼 결정 카드 양식")
        if len(lines[0]) > MAX_TITLE:
            raise ReportError(f"decide 첫 줄(결정 제목)이 {len(lines[0])}자 — {MAX_TITLE}자 이내로, 배경은 둘째 줄부터")
        if any(ANSWER_LINE_RE.match(ln) for ln in lines):
            raise ReportError(ANSWER_LINE_ERR)
        check_decision_id(decision_id)
        if why := decide_card.problem("\n".join(lines), options, decision_id, files):
            raise ReportError(why)
        rows = decide_card.options(options)
        nums = [n for n, _, _ in rows]
        if not 2 <= len(nums) <= 4 or sorted(nums) != [str(i) for i in range(1, len(nums) + 1)]:
            raise ReportError("--options 범위 오류 — 번호는 1부터 빠짐없이 2~4개")
        if recommend not in nums:
            raise ReportError("--recommend 범위 오류 — 선택지 번호 중 하나로 지정")
        for _, label, _ in rows:
            if (not label or len(label) > OPTION_MAX or OPTION_FAKE.search(label)
                    or any(unicodedata.category(c) in OPTION_BAD_CATS or c in OPTION_BAD_CHARS for c in label)):
                raise ReportError("--options 문구 오류 — 제어 문자·답 이모지 없이 1~80자 문구로 지정")
        if reversible is not None and reversible not in REVERSIBLE:
            raise ReportError("--reversible 값 오류 — 쉬움|보통|어려움 중 하나")
        reuse_check(decision_id, lines[0])
        if not files and not no_doc:
            raise ReportError(NO_DOC_ERR)
        rep.update({"options": options, "recommend": recommend, "decision_id": decision_id})
        if reversible:
            rep["reversible"] = reversible
        if tier:  # 상한 위반은 접수에서 먼저 거부(전송기에서 막히면 보고가 outbox 에 남음). 규칙은 decide_tier 한 곳
            import decide_tier
            if why := decide_tier.check(tier, decision_id, reversible or ""):
                raise ReportError(why)
            rep["tier"] = tier
        if no_doc and not files:
            rep["no_doc"] = True
    elif no_doc:
        raise ReportError("--no-doc 는 --kind decide 에서만 사용")
    elif tier:
        raise ReportError("--tier 는 --kind decide 에서만 사용")
    elif any(extra):
        raise ReportError("--options·--recommend·--decision-id·--reversible 는 --kind decide 에서만 사용")
    if thread:
        if kind not in THREAD_KINDS:
            raise ReportError(f"--thread 는 --kind {'|'.join(THREAD_KINDS)} 에서만 사용")
        if not TS_RE.match(thread):
            raise ReportError("--thread 형식 오류 — Slack 메시지 ts(숫자.숫자, 예 1730790000.123456)")
        rep["thread"] = thread
    if card:
        if thread:
            raise ReportError("--card 와 --thread 는 함께 쓰지 않음 — 카드 스레드는 전송기가 정함. 하나만 지정")
        if not CARD_RE.match(card):
            raise ReportError("--card 형식 오류 — 작업판 카드 id(예 lrm-q5o.4)")
        rep["card"] = card
    if ws:
        if not card:
            raise ReportError("--ws 는 --card 와 함께 사용 — 담당 작업 공간은 카드 스레드 답을 전달할 곳")
        if not os.path.isabs(ws) or "\n" in ws or "," in ws:
            raise ReportError("--ws 형식 오류 — 한 줄 절대 경로(쉼표 없음). 예 ~/orca/workspaces/claude-config/feat-x")
        rep["ws"] = ws
    if broadcast:
        rep["broadcast"] = True
    if top:
        if kind != "decide" or thread:
            raise ReportError("--top 은 결정 카드(--kind decide)만, --thread 없이 — 결정 카드를 스레드 밖 새 메시지로 올리는 옵션")
        rep["top"] = True
    return rep


def origin_problem(rep: dict, auto: bool = False) -> str:
    """작업 번호도 출처 카드도 없는 보고면 원인·조치 문장, 아니면 ''.
    출처 카드: --card 또는 기능 허브(feat-, 기능 epic 의 '## 지시' 칸). 예외: 자동 감시기(--auto·예외 표 허브), 장부 파일이 없는 환경(검사 불가)"""
    if rep["task"] != NO_TASK or rep.get("card") or rep["hub"].startswith(FEATURE_HUB):
        return ""
    if auto or rep["hub"] in request_origin.exempt_hubs() or request_origin.load_tasks() is None:
        return ""
    return (f"--task {NO_TASK} — 어떤 사용자 요청에서 나온 일인지 모름. 조치: task_ledger.py list --hub {rep['hub']} 로 작업 번호를 찾아 --task 로 지정"
            f"(없으면 task_ledger.py add 로 원문 등록), 또는 --card 로 작업판 카드 지정. 사람 요청 없는 자동 보고는 hubs/report_task_exempt.tsv 에 허브 추가")


def report_id(rep: dict) -> str:
    """내용 해시. 시각은 넣지 않아 같은 내용이 중복으로 잡힘"""
    canon = json.dumps(rep, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(canon.encode("utf-8")).hexdigest()[:12]


def valid_record(d) -> bool:
    """sender 가 KeyError 없이 쓸 수 있는 레코드인가: 필수 필드·타입·형식, decide 카드 필드, 비밀 값 없음"""
    if not isinstance(d, dict):
        return False
    if not all(isinstance(d.get(k), str) and d[k].strip() for k in ("id", "hub", "task", "kind", "text")):
        return False
    files = d.get("files")  # make_report 는 항상 files 를 씀. 키가 없으면 손상 레코드
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files) or len(files) > MAX_FILES:
        return False  # 5개 상한은 접수 때만이 아니라 손으로 쓴 기록에도 적용
    if not hub_status.SLUG_RE.match(d["hub"]) or d["kind"] not in KINDS or not (d["task"] == NO_TASK or TASK_RE.match(d["task"])):
        return False
    if d["kind"] == "decide" and not all(isinstance(d.get(k), str) and d[k] for k in ("options", "recommend", "decision_id")):
        return False
    st = d.get("staged")  # 접수 때 만든 첨부 복사본. 키는 첨부 목록 안의 경로
    if st is not None and not (isinstance(st, dict) and all(k in files and isinstance(v, str) and v for k, v in st.items())):
        return False
    if d.get("no_doc") is not None and not isinstance(d["no_doc"], bool):
        return False
    if d.get("reversible") is not None and not isinstance(d["reversible"], str):
        return False
    if d.get("tier") is not None and not isinstance(d["tier"], str):
        return False
    if d.get("thread") is not None and not (isinstance(d["thread"], str) and TS_RE.match(d["thread"]) and d["kind"] in THREAD_KINDS):
        return False
    if d.get("card") is not None and not (isinstance(d["card"], str) and CARD_RE.match(d["card"]) and not d.get("thread")):
        return False
    if d.get("broadcast") is not None and d["broadcast"] is not True:
        return False
    if d.get("top") is not None and not (d["top"] is True and d["kind"] == "decide"):
        return False
    if d.get("ws") is not None and not (isinstance(d["ws"], str) and d["ws"].startswith("/") and d.get("card")):
        return False
    if "channel" in d:  # 알림 스크립트는 봇 DM 에만 게시함. 채널 지정 레코드는 엉뚱한 곳에 게시된 것으로 보이지 않게 격리
        return False
    return not has_secret(*[v for v in d.values() if isinstance(v, str)], *files)


def read_outbox(path: str, bad=None) -> list:
    """outbox → 보고 목록(기록 순서). 파일이 없으면 빈 목록. 개행으로 끝나지 않은 마지막 줄은 기록 중이거나 잘린 줄이라 읽지 않음.
    bad 가 목록이면 형식이 깨졌거나 필수 필드가 없는 줄의 원문을 모아 줌(호출자가 격리)"""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except FileNotFoundError:
        return []
    except OSError as err:
        raise ReportError(f"outbox 읽기 실패({err.strerror}) — LRM_REPORT_OUTBOX 경로·권한 확인", EXIT_IO)
    lines = raw.split("\n")[:-1]
    for ln in lines:
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            d = None
        if valid_record(d):
            out.append(d)
        elif bad is not None:
            bad.append(ln)
    return out


def repair_tail(path: str) -> None:
    """잠금 아래에서 호출. 개행 없이 끝난 마지막 줄이 있으면 줄 경계를 복구함.
    온전한 JSON 객체면 개행만 붙이고, 잘린 줄이면 <outbox>.corrupt 에 옮긴 뒤 outbox 에서 잘라냄. 복구가 안 되면 ReportError(종료 코드 1)"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return
    except OSError as err:
        raise ReportError(f"outbox 읽기 실패({err.strerror}) — LRM_REPORT_OUTBOX 경로·권한 확인", EXIT_IO)
    if not data or data.endswith(b"\n"):
        return
    cut = data.rfind(b"\n") + 1
    tail = data[cut:]
    try:
        whole = isinstance(json.loads(tail.decode("utf-8")), dict)
    except (ValueError, UnicodeDecodeError):
        whole = False
    try:
        if whole:
            with open(path, "ab") as f:
                f.write(b"\n")
                f.flush()
                os.fsync(f.fileno())
            return
        fd = os.open(path + ".corrupt", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "ab") as q:
            q.write(tail + b"\n")
            q.flush()
            os.fsync(q.fileno())
        os.truncate(path, cut)
    except OSError as err:
        raise ReportError(f"outbox 끝줄 복구 실패({err.strerror}) — 기록 안 함. {path} 끝의 잘린 줄을 직접 정리", EXIT_IO)
    sys.stderr.write(f"경고: outbox 끝의 잘린 줄 {len(tail)}바이트를 {path}.corrupt 로 옮김\n")


@contextlib.contextmanager
def locked(path: str):
    # 잠금 열기·flock 실패만 변환. 본문 예외까지 잡으면 원인이 '잠금 실패'로 가려짐
    with contextlib.ExitStack() as stack:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            lk = stack.enter_context(open(path + ".lock", "a"))
            fcntl.flock(lk, fcntl.LOCK_EX)
        except OSError as err:
            raise ReportError(f"outbox 잠금 실패({err.strerror}) — 작업 폴더 권한 확인", EXIT_IO)
        yield


def add(path: str, rep: dict, now: float, dry: bool, stage: bool = False) -> tuple:
    """(보고 dict, 새로 기록했나). 같은 id 가 이미 있으면 기록하지 않음.
    stage 면 새 기록일 때만 첨부를 복사해 staged 로 남김. id 는 복사 전 내용으로 정해 같은 보고의 중복 판정이 복사본 경로에 흔들리지 않음"""
    rep = {"id": report_id(rep), "at": int(now), **rep}
    with locked(path):
        if not dry:
            repair_tail(path)
        if any(r["id"] == rep["id"] for r in read_outbox(path)):
            return rep, False
        if not dry:
            if stage and rep["files"] and (staged := stage_files(path, rep["id"], rep["files"])):
                rep["staged"] = staged
            try:
                fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rep, ensure_ascii=False) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
            except OSError as err:
                raise ReportError(f"outbox 쓰기 실패({err.strerror}) — 폴더 권한·디스크 확인", EXIT_IO)
    return rep, True


STATE_SWITCH = "state"  # report_attach.tsv 의 상태 문서 줄 이름. off 면 --state-doc 무시·최종 결정 필수 첨부 끔
STATE_FILL = "-"  # --state-doc 와 함께 --text - 이면 본문을 상태 문서의 '바뀐 부분' 줄로 채움


def state_switch_on() -> bool:
    path = os.environ.get("LRM_REPORT_ATTACH") or os.path.join(HUB_DIR, "report_attach.tsv")
    with contextlib.suppress(OSError):
        with open(path, encoding="utf-8") as f:
            for ln in f:
                parts = ln.strip().split("\t")
                if len(parts) >= 2 and parts[0].strip() == STATE_SWITCH:
                    return parts[1].strip() != "off"
    return True


def is_final(kind: str, did: str, heads) -> bool:
    return kind == "decide" and any(str(did or "").startswith(h) for h in heads)


def state_doc(args, run=None) -> "tuple[str, list]":
    """기능 상태 문서를 최신으로 다시 만들고 (경로, 바뀐 부분 줄). 필요 없으면 ('', []).
    --state-doc 를 줬거나 최종 결정(검수·병합 준비) 카드면 붙임. 최종 결정은 문서를 못 만들면 거부"""
    import feature_state_doc as fsd
    conf = fsd.load_conf()
    heads = [h.strip() for h in conf["final_heads"].split(",") if h.strip()]
    final = is_final(args.kind, args.decision_id, heads) and bool(args.card)
    if not (args.state_doc or final) or not state_switch_on() or os.environ.get("LRM_STATE_DOC") == "off":
        return "", []
    if not args.card:
        raise ReportError("--state-doc 는 --card 와 함께 사용 — 어느 기능의 상태 문서인지 카드로 정함")
    gen = os.path.join(os.path.dirname(os.path.realpath(fsd.__file__)), "feature_state_doc.py")
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        (run or subprocess.run)(["python3", gen, args.card], stdin=subprocess.DEVNULL, capture_output=True, timeout=float(conf["regen_timeout_s"]))
    path = fsd.latest(args.card, conf)
    if not path:
        raise ReportError(f"기능 상태 문서 없음({fsd.epic_id(args.card)}) — python3 {gen} {args.card} 로 만든 뒤 다시 기록"
                          + (". 최종 결정 카드는 상태 문서 첨부 필수" if final else ""))
    if args.state_doc and args.kind == "info" and any(f.lower().endswith((".html", ".htm")) for f in args.files):
        raise ReportError("--state-doc 보고에 다른 html 첨부 — 중간보고는 상태 문서 1개로 대신함. 새 근거는 카드 코멘트(evidence: 줄)로 남기면 상태 문서에 실림")
    return path, fsd.changes(args.card, conf)


def state_doc_kick(card: str) -> None:
    """결정 카드 기록 뒤 상태 문서를 백그라운드로 다시 만듦(새 결정이 '결정할 것'에 실림). 실패는 무시"""
    if os.environ.get("LRM_STATE_DOC") == "off" or not card:
        return
    with contextlib.suppress(OSError, ImportError):
        import feature_state_doc as fsd
        subprocess.Popen(["python3", os.path.realpath(fsd.__file__), card], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


POLLER_LABEL = "ai.lrm.slackpoll"


def wake_poller(path: str) -> None:
    """결정 카드 접수 직후 폴러를 깨움(회차 사이 2분 대기를 없앰). 이미 도는 중이면 launchd 가 무시하고, 실패해도 다음 회차가 올림.
    기본 outbox 일 때만: 시험·복사 설치의 임시 outbox 가 실제 폴러를 깨우지 않게"""
    if os.path.realpath(path) != os.path.realpath(os.path.expanduser(f"~/.config/lrm-hubs/{OUTBOX_NAME}")):
        return
    with contextlib.suppress(OSError):
        subprocess.Popen(["/bin/launchctl", "kickstart", f"gui/{os.getuid()}/{POLLER_LABEL}"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def send_now() -> None:
    """기록 직후 전송기 1회. 잠금을 못 잡으면(busy) 다음 폴러 회차가 올림. 전송 실패·예외는 기록을 되돌리지 않고 안내만 출력(종료 코드 0)"""
    import report_sender  # 지연 import: report_sender 가 이 모듈을 import 함

    try:
        res = report_sender.run(report_sender.Conf())
    except Exception as err:  # noqa: BLE001 — 기록은 이미 끝났으므로 전송 오류가 호출자를 실패시키지 않음
        print(f"즉시 전송 건너뜀({type(err).__name__}) — 다음 폴러 회차에 올라감")
        return
    note = {"busy": "다른 전송기가 실행 중 — 다음 폴러 회차에 올라감", "halted": "전송 중단 — report_sender.py 오류 안내 확인"}.get(res["status"])
    print("즉시 전송: " + (note or f"전송 {res['sent']} · 실패 {res['failed']}" + (" — 실패분은 다음 회차에 재시도" if res["failed"] else "")))
    for ln in res["lines"]:
        print(ln)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"오류: {message} — --help 참고\n")
        sys.exit(EXIT_USAGE)


def build_parser() -> argparse.ArgumentParser:
    p = Parser(
        prog="hub_report.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="허브 진행 보고를 outbox 에 한 줄 기록. Slack 호출 없음 — report_sender.py 가 주제 스레드에 올림.",
        epilog="예:\n"
               "  hub_report.py add --hub ui-layer --task C0012 --kind done --text '버튼 정렬 수정 완료' --file docs/ui.html\n"
               "  hub_report.py add --hub ui-layer --task 없음 --kind info --text '리뷰 대기 중'\n"
               "  hub_report.py add --hub ui-layer --task C0012 --kind decide --no-doc --text $'알림 시각 정하기\\n배경: 알림 개편 중, 시각이 화면마다 달라 하나로 맞추려 함\\n용어: 푸시 — 앱 밖 알림' \\\n"
               "      --options '1=오전 9시 => 출근 전에 도착,2=오전 10시 => 업무 시작 뒤에 도착' --recommend 1 --decision-id D-0101\n"
               "  hub_report.py add --hub ui-layer --task 없음 --kind info --reply-to 1730790000.123456 --text 'Slack 질문 답: 원인은 캐시'\n"
               "  hub_report.py add --hub ci-hub --task 없음 --kind warn --thread 1730790000.123456 --text 'CI 실패 원인: 시험 X' --now\n"
               "  hub_report.py add --hub feat-mail --task 없음 --kind info --card lrm-q5o.4 --ws ~/orca/workspaces/claude-config/feat-x --text '시작: 작업 공간 열림'\n"
               "환경: LRM_HUB_DIR, LRM_REPORT_OUTBOX\n"
               "종료 코드: 0 기록(중복 무시 포함), 1 파일 읽기·쓰기 실패, 2 인자·입력 오류(비밀 값 포함)")
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    a = sub.add_parser("add", help="보고 1건 기록", description="보고 1건을 outbox 에 추가. 같은 내용은 무시(종료 코드 0).")
    a.add_argument("--hub", required=True, help="허브 slug(예 ui-layer)")
    a.add_argument("--task", required=True, help=f"작업 번호(예 T0012). '{NO_TASK}' 이면 LRM_TASK·장부에서 허브가 맡은 살아 있는 작업으로 채움")
    a.add_argument("--kind", required=True, metavar="|".join(KINDS), help="보고 종류")  # 값 검사는 make_report 가 함(비밀 검사 뒤)
    a.add_argument("--text", required=True, help=f"본문 {MAX_LINES}줄·{MAX_CHARS}자 이내. decide 는 첫 줄이 결정 제목이고 '배경:'·'용어:' 줄 필수({decide_card.MAX_LINES}줄·{decide_card.MAX_CHARS}자 이내)")
    a.add_argument("--file", action="append", default=[], dest="files", help="Slack 에 첨부할 문서·이미지·영상 경로(반복 가능, 최대 5개). 본문에 경로만 쓰지 않음")
    a.add_argument("--options", help="(decide) '1=문구 => 고르면 달라지는 점,2=문구 => …' — 결과 칸 필수")
    a.add_argument("--recommend", help="(decide) 추천 번호")
    a.add_argument("--decision-id", help="(decide) 결정 번호 D-영문·숫자")
    a.add_argument("--reversible", help="(decide) 쉬움|보통|어려움")
    a.add_argument("--tier", help="(decide) 결정 등급 auto|proceed|block. auto 는 카드 없이 추천안 진행·묶음 보고, proceed 는 카드를 보내고 추천안으로 먼저 진행. 상한은 hubs/decide_tiers.tsv")
    a.add_argument("--thread", "--reply-to", dest="thread", help="봇 DM 안의 기존 Slack 스레드 ts(숫자.숫자)에 답글로 올림(채널 지정 불가). info·done·warn 만. 하달문 '답할 곳: thread <ts>' 의 ts 를 씀. 진행 스레드 한 줄은 생략")
    a.add_argument("--card", help="작업판 카드 id. 그 카드의 Slack 스레드 답글로 올라감(스레드는 카드의 첫 보고 때만 열림). decide 도 그 스레드 안에 올라감. --thread 와 함께 쓰지 않음")
    a.add_argument("--broadcast", action="store_true", help=f"스레드 답글을 DM 목록에도 보이게 함. 사용자가 봐야 하는 진행 보고(확인·검수 요청)에 사용. {'·'.join(BROADCAST_KINDS)} 는 주지 않아도 보임")
    a.add_argument("--top", action="store_true", help="(decide 전용) 결정 카드를 스레드 안이 아니라 새 메시지로 올림. 사용자가 '새 메시지로 올려'라고 했을 때만. --card·--ws 는 그대로 줘서 답이 이 세션으로 오게 함")
    a.add_argument("--ws", help="(--card 와 함께) 담당 작업 공간 절대 경로. 카드 스레드 답을 그 작업 공간 세션에 전달하는 근거")
    a.add_argument("--state-doc", action="store_true", help="(--card 필요) 기능 상태 문서 최신판 1개를 다시 만들어 첨부. --text - 면 본문을 '바뀐 부분' 3줄로 채움. "
                   "info 는 다른 html 을 같이 붙이지 않음. 최종 결정(hubs/state_doc.tsv final_heads)은 주지 않아도 붙음. 끄기: report_attach.tsv 'state off'")
    a.add_argument("--no-doc", action="store_true", help="(decide) 근거 문서 없는 결정임을 명시. decide 는 --file 없이는 이게 있어야 기록됨")
    a.add_argument("--now", action="store_true", help="기록 직후 전송기를 1회 실행. 다른 전송기가 돌고 있으면 다음 폴러 회차가 올림")
    a.add_argument("--dry-run", action="store_true", help="쓰지 않고 기록될 보고만 출력")
    a.add_argument("--auto", action="store_true", help="자동 감시기용: 내부 용어를 감쌀 때 stderr 안내를 내지 않음. 사람이 쓰는 보고에는 쓰지 않음")
    a.add_argument("--json", action="store_true", help="결과를 JSON 한 줄로 출력")
    ck = sub.add_parser("check-text", help="본문(표준 입력)의 로컬 경로·첨부 파일 검사", description="알림 스크립트가 부르는 검사. 본문에 로컬 문서·이미지·영상 경로가 있는데 같은 파일이 첨부로 오지 않거나 첨부가 민감 파일이면 종료 코드 2.")
    ck.add_argument("--attached", action="append", default=[], help="이 메시지가 첨부하거나 같은 보고에서 따로 첨부하는 파일(반복 가능)")
    ck.add_argument("--kind", help="알림 종류. decide 카드 자체에는 결정 번호 언급 판정을 하지 않음")
    ck.add_argument("--hub-dir", help="보낸 카드 기록(slack-sent.jsonl)·답 기록이 있는 작업 폴더(기본 LRM_HUB_DIR)")
    dc = sub.add_parser("check-decide", help="결정 카드 필수 항목 검사(본문은 표준 입력)", description="알림 스크립트가 부르는 검사. 본문에 '배경:'·'용어:' 줄이 없거나 --options 에 선택지 결과가 없으면, D-RDY 카드에 '로컬 QA:' 줄이 없으면 종료 코드 2.")
    dc.add_argument("--decision-id", help="있으면 이미 다른 질문에 쓰인 번호인지도 검사")
    dc.add_argument("--options", help="있으면 선택지마다 결과 칸도 검사. 없으면 본문만(--choices 카드)")
    dc.add_argument("--attached", action="append", default=[], help="같은 카드에 붙는 파일(반복 가능). D-RDY 카드의 로컬 QA 줄이 녹화 첨부로 인정됨")
    sub.add_parser("bullet-body", help="결정 카드 본문 양식(표준 입력 → 표준 출력)", description="알림 스크립트가 직접 호출 카드 본문에 쓰는 줄 양식.")
    ls = sub.add_parser("list", help="outbox 목록", description="outbox 의 보고를 기록 순서로 출력.")
    ls.add_argument("--json", action="store_true", help="JSON 배열로 출력")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    path = outbox_path()
    try:
        if args.cmd == "add":
            if args.task == NO_TASK and (guess := request_origin.guess_task(args.hub)):
                sys.stderr.write(f"작업 번호 자동: {guess} — 장부에서 허브 {args.hub} 가 맡은 작업. 다르면 --task 로 지정\n")
                args.task = guess
            doc, changed = state_doc(args)
            if doc:
                if args.text.strip() == STATE_FILL:
                    args.text = "\n".join(changed) or "상태 문서 갱신"
                if os.path.abspath(doc) not in (os.path.abspath(os.path.expanduser(f)) for f in args.files):
                    args.files.append(doc)
            elif args.text.strip() == STATE_FILL:
                raise ReportError("--text - 는 --state-doc 와 함께만 — 상태 문서의 바뀐 부분으로 본문을 채우는 표시")
            rep = make_report(args.hub, args.task, args.kind, args.text, args.files,
                              args.options, args.recommend, args.decision_id, args.reversible, args.thread, args.no_doc, args.card, os.path.expanduser(args.ws) if args.ws else None, args.broadcast, args.top, strict=not args.auto, tier=args.tier)
            if why := origin_problem(rep, args.auto):
                if rep["kind"] in ORIGIN_KINDS:
                    raise ReportError(why)
                sys.stderr.write(f"경고: {why}\n")
            rep["files"] = [resolve_file(f) for f in rep["files"]]
            for f in rep["files"]:
                if why := file_problem(f):
                    sys.stderr.write(f"경고: --file {f} 첨부 불가({why}) — 기록은 하고 전송기가 '첨부 실패' 한 줄을 남김\n")
            if why := line_gaps_split(rep["text"], args.kind)[1]:
                sys.stderr.write(f"경고: {why}\n")
            if found := unattached_paths(rep["text"], rep["files"]):
                sys.stderr.write(f"경고: 본문에 로컬 경로({', '.join(found[:3])})만 있고 --file 첨부 없음 — 사용자는 경로를 열 수 없음. --file 로 첨부\n")
            rep, fresh = add(path, rep, time.time(), args.dry_run, stage=True)
            if args.json:
                print(json.dumps({"id": rep["id"], "added": fresh and not args.dry_run, "duplicate": not fresh}, ensure_ascii=False))
            elif not fresh:
                print(f"중복 무시: {rep['id']} — 같은 내용이 이미 기록됨")
            else:
                print(("[dry-run] " if args.dry_run else "") + f"기록: {rep['id']} {rep['hub']} {rep['task']} {rep['kind']}")
            if args.now and not args.dry_run:
                send_now()
            elif args.kind == "decide" and fresh and not args.dry_run:
                wake_poller(path)
            if args.kind == "decide" and fresh and not args.dry_run:
                state_doc_kick(args.card or "")
        elif args.cmd == "bullet-body":
            sys.stdout.write(bullet_body(sys.stdin.read()))
        elif args.cmd == "check-decide":
            body = sys.stdin.read()
            if why := decide_card.problem(body, args.options, args.decision_id, args.attached):
                raise ReportError(why)
            if args.decision_id:
                reuse_check(args.decision_id, decide_card.first_line(body))
        elif args.cmd == "check-text":
            for f in args.attached:
                if why := secret_file_problem(f):
                    raise ReportError(f"첨부 거부 — {why}")
            body = sys.stdin.read()
            if why := path_problem(body, args.attached):
                raise ReportError(why)
            if args.kind != "decide":  # 표준 출력 규약: 'link<TAB>카드 ts<TAB>번호' 열린 카드 링크 요청, 'warn<TAB>문장' 닫힌 결정 경고
                links, warns = mention_check(body, args.hub_dir or "")
                for ts, did in links:
                    print(f"link\t{ts}\t{did}")
                for w in warns:
                    print(f"warn\t{w}")
        else:
            rows = read_outbox(path)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                for r in rows:
                    print(f"{r['id']}\t{r['hub']}\t{r['task']}\t{r['kind']}\t{r['text'].splitlines()[0]}")
    except ReportError as err:
        sys.stderr.write(f"오류: {err}\n")
        return err.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
