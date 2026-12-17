#!/usr/bin/env python3
"""기능 항목 설명 맨 위에 진행 칸(상태·단계·남은 카드·막힌 이유·마지막 갱신)을 모델 없이 채움(12-09).

내용은 feature_board(작업판 읽기 전용 현황판)를 그대로 씀. 새로 집계하지 않음.
항목 쓰기는 봇 채팅 안에서만 되므로 두 단계로 나눔:
  collect  자동화 precheck 가 뒤에서 부름(모델 없음, 기능 하나에 작업판 조회 약 15초라 겹치면 건너뜀). 열린 기능 항목마다 현황을 만들고, 직전과 다를 때만 대기 표(orca-progress.json)에 넣음.
  flush    orca_item.py drain(이미 도는 '허브 보고 옮기기' 봇 실행)이 부름. 대기 표의 바뀐 칸만 항목 설명에 씀.
설명은 진행 칸만 갈아 끼우고 나머지(참고 칸 등)는 그대로 둠. 댓글은 남기지 않음.
'마지막 갱신'은 카드가 바뀐 시각이라 확인만 하고 바뀐 게 없으면 쓰지 않음.

사용:
  item_progress.py collect [--bot 개발짱짱짱] [--item N] [--json]   현황 수집(바뀐 것만 대기 표에)
  item_progress.py show --item N                                    대기 표의 그 항목 칸 출력
  item_progress.py flush [--dry-run]                                대기 칸을 항목 설명에 씀(봇 채팅 실행 안에서만 됨)
  item_progress.py status show|pending|read-args|payload|written|link    작업 현황 문서 한 장(collect 가 함께 만듦, status_doc 참고)
현황 문서(12-16 항목 780): collect 회차마다 전체 코디네이터·작업자·PR 을 한 장(orca-status.json)으로 만들고, 바뀌었을 때만 봇이 고정 문서에 옮김.
환경: LRM_HUB_DIR 작업 폴더 · ORCA_BIN · BOARD_DIR 작업판
종료 코드: 0 성공(바뀐 것 없음 포함), 1 조회·쓰기 실패, 2 인자 오류
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import item_relay  # noqa: E402
import status_doc as sd  # noqa: E402

QUEUE = "orca-progress.json"  # {항목 번호: {epic, hub, block, hash, written}}
STATUS = "orca-status.json"  # 현황 문서 {text, hash, written, at}
RETRY_FREE = 2  # 같은 해시를 바로 다시 시도하는 횟수(문서 rev 충돌 같은 한 번 실패)
RETRY_S = 30 * 60  # 같은 해시 쓰기를 다시 시도하기까지
RECENT = 5  # written 이 받아 주는 직전 해시 수(봇이 쓰는 사이 수집이 돌아도 기록되게)
NOTED = ("진행 스냅샷", "오늘 병합", "열린 PR")  # 줄과 함께 문서 메모를 남기는 원료
SNAP_OLD_S = 10 * 60  # panel_collect 90초 주기의 여러 배. 넘으면 낡은 스냅샷 메모
SNAPSHOT = "progress.json"  # progress_collect 스냅샷(panel_collect 가 90초마다). 3.10 전용 모듈이라 파일만 읽음
SNAP_SKIP = ("장부",)  # 개인 장부 줄은 현황 문서에서 뺌
MERGED = "orca-status-merged.json"  # 오늘 병합 PR 조회 캐시 {at, day, rows}
MERGED_TTL_S = 600  # 2분 회차마다 gh 를 부르지 않게
HEAD = "## 진행 (자동 갱신)"
REST_RE = re.compile(r"^참고\s*$", re.M)  # 진행 칸 다음에 오는 원래 설명의 시작
UPDATED_RE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC")
STATES = ("🔴 막힘", "🟡 사용자 답 기다림", "🟢 진행")  # feature_board.render 첫 줄 머리
BOARD_STATE = {STATES[0]: "막힘", STATES[2]: "진행"}
SNAP_STATE = {"doing": "진행", "wait": "대기", "block": "막힘"}  # progress.json 버킷 → 허브 줄 상태
STOPPED = "정지 허브: "  # progress_collect.STOPPED_LABEL 줄 머리(3.10 전용 모듈이라 값만 맞춤)
TODO_MAX = 5  # 남은 카드 이름을 보이는 개수
FAIL_BACKOFF_S = 1800  # 쓰기 실패한 칸을 다시 시도하기까지 쉬는 시간
FAIL_LIMIT = 3  # 같은 칸이 이만큼 실패하면 내용이 바뀔 때까지 접음(12-16 precheck 빈 실행)


def _path() -> str:
    return os.path.join(item_relay.hub_dir(), QUEUE)


@contextlib.contextmanager
def queue():
    os.makedirs(item_relay.hub_dir(), exist_ok=True)
    with open(_path() + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(_path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        with open(_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(_path() + ".tmp", _path())


def local_time(text: str) -> str:
    """현황판의 UTC 시각을 이 컴퓨터 시각(MM-DD HH:MM)으로"""
    m = UPDATED_RE.search(text)
    if not m:
        return "미기재"
    at = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return at.astimezone().strftime("%m-%d %H:%M")


def block(board: str) -> str:
    """feature_board 본문 → 진행 칸(마크다운). 시각·순서가 같으면 같은 글"""
    lines = board.splitlines()
    first = lines[0] if lines else ""
    state = next((st for st in STATES if first.startswith(st)), "알 수 없음")
    pick = lambda pre: next((ln[len(pre):].strip() for ln in lines if ln.startswith(pre)), "")  # noqa: E731
    stage = pick("- 단계:")
    now = re.search(r"▶ (\d+ \S+)", stage)
    total = len(re.findall(r"(?:^|→ )(?:▶ )?\d+ ", stage))
    done = re.search(r"(\d+)/(\d+)", pick("- 결과:"))
    todo = [ln[4:].strip() for ln in lines if ln.startswith("- ⏳")]
    out = [HEAD, f"- 상태: {state}"]
    out.append(f"- 지금 단계: {now.group(1) if now else '미지정'}" + (f" ({total}단계 중)" if total else ""))
    if done:
        left = int(done.group(2)) - int(done.group(1))
        out.append(f"- 남은 카드: {left}개 (전체 {done.group(2)}개)" + (f" — {', '.join(todo[:TODO_MAX])}" if todo else ""))
    if state == STATES[0]:
        out.append(f"- 막힌 이유: {pick('- 지금:') or '기록 없음'}")
    else:
        out.append(f"- 최근 기록: {pick('- 지금:') or '기록 없음'}")
    out.append(f"- 오너 할 일: {pick('👉 사용자 할 일:') or '없음'}")
    out.append(f"- 마지막 갱신: {local_time(board)} (카드가 바뀐 시각)")
    return "\n".join(out)


def splice(description: str, text: str) -> str:
    """설명의 진행 칸만 교체. 없으면 맨 위에 넣음"""
    desc = description or ""
    if desc.startswith(HEAD):
        m = REST_RE.search(desc)
        desc = desc[m.start():] if m else ""
    return f"{text}\n\n{desc}".rstrip() + "\n"


def board_text(epic: str) -> str:
    import feature_board

    return feature_board.BdReader().text(epic)


def collect(bot: str, only: str = "", lister=None, reader=None) -> dict:
    """반환 {changed: [번호], same: n, skipped: [(번호, 사유)]}"""
    res = {"changed": [], "same": 0, "skipped": [], "dropped": []}
    try:
        items = item_relay.feature_items(bot, lister)  # 열린 항목만(done·canceled 제외)
    except Exception as err:
        if not only and reader is None:  # 항목을 못 읽어도 대기 표의 직전 칸과 다른 원료로 문서를 만듦
            with queue() as q:
                last = {v["hub"]: v["block"] for v in q.values() if v.get("hub") and v.get("block")}
            refresh_status(last, extra_notes=(f"봇 항목 못 읽음(현황판은 직전 값): {type(err).__name__} {str(err)[:80]}",))
        raise
    if not only:
        live = {str(it["number"]) for it in items}
        with queue() as q:
            for key in [k for k in q if k not in live]:
                q.pop(key)  # 닫힌 항목 줄이 남으면 flush 가 매 회차 거부당함(12-10 #455)
                res["dropped"].append(key)
    epics = {}  # 허브 → 기능 카드. 같은 허브의 열린 항목(요청 항목 포함) 전부에 같은 칸을 씀(12-10 #453·#465)
    for it in items:
        epic = item_relay.epic_of_item(it)
        if epic and "." not in epic:
            epics.setdefault(it["hub"], epic)
    boards, hubs = {}, {}
    for it in items:
        key = str(it["number"])
        if only and key != only:
            continue
        epic = epics.get(it["hub"])
        if not epic:
            continue
        try:
            if epic not in boards:
                boards[epic] = block((reader or board_text)(epic))
            text = boards[epic]
            hubs[it["hub"]] = text
        except Exception as err:  # noqa: BLE001 — 한 기능의 작업판 조회 실패가 다른 기능을 막지 않게
            res["skipped"].append((key, f"{type(err).__name__}: {str(err)[:120]}"))
            with queue() as q:
                last = (q.get(key) or {}).get("block")
            if last:
                hubs.setdefault(it["hub"], last)  # 직전 칸을 유지해 막힘·결정 줄이 메모 없이 빠지지 않게
            continue
        digest = hashlib.sha1(text.encode()).hexdigest()[:12]
        with queue() as q:
            row = q.get(key) or {}
            if row.get("hash") == digest:
                res["same"] += 1
                continue
            q[key] = {"epic": epic, "hub": it["hub"], "block": text, "hash": digest, "written": row.get("written", "")}
        res["changed"].append(key)
    if not only:
        injected = None if reader is None else [("기능 현황판", lambda: board_rows(hubs))]  # 시험 주입 때 gh·스냅샷을 부르지 않음
        failed = sorted({h for k, _ in res["skipped"] for it in items if str(it["number"]) == k for h in [it["hub"]]})
        notes = (f"작업판 못 읽음(직전 값): {', '.join(failed)[:120]}",) if failed else ()
        res["status"] = refresh_status(hubs, sources=injected, extra_notes=notes)
    return res


# ── 현황 문서 한 장 ──
def _status_path() -> str:
    return os.path.join(item_relay.hub_dir(), STATUS)


def snapshot_rows(path: str = "", notes: "list | None" = None, now: "float | None" = None) -> list:
    """progress.json 항목 → 줄. 결정 묶음은 오너 결정, 나머지는 버킷 그대로.
    notes 를 주면 스냅샷의 실패 메모(이전 값 유지)와 낡음(SNAP_OLD_S 넘김)을 담음"""
    with open(path or os.path.join(item_relay.hub_dir(), SNAPSHOT), encoding="utf-8") as f:
        snap = json.load(f)
    if notes is not None:
        notes += [f"진행 스냅샷: {n}" for n in snap.get("notes") or []]
        at = snap.get("updatedAt") or 0
        if now and now - at > SNAP_OLD_S:
            notes.append(f"진행 스냅샷이 {datetime.fromtimestamp(at).strftime('%m-%d %H:%M')} 것 — panel_collect 확인")
    rows = []
    for it in snap.get("items") or []:
        group, bucket = it.get("group") or "", it.get("bucket") or ""
        if group in SNAP_SKIP or bucket not in SNAP_STATE:
            continue
        key = it.get("key") or f"{group}:{it.get('title') or ''}"
        title, since = it.get("title") or key, it.get("since") or 0.0
        if key.startswith("pr:"):
            continue  # 열린 PR 은 pr_rows 표가 맡음
        if group == "결정":
            rows.append(sd.Row("owner", title.removeprefix("결정 "), "Orca 항목", link=it.get("link") or "", key=key, tags=["결정"], since=since))
        elif title.startswith(STOPPED):
            rows.append(sd.Row("archive", title.removeprefix(STOPPED), key=key))
        elif bucket == "wait":
            rows.append(sd.Row("owner", title, group, link=it.get("link") or "", key=key, tags=[owner_kind(title)], since=since))
        else:
            of = group if key.startswith("hub:") else ""  # 허브 줄은 같은 허브의 빨강 줄이 있으면 빠짐
            rows.append(sd.Row("hub", title, link=it.get("link") or "", key=key, of=of, tags=[SNAP_STATE[bucket]], since=since))
    return rows


def owner_kind(text: str) -> str:
    """사용자 답 줄 → 오너 할 일 종류"""
    if "병합" in text:
        return "병합 승인"
    if "ready" in text:
        return "ready 승인"
    return "결정" if "결정" in text else "답"


def board_rows(hubs: dict) -> list:
    """기능 현황판 진행 칸 → 줄(허브마다 한 줄). 상태 머리로 칸을 고름"""
    rows = []
    for hub, text in hubs.items():
        state = next((st for st in STATES if f"- 상태: {st}" in text), "")
        if not state:
            continue
        stage = re.search(r"- 지금 단계: (.+)", text)
        why = re.search(r"- (?:막힌 이유|오너 할 일): (.+)", text if state != STATES[2] else "")
        what = (stage.group(1) if stage else "") + (f" · {why.group(1)}" if why and why.group(1) != "없음" else "")
        if state == STATES[1]:
            rows.append(sd.Row("owner", hub, what, key=hub, tags=[owner_kind(what)]))
        else:
            rows.append(sd.Row("hub", hub, what, key=hub, tags=[BOARD_STATE[state]]))
    return rows


def merged_today(now: float, run=None, notes: "list | None" = None) -> list:
    """오늘 병합된 내 PR(오늘 끝남). gh 조회는 MERGED_TTL_S 동안 캐시"""
    import subprocess

    local = datetime.fromtimestamp(now).astimezone()
    day = local.strftime("%Y-%m-%d")
    since = local.strftime("%Y-%m-%dT00:00:00%z")
    since = since[:-2] + ":" + since[-2:]
    path = os.path.join(item_relay.hub_dir(), MERGED)

    def done(rs):
        return [sd.Row("done", r["name"], link=r["link"], key=r["key"]) for r in rs]

    old = None
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
        if cache.get("day") == day:
            old = cache["rows"]
            if now - cache.get("at", 0) < MERGED_TTL_S:
                return done(old)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        rows = _merged_query(since, run)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as err:
        if old is None:
            raise
        if notes is not None:
            notes.append(f"오늘 병합: 조회 실패로 이전 값 — {str(err)[:80]}")
        return done(old)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"at": now, "day": day, "rows": rows}, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    return done(rows)


GH_CANDIDATES = ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")  # launchd 최소 PATH 대비(progress_collect 는 3.10 전용이라 import 안 함)


def _gh() -> str:
    import shutil

    return os.environ.get("LRM_DIGEST_GH") or shutil.which("gh") or next((c for c in GH_CANDIDATES if os.path.exists(c)), "gh")


def _merged_query(since: str, run=None) -> list:
    import subprocess

    p = (run or subprocess.run)([_gh(), "search", "prs", "--author", "@me", "--merged-at", f">={since}", "--json", "number,title,url,repository", "--limit", "50"],
                                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or "gh 실패").strip()[:120])
    return [{"name": f"PR {pr['repository']['name']}#{pr['number']} {pr['title']}", "link": pr["url"],
             "key": f"pr:{pr['repository']['nameWithOwner']}#{pr['number']}"} for pr in json.loads(p.stdout or "[]")]


def coord_list(now: float) -> list:
    import coord_watch  # 3.10 전용 모듈. 실패는 원료 메모로

    return coord_watch.coordinators(now)


def abandoned_rows(now: float, finder=None) -> list:
    """손 놓인 코디네이터 → 빨강. coord_watch 는 깨우지 않고 판정만(유기)"""
    return [sd.Row("red", r["hub"], r["why"], key=r["hub"], tags=["유기"]) for r in (finder or coord_list)(now) if r.get("why")]


def rank_name(work: str) -> str:
    """순위 판정용 이름: 'branch:' 머리를 뗀 브랜치 + 제목. 허브 이름(feat-…)은 넣지 않음"""
    return " ".join(w[len("branch:"):] if w.startswith("branch:") else w for w in work.split())


def rank_rows(coords: list, ranker=None, side=None) -> list:
    """work_rank 로 매긴 순위 역전 → 빨강. 4순위 동시 상한 초과, 또는 1·2순위가 손 놓인 동안 낮은 순위가 진행"""
    if ranker is None or side is None:
        import feature_queue
        import work_rank

        ranker, side = ranker or work_rank.rank, side or (feature_queue.SIDE_RANK, feature_queue.SIDE_MAX)
    side_rank, side_max = side
    ranked = [(c, ranker(rank_name(c.get("work", "")))) for c in coords]
    active = [(c, r) for c, r in ranked if not c.get("why")]
    rows = []
    sides = [c for c, r in active if r == side_rank]
    if len(sides) > side_max:
        rows += [sd.Row("red", c["hub"], f"{side_rank}순위 동시 {len(sides)}개(상한 {side_max})", key=c["hub"], tags=["순위 역전"]) for c in sides]
    for c, r in ranked:
        low = sum(1 for _, x in active if x > r)
        if c.get("why") and 1 <= r <= 2 and low:
            rows.append(sd.Row("red", c["hub"], f"{r}순위인데 손 놓임, 낮은 순위 {low}개 진행", key=c["hub"], tags=["순위 역전"]))
    return rows


def sprint_rows(data=None, path: str = "") -> list:
    """스프린트 시작일 파일이 Jira 현재 스프린트(work_rank 캐시)와 다르면 빨강. 2순위 판정이 틀어짐"""
    import work_rank

    data = work_rank.load() if data is None else data
    jira = data.get("sprint") or ""
    try:
        with open(path or work_rank.SPRINT_FILE, encoding="utf-8") as f:
            local = f.read().strip()
    except OSError:
        local = ""
    if not jira or jira == local:
        return []
    return [sd.Row("red", "스프린트 시작일 파일", f"파일 {local or '없음'} · Jira 현재 {jira} — work_rank.py refresh", key="sprint", tags=["순위 판정 어긋남"])]


def owner_turn(r: dict) -> bool:
    """기능 시한 줄의 단계가 사용자 차례(접수·검수 등, coord_watch.OPEN_STAGES 밖)면 True"""
    stage = (r.get("stage") or "").split(":")[-1]
    if not stage:
        return False
    import coord_watch

    return stage not in coord_watch.OPEN_STAGES


def owner_wait(r: dict, hubs: "dict | None") -> bool:
    """기능 시한 줄의 현황판 칸이 '사용자 답 기다림'이면 True(코디네이터 차례가 아님)"""
    return r["name"].startswith("feat-") and (bool(r.get("wait")) or f"- 상태: {STATES[1]}" in (hubs or {}).get(r["name"], ""))


def overdue_rows(now: float, open_hubs=None, hubs: "dict | None" = None) -> list:
    """시한 넘긴 작업 → 빨강 줄만. 닫힌 feat- 허브(열린 코디네이터 목록에 없음)는 뺌. 알림은 deadline_alerts 가 따로"""
    import work_deadline as wd

    out = []
    for r in wd.overdue(now):
        if (open_hubs is not None and r["name"].startswith("feat-") and r["name"] not in open_hubs) or owner_turn(r) or owner_wait(r, hubs):
            continue
        key = r["name"] if r["name"].startswith("feat-") else "work:" + r["name"]  # 허브 줄은 유기·순위·현황판 줄과 합침
        out.append(sd.Row("red", r.get("show") or r["name"], wd.over_text(r), key=key, tags=["시한 넘김"]))
    return out


def deadline_alerts(now: float, hubs: "dict | None" = None, open_hubs=None, send=None, live=None) -> int:
    """처음 넘긴 시한마다 알림 1건. 전송 성공 뒤에만 alerted 기록(실패하면 다음 회차 재시도).
    열린 기능 목록을 못 읽은 회차(open_hubs None)는 feat- 시한, 작업자 목록을 못 읽은 회차(live None)는 작업자 시한 알림을 미룸"""
    import work_deadline as wd

    sent = 0
    for r in wd.overdue(now):
        if r.get("alerted") or owner_turn(r) or owner_wait(r, hubs) or (r["name"].startswith("feat-") and (open_hubs is None or r["name"] not in open_hubs)):
            continue
        if r["name"].startswith(wd.WORKER) and (live is None or r["name"][len(wd.WORKER):] not in live):
            continue
        if (send or deadline_alert)(r, wd.over_text(r), (hubs or {}).get(r.get("hub") or r["name"], "")) and wd.mark_alerted(r["name"], now, r["due"]):
            sent += 1
    return sent


ALERT_MAX = 380  # hub_report warn 상한(3줄·400자)


def _code(text: str) -> str:
    """hub_report 가 경로·' / ' 를 거부하지 않게 인라인 코드로"""
    return "`" + text.replace("`", "") + "`" if text else ""


def deadline_alert(r: dict, what: str, board: str, run=None) -> bool:
    """hub_report 경고 3줄(봇 항목으로 옮겨짐). 작업자는 띄운 feat- 허브 흐름으로. 보냈거나 본문 거부(종료 2, 다시 보내도 같음)면 True"""
    import subprocess

    name = r["name"]
    stage = next((ln[2:] for ln in board.splitlines() if ln.startswith("- 지금 단계:")), "")
    lines = [f"작업 시한 넘김: {_code((r.get('show') or name)[:60])} — {what}", _code(stage[:100]) or "단계 기록 없음",
             "조치: 이어가기·닫기, 또는 늘리기 " + _code(f"work_deadline.py set --name {name} --kind {r.get('kind', 'build')} --min N")]
    text = "\n".join(lines)[:ALERT_MAX]
    report = os.path.join(os.path.dirname(os.path.realpath(__file__)), "hub_report.py")
    hub = r.get("hub") or (name if name.startswith("feat-") else "main")
    try:
        p = (run or subprocess.run)([sys.executable, report, "add", "--hub", hub, "--task", "없음", "--kind", "warn", "--text", text],
                                    capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    if p.returncode == 2:
        print(f"시한 알림 거부(다시 보내지 않음): {name} — {(p.stderr or '').strip()[:160]}", file=sys.stderr)
    return p.returncode in (0, 2)


def status_sources(hubs: dict, now: float) -> list:
    """(이름, 줄 만드는 함수). 기능마다 원료를 더함. 코디네이터 목록은 빨강·표·PR 담당이 같은 조회를 씀"""
    held = {}

    def coords():
        if "v" not in held:
            held["v"] = coord_list(now)
        return held["v"]

    return [("진행 스냅샷", lambda notes: snapshot_rows("", notes, now)), ("기능 현황판", lambda: board_rows(hubs)), ("오늘 병합", lambda notes: merged_today(now, notes=notes)),
            ("코디네이터", lambda: coord_rows(now, coords())), ("작업자", lambda: worker_rows()), ("봇", lambda: bot_rows()),
            ("열린 PR", lambda notes: pr_rows(now, notes=notes, branches=branch_hubs(coords))),
            ("작업 시한", lambda: overdue_rows(now, hubs=hubs)), ("스프린트", sprint_rows)]


def branch_hubs(coords) -> dict:
    """브랜치 → 코디네이터 허브. 코디네이터 목록을 못 읽으면 빈 표(담당 '—')"""
    try:
        cs = coords()
    except Exception:  # noqa: BLE001 — 담당 칸만 비움. 실패 메모는 코디네이터 원료가 남김
        return {}
    return {w[len("branch:"):]: c["hub"] for c in cs for w in (c.get("work") or "").split() if w.startswith("branch:")}


def work_title(work: str) -> str:
    return " ".join(w for w in work.split() if not w.startswith("branch:"))


def agent_rows(coords: list, now: float) -> list:
    """코디네이터 → 표 줄. 마지막 활동은 대화 기록 시각"""
    return [sd.Row("agent", c["hub"], work_title(c.get("work") or ""), key="coord:" + c["hub"], since=now - c.get("mins", 0) * 60 if c.get("mins") or not c.get("why") else 0.0,
                   cols={"who": "코디네이터", "state": "멈춤" if c.get("why") else "작업 중"}) for c in coords]


WORKER_STATE = {"working": "작업 중", "done": "끝남(보고 대기)"}


def worker_rows(fetch=None) -> list:
    """살아 있는 작업자 → 표 줄. 이름은 작업 공간(저장소/폴더). 작업 중일 때만 마지막 관측 시각을 활동으로 봄"""
    import stall_watch

    res = (fetch or stall_watch.orca_json)(["orchestration", "worker-list", "--json", "--full", "--terminal-state", "active", "--limit", "100"])
    if res is None or not isinstance(res.get("workers"), list):
        raise RuntimeError("worker-list 조회 실패")
    out = []
    for w in res["workers"]:
        if not isinstance(w, dict) or w.get("dispatchStatus") not in stall_watch.RUNNING_TASK | {"pending"}:
            continue
        pj = w.get("projection") or {}
        act = (pj.get("stage") or {}).get("activity") or ""
        ws = ((pj.get("workspace") or {}).get("id") or "").rpartition("::")[2]
        name = "/".join(ws.rstrip("/").split("/")[-2:]) or w.get("dispatchId") or "?"
        model = (pj.get("provider") or {}).get("model") or ""
        seen = ((pj.get("evidence") or {}).get("lastObservedAt") or 0) / 1000 if act == "working" else 0.0
        out.append(sd.Row("agent", name, model, since=seen,
                          cols={"who": "작업자", "state": WORKER_STATE.get(act, "모름")}))
    return out


def bot_rows(run=None) -> list:
    """Slack 봇 연결(bot_alive 종료 코드 0 연결·3 끊김)"""
    import subprocess

    p = (run or subprocess.run)([sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)), "bot_alive.py")],
                                capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    state = {0: "연결됨", 3: "끊김"}.get(p.returncode, "모름")
    return [sd.Row("agent", "Slack 봇", "일감 접수·보고 전달", key="bot:slack", cols={"who": "봇", "state": state})]


PRS = "orca-status-prs.json"  # 열린 PR 조회 캐시 {at, rows}
PRS_TTL_S = 300
PR_JSON = "number,title,url,isDraft,reviewDecision,mergeable,statusCheckRollup,createdAt,headRefName"
AI_CHECK = "AI Review Gate"  # LRM CI 의 AI 리뷰 관문 이름
FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}


def check_state(checks: list) -> str:
    """검사 묶음 → 실패·진행·성공·없음. 건너뜀은 셈하지 않음"""
    real = [c for c in checks if (c.get("conclusion") or c.get("state") or "") not in ("SKIPPED", "NEUTRAL")]
    if not real:
        return "없음"
    if any((c.get("conclusion") or c.get("state") or "") in FAILED for c in real):
        return "실패"
    if any((c.get("status") or "COMPLETED") != "COMPLETED" or (c.get("state") or "") == "PENDING" for c in real):
        return "진행"
    return "성공"


def pr_cols(pr: dict) -> dict:
    checks = [c for c in pr.get("statusCheckRollup") or [] if isinstance(c, dict)]
    ai = [c for c in checks if AI_CHECK in (c.get("name") or c.get("context") or "")]
    ci = [c for c in checks if c not in ai]
    review = {"CHANGES_REQUESTED": "변경 요청", "APPROVED": "승인"}.get(pr.get("reviewDecision") or "", "")
    return {"draft": "draft" if pr.get("isDraft") else "ready", "ci": check_state(ci), "ai": check_state(ai).replace("성공", "통과"),
            "conflict": {"CONFLICTING": "충돌", "MERGEABLE": "없음"}.get(pr.get("mergeable") or "", "모름"), "review": review}


def _repos() -> list:
    raw = os.environ.get("LRM_DIGEST_REPOS") or os.environ.get("PANEL_GH_REPOS") or ""
    if not raw:
        try:
            with open(os.path.join(item_relay.hub_dir(), "panel.env"), encoding="utf-8") as f:
                raw = next((v.strip().strip("'\"") for k, _, v in (ln.strip().partition("=") for ln in f) if k == "PANEL_GH_REPOS"), "")
        except OSError:
            raw = ""
    return [r for r in re.split(r"[\s,]+", raw) if r] or [""]


def _pr_query(run=None) -> list:
    import subprocess

    out = []
    for repo in _repos():
        cmd = [_gh(), "pr", "list", "--author", "@me", "--state", "open", "--limit", "100", "--json", PR_JSON] + (["--repo", repo] if repo else [])
        p = (run or subprocess.run)(cmd, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        if p.returncode != 0:
            raise RuntimeError((p.stderr or "gh 실패").strip()[:120])
        name = repo.split("/")[-1]
        for pr in json.loads(p.stdout or "[]"):
            created = datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00")).timestamp() if pr.get("createdAt") else 0.0
            out.append({"key": f"pr:{repo}#{pr['number']}", "name": f"{name}#{pr['number']}" if name else f"#{pr['number']}", "title": pr.get("title") or "",
                        "link": pr.get("url") or "", "since": created, "branch": pr.get("headRefName") or "", "cols": pr_cols(pr)})
    return out


def pr_rows(now: float, run=None, notes: "list | None" = None, branches: "dict | None" = None) -> list:
    """내 열린 PR → PR 표 줄 + 병합만 남은 PR 의 오너 할 일. gh 조회는 PRS_TTL_S 동안 캐시, 실패하면 이전 값과 메모"""
    import subprocess

    path = os.path.join(item_relay.hub_dir(), PRS)
    old = None
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
        old = cache["rows"]
        fresh = now - cache.get("at", 0) < PRS_TTL_S
    except (OSError, ValueError, KeyError, TypeError):
        fresh = False
    if fresh:
        got = old
    else:
        try:
            got = _pr_query(run)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"at": now, "rows": got}, f, ensure_ascii=False)
            os.replace(path + ".tmp", path)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as err:
            if old is None:
                raise
            if notes is not None:
                notes.append(f"열린 PR: 조회 실패로 이전 값 — {str(err)[:80]}")
            got = old
    rows = []
    for r in got:
        cols = dict(r["cols"], owner=(branches or {}).get(r.get("branch"), ""))
        rows.append(sd.Row("pr", r["name"], r["title"], link=r["link"], key=r["key"], since=r["since"], cols=cols))
        if cols["draft"] == "ready" and cols["ci"] == "성공" and cols["ai"] in ("통과", "없음") and cols["conflict"] == "없음" and cols["review"] != "변경 요청":
            rows.append(sd.Row("owner", f"{r['name']} {r['title']}", "GitHub PR", link=r["link"], key=r["key"] + ":merge", tags=["병합 승인"], since=r["since"]))
    return rows


def open_feature_hubs(now: float) -> dict:
    """단계와 무관하게 닫히지 않은 기능 카드의 허브(접수·검수 단계 포함) → 지금 단계 label"""
    import coord_watch

    # open_epics 는 조회 실패 때 캐시를 표시 없이 돌려줌. 옛 단계로 시한이 다시 시작되지 않게 실시간 조회만 씀(실패는 예외 → 정리·단계 판정 건너뜀)
    epics = [c for c in coord_watch.board_cards.bd_json("list", "-t", "epic", "--limit", "0") or []
             if isinstance(c, dict) and coord_watch.flow.FLOW_LABEL in (c.get("labels") or [])]
    return {coord_watch.flow.feature_hub(e): next((lb for lb in e.get("labels") or [] if lb.startswith("stage:")), "")
            for e in epics if e.get("status") != "closed"}


def live_dispatches(fetch=None, pages: int = 10) -> set:
    """아직 끝나지 않은 작업자 dispatch id. 끝까지 못 읽으면(실패·쪽 상한) RuntimeError — 잘린 목록으로 정리하지 않게"""
    import stall_watch

    fetch = fetch or stall_watch.orca_json
    out, cursor = set(), None
    for _ in range(pages):
        res = fetch(["orchestration", "worker-list", "--json", "--full", "--terminal-state", "active", "--limit", "100"] + (["--cursor", cursor] if cursor else []))
        if res is None or not isinstance(res.get("workers"), list):
            raise RuntimeError("worker-list 조회 실패")
        out |= {w.get("dispatchId") for w in res["workers"] if isinstance(w, dict) and w.get("dispatchStatus") in stall_watch.RUNNING_TASK}
        page = res.get("page") or {}
        cursor = page.get("nextCursor") or res.get("nextCursor")
        if not cursor:
            return out
    raise RuntimeError(f"worker-list 조회 불완전(쪽 상한 {pages})")


ASK_WAIT_S = 3600  # 결정 보고 뒤 대기로 보는 시간. 답 여부를 여기서 못 봐 coord_watch.waiting_hubs 와 같은 1시간


def _asked() -> dict:
    import coord_watch

    return coord_watch.last_decisions()


def deadline_upkeep(now: float, hubs: dict, hubs_of=None, workers_of=None, send=None, asked_of=None) -> dict:
    """끝난 시한 정리 → 처음 넘긴 시한 알림. 목록을 못 읽은 쪽은 그 판정만 건너뜀"""
    import work_deadline as wd

    def safe(fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001 — 못 읽으면 정리 판정 없이 진행
            return None

    stages = safe(lambda: (hubs_of or open_feature_hubs)(now))
    open_hubs = None if stages is None else set(stages)
    if stages:
        wd.restage(stages, now)
    asked = safe(asked_of or _asked) or {}
    waiting = {h for h in (hubs or {}) if owner_wait({"name": h}, hubs)}
    waiting |= {r["name"] for r in wd.rows() if r["name"].startswith("feat-") and r.get("start", now) <= asked.get(r["name"], 0) < now
                and now - asked[r["name"]] < ASK_WAIT_S}  # 이번 단계에 올린 결정 보고(hub_report decide)는 현황판이 🟢 여도 대기
    wd.hold(waiting, now)
    live = safe(workers_of or live_dispatches)
    gone = wd.prune(now, open_hubs, live)
    return {"gone": gone, "sent": deadline_alerts(now, hubs, open_hubs, send, live)}


def coord_rows(now: float, coords: "list | None" = None) -> list:
    coords = coord_list(now) if coords is None else coords
    return abandoned_rows(now, lambda _: coords) + rank_rows(coords) + agent_rows(coords, now)


def refresh_status(hubs: dict, now: "float | None" = None, sources=None, extra_notes=()) -> dict:
    """현황 문서를 다시 만들고 바뀌었으면 기록. 원료 하나가 실패해도 나머지로 만들고 실패는 맨 위 메모"""
    import time

    now = time.time() if now is None else now
    rows, notes = [], list(extra_notes)
    if sources is None:
        try:
            deadline_upkeep(now, hubs)
        except Exception as err:  # noqa: BLE001 — 정리·알림 실패가 문서를 막지 않게
            notes.append(f"작업 시한 정리 못 함: {type(err).__name__} {str(err)[:80]}")
    for name, fn in sources if sources is not None else status_sources(hubs, now):
        try:
            rows += fn(notes) if name in NOTED else fn()
        except Exception as err:  # noqa: BLE001 — 원료 하나의 실패가 문서 전체를 막지 않게
            notes.append(f"{name} 못 읽음: {type(err).__name__} {str(err)[:80]}")
    text = sd.render(rows, datetime.fromtimestamp(now).strftime("%m-%d %H:%M"), tuple(notes), now, bool(sd.Doc.from_env().diagram))
    digest = sd.digest(text)
    with _locked_status() as st:
        changed = st.get("hash") != digest
        if changed:
            st["recent"] = ([st["hash"]] if st.get("hash") else []) + (st.get("recent") or [])[:RECENT - 1]
            st.update(text=text, hash=digest, at=now)
    return {"changed": changed, "rows": len(rows), "notes": notes}


@contextlib.contextmanager
def _locked_status():
    with open(_status_path() + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(_status_path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        yield data
        with open(_status_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(_status_path() + ".tmp", _status_path())


def status_cmd(a) -> int:
    doc = sd.Doc.from_env()
    with _locked_status() as st:
        row = dict(st)
    if a.action == "pending":
        if not row.get("hash") or row["hash"] == row.get("written"):
            return 1
        now = time.time()
        same = row.get("tried") == row["hash"]
        tries = row.get("tries", 0) if same else 0
        if same and tries >= RETRY_FREE and now - row.get("tried_at", 0) < RETRY_S:
            return 1  # 같은 본문 쓰기가 거듭 실패하면 쉬었다 다시(봇 실행·채팅 줄이 2분마다 쌓이지 않게)
        with _locked_status() as st:
            st.update(tried=row["hash"], tried_at=now, tries=tries + 1)
        return 0
    if a.action == "link":
        print(doc.link)
        return 0
    if a.action == "read-args":
        print(json.dumps(sd.outline_args(doc), ensure_ascii=False))
        return 0
    if not row.get("text"):
        print("현황 문서 없음 — collect 먼저", file=sys.stderr)
        return 1
    if a.action == "show":
        print(row["text"], end="")
    elif a.action == "payload":
        raw = sys.stdin.read() if a.outline in ("", "-") else open(a.outline, encoding="utf-8").read()
        print(json.dumps(sd.payload(sd.xml_of(raw), row["text"], doc), ensure_ascii=False))
        print(f"해시 {row['hash']}", file=sys.stderr)
    else:
        with _locked_status() as st:
            if a.hash not in [st.get("hash")] + (st.get("recent") or []):
                print(f"해시 {a.hash} 는 최근 만든 것이 아님 — 다시 payload 부터", file=sys.stderr)
                return 1
            st["written"] = a.hash  # 그사이 해시가 바뀌었어도 실제로 쓴 것을 남겨 pending 이 차이를 잡게 함
        print(f"현황 문서 갱신: {doc.link}")
    return 0


def _ready(v: dict, now: float) -> bool:
    n = int(v.get("fail_n", 0))
    return n < FAIL_LIMIT and (not n or now - float(v.get("fail_at", 0)) >= FAIL_BACKOFF_S)


def pending(now: float | None = None) -> list:
    """쓸 칸 번호. 실패해 쉬는 칸·접은 칸은 뺌(자동화 precheck 가 빈 실행을 깨우지 않게)"""
    now = time.time() if now is None else now
    with queue() as q:
        return [k for k, v in q.items() if v.get("hash") and v["hash"] != v.get("written") and _ready(v, now)]


def prune_closed(runner) -> list:
    """대기 칸 중 닫힌 항목을 뺌. 읽기만 하므로 precheck 에서 부를 수 있음. 반환 뺀 번호"""
    gone = []
    for key in pending():
        try:
            item = runner(["show", key])
        except Exception as err:  # noqa: BLE001 — 조회 실패는 남겨 둠(flush 가 판단)
            if CLOSED_ERR.search(str(err)):
                gone.append(key)
            continue
        item = item.get("item", item)
        if isinstance(item, dict) and str(item.get("status")) in CLOSED:
            gone.append(key)
    for key in gone:
        _drop(key)
    return gone


def _failed(key: str, why: str) -> None:
    with queue() as q:
        row = q.get(key)
        if row:
            row.update(fail_n=int(row.get("fail_n", 0)) + 1, fail_at=time.time(), fail_why=why[:200])


CLOSED = ("done", "canceled", "cancelled")
CLOSED_ERR = re.compile(r"\b(done|cancel+ed|closed)\b|이미 (완료|닫|done)", re.I)


def _drop(key: str) -> None:
    with queue() as q:
        q.pop(key, None)


def flush(dry: bool = False, runner=None) -> tuple:
    """대기 칸을 항목 설명에 씀. 반환 (쓴 수, 실패 사유). runner 는 orca_item.run 과 같은 모양"""
    if runner is None:
        import orca_item

        runner = orca_item.run
    done, why = 0, []
    for key in pending():  # 한 항목 실패는 사유만 남기고 다음 항목 계속
        with queue() as q:
            row = dict(q[key])
        try:
            item = runner(["show", key])
            item = item.get("item", item)
            if str(item.get("status")) in CLOSED:
                _drop(key)
                continue
            desc = splice(str(item.get("description") or ""), row["block"])
            if not dry:
                runner(["set", key, "--description", desc])
        except Exception as err:  # noqa: BLE001 — orca_item.ItemError 등. 다음 회차 재시도
            if CLOSED_ERR.search(str(err)):
                _drop(key)  # 닫힌 항목 거부는 실패 아님
                continue
            why.append(f"#{key}: {str(err)[:120]}")
            _failed(key, str(err))
            continue
        if not dry:
            with queue() as q:
                if q.get(key, {}).get("hash") == row["hash"]:
                    q[key]["written"] = row["hash"]
        done += 1
    return done, " · ".join(why)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="item_progress.py", description="기능 항목 진행 칸 자동 갱신(모델 없음)")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--bot", default="")
    c.add_argument("--item", default="")
    c.add_argument("--json", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("--item", required=True)
    f = sub.add_parser("flush")
    f.add_argument("--dry-run", action="store_true")
    st = sub.add_parser("status", help="현황 문서: show 본문 · pending 바뀜이면 0 · read-args 읽기 인자 · payload 갱신 인자 · written 쓴 해시 기록 · link 문서 주소")
    st.add_argument("action", choices=("show", "pending", "read-args", "payload", "written", "link"))
    st.add_argument("--outline", default="-", help="payload: read 결과 파일(- = 표준 입력)")
    st.add_argument("--hash", default="", help="written: payload 때 받은 해시")
    a = p.parse_args(argv)
    if a.cmd == "status":
        return status_cmd(a)
    if a.cmd == "show":
        with queue() as q:
            row = q.get(a.item)
        print(row["block"] if row else f"#{a.item} 대기 칸 없음 — collect 먼저")
        return 0 if row else 1
    if a.cmd == "flush":
        n, why = flush(a.dry_run)
        print(f"진행 칸 {'(dry) ' if a.dry_run else ''}{n}건 씀" + (f" · 실패 {why}" if why else ""))
        return 1 if why else 0
    os.makedirs(item_relay.hub_dir(), exist_ok=True)
    with open(_path() + ".run", "a") as run_lock:
        try:
            fcntl.flock(run_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 작업판 조회가 길어 회차가 겹치면 뒤 회차는 건너뜀
        except OSError:
            print("앞 회차 수집 중 — 건너뜀")
            return 0
        return report(a)


def report(a) -> int:
    try:
        res = collect(a.bot or item_relay.bot_name(), a.item)
    except RuntimeError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"진행 칸 바뀜 {len(res['changed'])} · 같음 {res['same']} · 건너뜀 {len(res['skipped'])}")
        for k, why in res["skipped"]:
            print(f"  건너뜀 #{k}: {why}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
