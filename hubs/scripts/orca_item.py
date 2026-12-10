#!/usr/bin/env python3
"""Orca 봇 항목 보고 헬퍼. hub_report 의 Slack 전송을 대신해 `orca bot item` 으로 보고·결정을 남김.

주제 하나(카드 → 작업 번호 → 허브 순) = 항목 하나. 주제 → 항목 id 는 <작업 폴더>/orca-items.json 에 기억함.
info·done·warn·block → 항목 댓글, decide → 항목을 needs-you 로 바꾸고 --ask·--option 으로 선택지 질문.
결정 기한(12-03, pstack never-block-on-the-human): 상한이 block 이 아닌 결정(되돌리기 쉬움·보통)은 질문에 기한·기본안을 적고
  orca-deadlines.json 에 남김. expire 가 기한 지난 것을 추천안으로 진행 기록(항목 댓글·작업 공간 decisions.tsv). block(병합·ready·삭제·외부 게시)은 기한 없음.
  tier auto 결정은 질문 없이 댓글로 진행 기록만.
항목 쓰기는 봇 채팅 실행 안에서만 됨 → '통합' 봇 자동화가 precheck(pending) 뒤 drain 을 부름.
진행 칸(12-09): item_progress collect 가 바뀐 기능 현황만 대기 표에 넣고, 기능 항목 봇의 drain 이 그 칸을 항목 설명에 씀.
흐름(--stream): values.env FEATURE_BOT 이 있으면 기능 허브(feat-*) 보고는 feature 흐름 → 그 봇의 자동화가 옮김(12-02).
  흐름마다 주제 표·옮긴 위치를 따로 둠(항목 id 가 봇마다 다름).
환경: ORCA_BIN orca 실행 파일(시험은 가짜로 교체) · LRM_HUB_DIR 작업 폴더 · LRM_FEATURE_BOT FEATURE_BOT 재정의(빈 값 = 끔)
종료 코드: 0 성공, 1 orca 호출 실패, 2 인자 오류
"""
from __future__ import annotations  # 시스템 python3 3.9(자동화 precheck)에서 `X | None` 주석 허용

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 같은 폴더의 hub_report·decide_card·local_values

MAIN_BOT = "통합"
DEADLINES = "orca-deadlines.json"  # 기한 있는 결정 {항목 id: {did, default, label, due, ws, hub}}
WAITS = "orca-waits.json"  # 기한 없는 결정의 대기 경고 시각 {항목 id: {did, due, hub, text}}
FAIL_BACKOFF_S = 1800  # 실패한 줄을 다시 시도하기까지 쉬는 시간
FAIL_LIMIT = 2  # 같은 줄이 이만큼 실패하면 재시도를 접고 오너 확인 항목 1건
CLOSED = ("done", "canceled")
FEATURE_HUB = "feat-"  # 기능 코디네이터 허브 이름 앞부분
APPROVAL_TOPIC = "approval:"  # approval_request.TOPIC 과 같은 값
# 알림 줄(create_worker_ws·feature_open·release_ws 가 남김): 항목을 새로 만들지 않고 기능 항목 댓글로만(12-07, 알림 항목이 목록을 덮음)
NOTICES = ("작업 공간 시작", "기능 시작", "끝. 이후 답은")
FEATURE_END = "기능 마무리"  # feature_close 마무리 보고. 기능 항목을 닫고 딸린 카드 항목을 정리
# 흐름 → (주제 → 항목 id 표, 옮긴 위치). 위치 = 다음에 볼 outbox 줄 번호. 한 줄 옮긴 뒤에만 그 줄 다음으로 늘림
STREAMS = {
    "main": ("orca-items.json", "orca-drain.json"),
    "feature": ("orca-items-feature.json", "orca-drain-feature.json"),
}


class ItemError(Exception):
    pass


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))


def map_path(stream: str = "main") -> str:
    return os.path.join(hub_dir(), STREAMS[stream][0])


def feature_bot() -> str:
    """기능 허브 보고를 받을 봇 이름. 빈 값이면 통합 봇이 모두 받음"""
    import local_values

    return local_values.get("FEATURE_BOT", env="LRM_FEATURE_BOT")


def bot_of(stream: str) -> str:
    return feature_bot() if stream == "feature" else MAIN_BOT


def run(args: list) -> dict:
    """orca 호출 → JSON 결과. ok=false·비JSON 은 ItemError"""
    cmd = [os.environ.get("ORCA_BIN", "orca"), "bot", "item", *args, "--json"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ItemError(f"orca 실행 실패({type(err).__name__}) — Orca 앱 실행·PATH 확인")
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        raise ItemError(f"orca 응답 해석 실패(종료 {out.returncode}) — {out.stderr.strip()[:200]}")
    if not data.get("ok", out.returncode == 0):
        raise ItemError(f"orca 오류 — {(data.get('error') or {}).get('message', out.stderr.strip())[:200]}")
    return data.get("result", data)


def _item_id(res: dict, stream: str = "main") -> str:
    item = res.get("item", res)
    iid = (item.get("uid") or item.get("id")) if isinstance(item, dict) else None  # 실제 응답은 item.uid
    if not iid:
        raise ItemError(f"orca 응답에 항목 id 없음 — `orca bot item list --bot {bot_of(stream)}` 으로 확인")
    return iid


@contextlib.contextmanager
def _locked_map(stream: str = "main"):
    with _locked(STREAMS[stream][0]) as data:
        yield data


@contextlib.contextmanager
def _locked(name: str):
    os.makedirs(hub_dir(), exist_ok=True)
    path = os.path.join(hub_dir(), name)
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)


def add(title: str, description: str = "", stream: str = "main") -> str:
    """봇 채팅 실행 안에서만 됨(Orca 규칙: 항목은 봇이 자기 채팅에서 씀)"""
    args = ["add", "--title", title[:120], "--status", "in-progress"]
    if description:
        args += ["--description", description]
    return _item_id(run(args), stream)


def ensure(topic: str, title: str, stream: str = "main", description: str = "") -> str:
    """주제의 항목 id. 없으면 만들어 기억함"""
    with _locked_map(stream) as m:
        if iid := m.get(topic):
            return iid
        iid = m[topic] = add(title, description, stream=stream)
        return iid


NAMES = "orca-feature-names.json"  # 기능 허브 → 한글 이름. '기능 시작: `<이름>`' 줄이 지날 때 기억
START_RE = re.compile(r"^기능 시작: `([^`]+)`")
PR_LINE_RE = re.compile(r"^PR: ([\w.\-]+/([\w.\-]+))#(\d+) 「([^」]+)」", re.M)
# 제목에서 뺄 내부 기호: 결정 번호(D-…)·작업판 카드(lrm-…)·티켓 괄호 앞뒤 공백
CODE_RE = re.compile(r"\bD-[A-Z0-9]{2,}\b|\b[a-z]{2,5}-[a-z0-9]{3,}(?:\.\d+)*\b")
REF_HUB = "허브: "  # 항목 설명의 참고 칸. item_answer.py 가 이 표시로 코디네이터를 찾음


def feature_name(hub: str, text: str = "") -> str:
    """기능 허브의 한글 이름. 기억이 없으면 slug 를 띄어 씀"""
    with _locked(NAMES) as names:
        if m := START_RE.match(text or ""):
            names[hub] = m.group(1)
        return names.get(hub) or hub[len(FEATURE_HUB):].replace("-", " ")


def plain_title(rep: dict, first: str) -> str:
    """'<기능 이름>: <무슨 일>'. 앞 40자에 핵심, 120자 안. 내부 기호는 설명(참고 칸)으로"""
    hub = str(rep.get("hub", ""))
    work = " ".join(CODE_RE.sub("", first).replace("`", "").split()).strip(" —-:")
    if m := PR_LINE_RE.search(str(rep.get("text", ""))):  # 훅 승인 요청: '<저장소> PR #n 병합 승인: <PR 제목>'
        return f"{m.group(2)} {work}: {m.group(4)}"[:120]
    name = feature_name(hub, first) if hub.startswith(FEATURE_HUB) else hub
    return f"{name}: {work or first}"[:120]


def reference(rep: dict, topic: str) -> str:
    refs = [f"{REF_HUB}{rep.get('hub', '')}", f"주제: {topic}"]
    if rep.get("ws"):
        refs.append(f"작업 공간: {os.path.basename(str(rep['ws']).rstrip('/'))}")
    if rep.get("decision_id"):
        refs.append(f"결정: {rep['decision_id']}")
    return "참고\n" + "\n".join(f"- {r}" for r in refs)


def comment(iid: str, text: str, files=()) -> None:
    args = ["comment", iid, "--text", text]
    for f in files:
        args += ["--file", f]
    run(args)


def ask(iid: str, question: str, options: list, recommended: int = 0, body: str = "", files=()) -> None:
    """options: [(문구, 설명)]. 항목을 needs-you 로 바꾸며 선택지 질문을 담"""
    import item_asked

    if done := _answered(iid, question):  # 같은 질문에 답이 있으면 다시 걸지 않음(12-09 항목 453 재게시)
        comment(iid, f"이미 답한 질문이라 다시 묻지 않음: {item_asked.norm(question)} → \"{done[:120]}\"")
        return
    args = ["set", iid, "--status", "needs-you", "--ask", question]
    for label, detail in options:
        args += ["--option", f"{label} | {detail}" if detail else label]
    if recommended:
        args += ["--recommended", str(recommended)]
    if body:
        args += ["--comment", body]
        for f in files:
            args += ["--file", f]
    run(args)


def _answered(iid: str, question: str) -> str:
    """항목에서 같은 질문의 오너 답. 조회 실패는 빈 값(묻기를 막지 않음)"""
    import item_asked

    try:
        return item_asked.answer_of(item_asked.events_of(iid, lambda a: run(["show", *a])), question)
    except (ItemError, OSError, ValueError):
        return ""


def deadline_of(rep: dict) -> int:
    """기한(분). 0 = 사람 답을 기다림. 규칙은 decide_tiers.tsv 한 곳(decide_tier.deadline_min)"""
    import decide_tier

    if rep.get("tier") == "block":
        return 0
    return decide_tier.deadline_min(rep.get("decision_id", ""), rep.get("reversible") or "")


def log_decision(rep: dict, num: int, label: str, how: str) -> None:
    """작업 공간 decisions.tsv(decision-log 스킬 양식)에 한 줄. 작업 공간을 모르면 건너뜀"""
    ws = rep.get("ws") or ""
    if not ws or not os.path.isdir(ws):
        return
    path = os.path.join(ws, "decisions.tsv")
    head = not os.path.exists(path)
    clean = lambda v: str(v).replace("\t", " ").replace("\n", " ")
    with open(path, "a", encoding="utf-8") as f:
        if head:
            f.write("시각\t무엇\t왜\t근거\t결과\t되돌리기\n")
        f.write("\t".join(clean(v) for v in (
            time.strftime("%Y-%m-%dT%H:%M:%S"), f"{rep.get('decision_id') or rep.get('did')} {num}번({label})",
            how, rep.get("text", "")[:120], "진행", "창에 다른 안 지시")) + "\n")


def due(now: float | None = None, name: str = DEADLINES) -> list:
    """기한 지난 결정 [(항목 id, 기록)]. name=WAITS 면 대기 경고 시각이 지난 것"""
    now = time.time() if now is None else now
    try:
        with open(os.path.join(hub_dir(), name), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [(iid, d) for iid, d in data.items() if d.get("due", 0) <= now]


def expire(now: float | None = None) -> tuple:
    """기한 지난 결정을 기본안으로 진행 기록. 반환 (처리 수, 실패 사유)"""
    done = 0
    for iid, d in due(now):
        if d.get("text") and _answered(iid, d["text"]):  # 오너가 이미 답함: 기본안으로 덮지 않음
            with _locked(DEADLINES) as dl:
                dl.pop(iid, None)
            continue
        try:
            run(["set", iid, "--status", "in-progress", "--comment",
                 f"기한 지나 {d['did']} {d['default']}번({d['label']})으로 진행함. 다른 안이면 코디네이터 창에 지시"])
        except ItemError as err:
            return done, f"{iid}: {err}"
        log_decision(d, d["default"], d["label"], "기한 지나 기본안")
        with _locked(DEADLINES) as dl:
            dl.pop(iid, None)
        done += 1
    for iid, d in due(now, WAITS):
        if d.get("text") and _answered(iid, d["text"]):
            with _locked(WAITS) as wl:
                wl.pop(iid, None)
            continue
        hours = int((time.time() if now is None else now) - d["asked"]) // 3600
        try:
            comment(iid, f"[대기 경고] {d['did']} 답이 {hours}시간째 없음. {d['hub']} 허브가 이 답을 기다리며 멈춰 있을 수 있음 — 이미 답했으면 무시")
        except ItemError as err:
            return done, f"{iid}: {err}"
        with _locked(WAITS) as wl:
            wl.pop(iid, None)
        done += 1
    return done, ""


def is_notice(rep: dict) -> bool:
    return rep.get("kind") == "info" and bool(rep.get("card")) and str(rep.get("text", "")).startswith(NOTICES)


def feature_topic(card: str) -> str:
    """하위 카드(lrm-x.3)의 기능 카드(lrm-x) 주제"""
    return f"card:{card.split('.', 1)[0]}"


def close_feature(epic: str, stream: str, hub: str = "") -> int:
    """기능 마무리: 기능 항목(hub:<허브>)·옛 카드 항목(card:<epic>.*) 완료 처리. 반환 정리한 수.
    카드 주제는 표에서 빼고, 기능 주제는 남겨 뒤 보고가 닫힌 항목 댓글로 감(다시 안 만듦).
    이미 닫힌 항목·남의 항목 오류는 건너뜀(마무리 자체를 막지 않음)"""
    top = feature_topic(epic)
    with _locked_map(stream) as m:
        mine = {t: i for t, i in m.items() if t == top or t.startswith(top + ".") or (hub and t == f"hub:{hub}")}
    n = 0
    for topic, iid in mine.items():
        with contextlib.suppress(ItemError):
            run(["done", iid, "--note", "기능 마무리(PR 병합)로 함께 정리"])
            n += 1
    with _locked_map(stream) as m:
        for topic in mine:
            if not topic.startswith("hub:"):
                m.pop(topic, None)
    return n


def is_feature(rep: dict) -> bool:
    return str(rep.get("hub", "")).startswith(FEATURE_HUB) and not rep.get("topic")


def topic_of(rep: dict) -> str:
    if rep.get("topic"):  # 훅 승인 요청(approval:<결정 번호>): 요청마다 항목 하나, 답을 훅이 이 주제로 찾음
        return str(rep["topic"])
    if is_feature(rep):  # 기능 허브는 카드·작업과 상관없이 기능당 항목 하나. 옛 card:/task: 항목은 표에 그대로 둠
        return f"hub:{rep['hub']}"
    if rep.get("card"):
        return f"card:{rep['card']}"
    if rep.get("task") and rep["task"] != "없음":
        return f"task:{rep['task']}"
    return f"hub:{rep['hub']}"


def mobile_view(rep: dict) -> tuple:
    """(첨부, 본문). 문서는 휴대폰에서 바로 보이게 이미지 미리보기로 바꿔 붙이고, 원본 HTML·PDF 등은 경로 줄로만 남김.
    봇 실행이 보호 폴더 원본을 못 읽을 수 있어 접수 때 복사본(staged)을 우선 씀"""
    import doc_preview
    import hub_report

    files = rep.get("files") or []
    if not files:
        return [], rep["text"]
    staged = rep.get("staged") or {}
    stage = os.path.join(hub_report.stage_dir(_outbox()), rep.get("id") or "x")
    shown, gone = {}, []
    for i, f in enumerate(files):
        path = _readable(f, staged.get(f, ""), os.path.join(stage, str(i), os.path.basename(f)))
        if path:
            shown[staged[f] if _readable(staged.get(f, "")) else path] = path
        else:
            gone.append(f)
    out = os.path.join(stage, "preview")
    os.makedirs(out, exist_ok=True)
    images, links = doc_preview.previews(list(shown), out)
    text = rep["text"] + "".join(f"\n원본: {shown.get(link, link)}" for link in links)
    text += "".join(f"\n첨부 없음: {os.path.basename(f)}" for f in gone)
    return [i for i in images if os.path.isfile(i)], text


def _readable(*paths) -> str:
    """처음으로 읽을 수 있는 경로, 없으면 "". 원본 작업 공간이 지워지면 orca 가 본문 경로를 못 읽고 실패해 큐 전체가 멈춤"""
    for p in paths:
        if p and os.path.isfile(os.path.expanduser(p)):
            return p
    return ""


def status_of(iid: str) -> str:
    item = run(["show", iid])
    item = item.get("item", item)
    return str(item.get("status", "")) if isinstance(item, dict) else ""


def deliver(rep: dict, stream: str = "main") -> str:
    """hub_report 보고 dict → Orca 항목. 대상 항목이 닫혔으면 새 항목을 만들어 다시 붙임. 반환 항목 id.
    기능 항목이 닫혔으면 새로 만들지 않고 닫힌 항목에 댓글(결정만 새 항목)"""
    if is_feature(rep) and rep.get("kind") == "decide":
        _forget_closed(topic_of(rep), stream)
    try:
        return _deliver(rep, stream)
    except ItemError:
        topic = topic_of(rep)
        with _locked_map(stream) as m:
            old = m.get(topic)
        if not old:
            raise
        try:
            closed = status_of(old) in CLOSED
        except ItemError:
            closed = False
        if not closed:
            raise
        if is_feature(rep) and rep.get("kind") != "decide":
            files, text = mobile_view(rep)
            comment(old, f"[{rep['kind']}] {text}", files)
            return old
        with _locked_map(stream) as m:  # 닫힌 항목은 기억에서 빼 ensure 가 새로 만듦
            if m.get(topic) == old:
                del m[topic]
        iid = _deliver(rep, stream)
        with contextlib.suppress(ItemError):
            comment(iid, f"이전 항목 {old} 이 닫혀 있어 새 항목으로 이어 붙임")
        return iid


def _forget_closed(topic: str, stream: str) -> None:
    """닫힌 항목을 주제 표에서 뺌(결정은 새 항목에서 물음)"""
    with _locked_map(stream) as m:
        old = m.get(topic)
    if not old:
        return
    try:
        closed = status_of(old) in CLOSED
    except ItemError:
        return
    if closed:
        with _locked_map(stream) as m:
            if m.get(topic) == old:
                del m[topic]


def _deliver(rep: dict, stream: str = "main") -> str:
    import decide_card  # 지연 import: CLI 단독 실행 때 불필요

    if is_notice(rep):
        if str(rep.get("hub", "")).startswith(FEATURE_HUB):  # '기능 시작: `<이름>`' 은 알림이어도 한글 이름을 기억(뒤 항목 제목용)
            feature_name(rep["hub"], rep["text"].split("\n", 1)[0])
        with _locked_map(stream) as m:
            iid = m.get(topic_of(rep)) if is_feature(rep) else m.get(feature_topic(rep["card"]))
        if iid:
            comment(iid, f"[알림] {mobile_view(rep)[1]}")
        return iid or ""  # 기능 항목이 아직 없으면 버림(알림만으로 항목을 만들지 않음)
    topic = topic_of(rep)
    first = rep["text"].split("\n", 1)[0]
    iid = ensure(topic, plain_title(rep, first), stream, reference(rep, topic))
    files, text = mobile_view(rep)
    if rep["kind"] == "decide":
        rows = decide_card.options(rep["options"])
        rec = int(rep.get("recommend") or 0)
        label = next((lb for n, lb, _ in rows if n == str(rec)), "")
        import approval_tier

        tier = approval_tier.grade(rep.get("decision_id", ""), rep["text"])
        if rep.get("tier") == "auto" or (rec and tier == approval_tier.AUTO):
            comment(iid, f"[자동 진행] {rep['decision_id']} {rec}번({label}) — 되돌리려면 창에 지시\n{text}", files)
            log_decision(rep, rec, label, "auto(질문 없이 추천안)")
            approval_tier.log_auto(rep.get("decision_id", ""), first, "추천안 자동 진행")
            return iid
        mins = deadline_of(rep)
        if not mins and not approval_tier.slot():  # 사장님 승인 건은 12:00·18:00 결재 묶음 때만 알림. 그 밖엔 질문을 댓글로 두고 묶음에 실음
            opts = [f"{n}={lb}" for n, lb, _ in rows]
            comment(iid, f"[결재 대기] {rep['decision_id']} {first}\n선택지: {', '.join(opts)} — 이 항목에 번호로 답\n{text}", files)
            approval_tier.defer(iid, rep.get("decision_id", ""), first, opts)
            return iid
        question = first
        if mins and rec:
            due = time.time() + mins * 60
            question = f"{first} (기한 {time.strftime('%m-%d %H:%M', time.localtime(due))}, 답 없으면 {rec}번)"
            with _locked(DEADLINES) as dl:
                dl[iid] = {"did": rep["decision_id"], "default": rec, "label": label, "due": due,
                           "ws": rep.get("ws") or "", "hub": rep.get("hub", ""), "text": first}
        else:
            import decide_tier

            warn = decide_tier.wait_warn_min()
            if warn:
                now = time.time()
                with _locked(WAITS) as wl:
                    wl[iid] = {"did": rep["decision_id"], "asked": now, "due": now + warn * 60, "hub": rep.get("hub", ""), "text": first}
        body = f"{rep['decision_id']}\n{text}"
        ask(iid, question, [(lb, res) for _, lb, res in rows], rec, body, files)
    else:
        comment(iid, f"[{rep['kind']}] {text}", files)
        if rep["kind"] == "done" and rep.get("card") and first.startswith(FEATURE_END):
            close_feature(rep["card"], stream, str(rep.get("hub", "")))
    return iid


def wait_note(until: str, waker: str, due: str) -> str:
    """대기 사유 세 칸(조건·깨울·마감). 형식은 훅 item-wait-guard(lib/wait_reason.py)가 같은 것을 검사"""
    return f"조건: {until} · 깨울: {waker} · 마감: {due}"


def wait(iid: str, until: str, waker: str, due: str, handoff: str = "", bot: str = "") -> None:
    """항목을 Waiting 으로. handoff 면 상대 봇 항목과 서로 번호를 댓글로 연결(봇 간 넘김 추적)"""
    if not (until.strip() and waker.strip() and due.strip()):
        raise ItemError("대기 사유 세 칸(--until 조건·--waker 깨울 장치 id·--due 마감) 모두 필요")
    note = wait_note(until, waker, due)
    if handoff:
        note += f" · 넘김: {bot + ' ' if bot else ''}항목 {handoff}"
    run(["set", iid, "--status", "waiting", "--note", note])
    if handoff:
        comment(iid, f"[넘김] {bot + ' ' if bot else ''}항목 {handoff} 에 넘기고 대기. 상대 항목이 끝나면 이 항목을 깨움")
        with contextlib.suppress(ItemError):  # 남의 봇 항목 댓글은 Orca 가 막을 수 있음. 이쪽 연결은 남김
            comment(handoff, f"[넘김] 항목 {iid} 이 이 항목 결과를 기다림. 끝나면 항목 {iid} 에 알림")


def _outbox() -> str:
    import hub_report

    return hub_report.outbox_path()


def _pos_path(stream: str) -> str:
    return os.path.join(hub_dir(), STREAMS[stream][1])


def _pos(stream: str = "main") -> int:
    try:
        with open(_pos_path(stream), encoding="utf-8") as f:
            return int(json.load(f)["done"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _set_pos(n: int, stream: str = "main") -> None:
    path = _pos_path(stream)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"done": n}, f)
    os.replace(path + ".tmp", path)


def _is_feature(i: int, rep: dict, on: bool, start: int) -> bool:
    """feature 흐름 몫인지. 켜져 있으면 feat-* 전부, 꺼져 있으면 feature 흐름이 이미 지난 줄만(통합 봇에 다시 안 보냄).
    훅 승인 요청(approval:)도 켜져 있으면 feature 흐름: 통합 봇이 없는 컴퓨터에서 main 흐름은 아무도 옮기지 않음(12-09 D-MRG336)"""
    mine = str(rep.get("hub", "")).startswith(FEATURE_HUB) or str(rep.get("topic", "")).startswith(APPROVAL_TOPIC)
    return mine and (on or i < start)


def pending(stream: str = "main") -> list:
    """이 흐름이 아직 옮기지 않은 outbox 기록 [(줄 번호, 보고)]"""
    import hub_report

    on = bool(feature_bot())
    if on and not os.path.exists(_pos_path("feature")):
        _set_pos(_pos("main"), "feature")  # 켠 시점 고정: 그 앞 기능 보고는 통합 봇이 이미 옮김
    start = _pos("feature")  # 없으면 0: 한 번도 안 켠 컴퓨터는 feat-* 도 통합 봇 몫
    pos, mine = _pos(stream), stream == "feature"
    recs = hub_report.read_outbox(_outbox())
    return [(i, r) for i, r in enumerate(recs) if i >= pos and _is_feature(i, r, on, start) == mine]


def _fail_path(stream: str) -> str:
    return os.path.join(hub_dir(), f"orca-drain-fail-{stream}.json")


def _fails(stream: str) -> dict:
    """실패한 줄 {줄 번호(문자열): {n 실패 횟수, at 마지막 실패 시각, why}}"""
    try:
        with open(_fail_path(stream), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d.get("lines", {}) if isinstance(d.get("lines"), dict) else {}


def _set_fails(fails: dict, stream: str) -> None:
    path = _fail_path(stream)
    if not fails:
        with contextlib.suppress(OSError):
            os.remove(path)
        return
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"lines": fails}, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def retries(stream: str = "main", now: float | None = None) -> list:
    """다시 시도할 때가 된 실패 줄 번호(FAIL_BACKOFF_S 지난 것)"""
    now = time.time() if now is None else now
    return sorted(int(k) for k, v in _fails(stream).items() if now - float(v.get("at", 0)) >= FAIL_BACKOFF_S)


def backoff(stream: str = "main", now: float | None = None) -> bool:
    """남은 일이 쉬는 중인 실패 줄뿐이면 True. precheck 가 대화를 다시 열지 않게 함(Orca 꺼짐 등 2분마다 빈 대화 방지)"""
    return bool(_fails(stream)) and not pending(stream) and not retries(stream, now)


def _escalate(i: int, rep: dict, why: str, stream: str) -> None:
    """같은 줄 FAIL_LIMIT 회 실패 → 오너 확인 항목 1건. 이것도 실패하면 조용히 둠(다음 줄을 막지 않음)"""
    title = f"[확인] 보고 옮기기 {FAIL_LIMIT}회 실패 — {rep.get('hub', '')} {str(rep.get('text', '')).splitlines()[0][:60] if rep.get('text') else ''}"
    body = (f"outbox {i}번 줄({rep.get('id')})을 항목으로 옮기지 못해 재시도를 접음.\n원인: {why}\n"
            f"조치: 원인을 고친 뒤 원문을 확인하거나 이 항목을 닫음.\n원문:\n{str(rep.get('text', ''))[:1500]}")
    with contextlib.suppress(ItemError):
        iid = add(title, body, stream)
        run(["set", iid, "--status", "needs-you"])


def _try(i: int, rep: dict, stream: str, fails: dict) -> bool:
    try:
        deliver(rep, stream)
    except ItemError as err:
        f = fails.setdefault(str(i), {"n": 0})
        f.update(n=f["n"] + 1, at=time.time(), why=str(err)[:300])
        if f["n"] >= FAIL_LIMIT:
            _escalate(i, rep, str(err), stream)
            del fails[str(i)]
        return False
    fails.pop(str(i), None)
    return True


def drain(limit: int = 20, stream: str = "main") -> tuple:
    """이 흐름의 outbox 새 기록을 차례로 항목에 옮김. 반환 (옮긴 수, 실패 사유).
    한 줄이 실패해도 멈추지 않음: 그 줄은 실패 목록에 두고 다음 줄로 감. 실패 목록은 쉰 뒤 다시 시도하고 FAIL_LIMIT 회면 오너 확인 항목."""
    done, why = 0, []
    fails = _fails(stream)
    recs = None
    if due_lines := retries(stream):
        import hub_report

        recs = hub_report.read_outbox(_outbox())
        for i in due_lines:
            if i >= len(recs):
                fails.pop(str(i), None)
                continue
            if _try(i, recs[i], stream, fails):
                done += 1
            else:
                why.append(f"{recs[i].get('id')}: {fails.get(str(i), {}).get('why', '재시도 접음')}")
    for i, rep in pending(stream)[:limit]:
        if _try(i, rep, stream, fails):
            done += 1
        else:
            why.append(f"{rep.get('id')}: {fails.get(str(i), {}).get('why', '')}")
        _set_pos(i + 1, stream)
        _set_fails(fails, stream)
    _set_fails(fails, stream)
    return done, " · ".join(why)


def progress_stream() -> str:
    """진행 칸을 쓸 흐름: 기능 항목을 가진 봇의 drain"""
    return "feature" if feature_bot() else "main"


def progress_pending() -> bool:
    """기능 항목 진행 칸(item_progress collect 가 바뀐 것만 넣음)에 쓸 것이 있는지. 읽기 실패는 없음으로"""
    import item_progress

    with contextlib.suppress(OSError, ValueError):
        return bool(item_progress.pending())
    return False


def has_work(stream: str = "main") -> bool:
    """자동화 precheck 판정: 옮길 기록(최근 실패 줄 제외)이나 기한 지난 결정이 있으면 True"""
    if stream == "main" and (due() or due(name=WAITS)):
        return True
    if stream == progress_stream() and progress_pending():
        return True
    return bool(pending(stream)) or bool(retries(stream))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orca_item.py", description="Orca 봇 항목 보고 헬퍼")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="항목 만들기. --topic 을 주면 주제에 기억하고 이미 있으면 그 id")
    a.add_argument("--title", required=True)
    a.add_argument("--topic")
    a.add_argument("--description", default="")
    c = sub.add_parser("comment", help="항목 댓글")
    c.add_argument("id")
    c.add_argument("--text", required=True)
    c.add_argument("--file", action="append", default=[])
    n = sub.add_parser("needs-you", help="항목을 needs-you 로 바꾸고 선택지 질문")
    n.add_argument("id")
    n.add_argument("--ask", required=True)
    n.add_argument("--option", action="append", required=True, help="'문구' 또는 '문구 | 설명'(2개 이상)")
    n.add_argument("--recommended", type=int, default=0)
    n.add_argument("--comment", default="")
    n.add_argument("--file", action="append", default=[])
    stream_help = "main(통합 봇, 기본) | feature(FEATURE_BOT 의 기능 허브 보고)"
    q = sub.add_parser("pending", help="옮길 outbox 기록·쉬는 시간 지난 실패 줄·기한 지난 결정이 있으면 종료 0, 없으면 1(자동화 precheck)")
    q.add_argument("--stream", choices=list(STREAMS), default="main", help=stream_help)
    d = sub.add_parser("drain", help="outbox 새 기록을 항목으로 옮김(봇 채팅 실행 안에서)")
    d.add_argument("--limit", type=int, default=20)
    d.add_argument("--stream", choices=list(STREAMS), default="main", help=stream_help)
    w = sub.add_parser("wait", help="항목을 Waiting 으로. 조건·깨울 장치 id·마감 세 칸 필수(훅 item-wait-guard 와 같은 형식)")
    w.add_argument("id")
    w.add_argument("--until", required=True, help="조건: 'PR o/r#12 병합' | '작업자 ctx_… 종료' | '14:00'")
    w.add_argument("--waker", required=True, help="깨울 장치 id: 감시·자동화·작업자 id")
    w.add_argument("--due", required=True, help="마감: 'MM-DD HH:MM'")
    w.add_argument("--handoff", default="", help="넘긴 상대 봇 항목 번호. 두 항목에 서로 번호를 댓글로 남김")
    w.add_argument("--bot", default="", help="상대 봇 이름(댓글 표시용)")
    sub.add_parser("expire", help="기한 지난 결정을 기본안으로 진행 기록(drain --stream main 이 함께 부름)")
    args = p.parse_args(argv)
    if args.cmd == "pending":
        return 0 if has_work(args.stream) else 1
    try:
        if args.cmd == "add":
            iid = ensure(args.topic, args.title) if args.topic else add(args.title, args.description)
            print(iid)
        elif args.cmd == "drain":
            n, why = drain(args.limit, args.stream)
            x, xwhy = expire() if args.stream == "main" else (0, "")
            import item_progress

            g, gwhy = item_progress.flush(runner=run) if args.stream == progress_stream() else (0, "")
            why = " · ".join(w for w in (why, xwhy) if w)
            # 진행 칸 실패는 표시만. 종료 1 이면 보고 옮기기 전체가 멈춤으로 보임(12-10 #455)
            print(f"옮김 {n}건" + (f" · 기한 진행 {x}건" if x else "") + (f" · 진행 칸 {g}건" if g else "")
                  + (f" · 진행 칸 실패 {gwhy}" if gwhy else "") + (f" · 실패 {why}" if why else ""))
            return 1 if why else 0
        elif args.cmd == "expire":
            n, why = expire()
            print(f"기한 진행 {n}건" + (f" · 멈춤 {why}" if why else ""))
            return 1 if why else 0
        elif args.cmd == "wait":
            wait(args.id, args.until, args.waker, args.due, args.handoff, args.bot)
        elif args.cmd == "comment":
            comment(args.id, args.text, args.file)
        else:
            if len(args.option) < 2:
                sys.stderr.write("오류: --option 2개 이상\n")
                return 2
            opts = [tuple((o.split(" | ", 1) + [""])[:2]) for o in args.option]
            ask(args.id, args.ask, opts, args.recommended, args.comment, args.file)
    except ItemError as err:
        sys.stderr.write(f"오류: {err}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
