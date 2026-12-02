"""동시 실행 계획 공용: 카드 file: 범위 겹침 판정·위상 정렬. board-plan·board-claim 이 같이 씀.
겹치는 두 카드 사이에 의존 경로가 없으면 같은 묶음에서 동시에 돌 수 있으므로 의존 추가를 제안함(먼저 집은·먼저 만든 쪽이 앞)."""
import csv
import os

import board_scope as bs

CONF_ENV = "BOARD_SCHEDULE"
DEFAULTS = {"release_hours": 4, "build_limit": 5}  # 표가 없을 때만 쓰는 값. 고칠 땐 schedule.tsv
CONF_PATH = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "schedule.tsv")

BLOCKS = "blocks"   # bd 의존 종류 중 순서를 정하는 것. parent-child 는 순서가 아님
NEXT_MAX = 5        # 겹쳐서 거부할 때 보여 줄 다음 집을 카드 수


def settings():
    """schedule.tsv → {키: [값…]}(같은 키 여러 줄은 목록). 표가 없으면 {}"""
    out = {}
    try:
        with open(os.environ.get(CONF_ENV) or CONF_PATH, encoding="utf-8") as f:
            for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) >= 2 and row[0] and not row[0].startswith("#"):
                    out.setdefault(row[0].strip(), []).append(row[1].strip())
    except OSError:
        pass
    return out


def number(key, default):
    """설정 숫자 하나. 없거나 숫자가 아니면 default"""
    try:
        return float(settings().get(key, [default])[-1])
    except ValueError:
        return float(default)


def shared():
    """공용 경로 목록(저장소 안 경로, 정리된 값)"""
    return [os.path.normpath(p) for p in settings().get("shared", []) if p]


def is_shared(loc, paths=None):
    """이 범위가 공용 경로와 겹치면 참(공용 파일을 품은 폴더 범위 포함)"""
    rid, rel = loc
    return bool(rid) and rel != "" and any(bs.overlap(p, rel) for p in (shared() if paths is None else paths))


def in_shared(loc, paths=None):
    """이 범위가 통째로 공용 경로 안이면 참. 계획에서 겹침 판정을 뺄 범위(공용 파일을 품은 넓은 폴더는 빼지 않음)"""
    rid, rel = loc
    return bool(rid) and rel != "" and any(bs.covers(p, rel) for p in (shared() if paths is None else paths))


def scope_warnings(card, repo=""):
    """카드 범위 경고: 공용 경로가 들어옴 · 폴더 통째 범위"""
    base = os.path.expanduser(bs.label(card, "repo") or repo)
    paths, out = shared(), []
    for raw in bs.labels(card, "file"):
        loc = bs.locate(raw, base)
        if is_shared(loc, paths):
            out.append(f"공용 파일 범위 {bs.loc_text(loc)} — 작업 카드에서 빼고 기능 마지막 통합 카드가 처리(board-plan 이 분리 제안)")
        full = os.path.join(base, raw) if base and not os.path.isabs(os.path.expanduser(raw)) else os.path.expanduser(raw)
        if raw.rstrip().endswith("/") or os.path.isdir(full):
            out.append(f"폴더 통째 범위 file:{raw} — 고칠 파일로 좁히면 다른 카드와 덜 겹침")
    return out


OVER_LABEL = "cap:over"   # 사용자 승인으로 구현 상한을 넘긴 기능 카드 표시
BUILD_LABEL = "stage:build"


def project(epic):
    """상한을 세는 단위: label project:, 없으면 repo:"""
    return bs.label(epic, "project") or bs.label(epic, "repo")


def build_limit(proj):
    rows = settings()
    v = rows.get(f"build_limit:{proj}") or rows.get("build_limit") or [DEFAULTS["build_limit"]]
    try:
        return int(float(v[-1]))
    except ValueError:
        return DEFAULTS["build_limit"]


def building(epic, epics):
    """같은 프로젝트에서 지금 구현 단계인 다른 기능 카드들(닫힌 것 제외)"""
    proj = project(epic)
    return [e for e in epics if e.get("id") != epic.get("id") and e.get("status") != "closed"
            and BUILD_LABEL in (e.get("labels") or []) and project(e) == proj]


def blockers(card):
    return [d.get("depends_on_id") for d in card.get("dependencies") or [] if d.get("type") == BLOCKS]


def scope(card, repo=""):
    """카드 file: 범위 → [(저장소 id, 저장소 안 경로)]. 상대 경로 기준은 카드 repo:, 없으면 repo"""
    base = os.path.expanduser(bs.label(card, "repo") or repo)
    return [bs.locate(p, base) for p in bs.labels(card, "file")]


def clash(mine, theirs):
    """겹치는 첫 쌍 (내 범위, 상대 범위). 없으면 None"""
    for a in mine:
        for b in theirs:
            if bs.loc_overlap(a, b):
                return a, b
    return None


def _reach(deps, src, dst):
    """src 가 dst 를 (간접 포함) 기다리면 참. deps[x] = x 가 기다리는 카드들"""
    seen, stack = set(), [src]
    while stack:
        cur = stack.pop()
        if cur == dst:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(deps.get(cur, ()))
    return False


def _rank(card):
    """앞에 둘 순서: 진행 중 → 먼저 만든 것 → id"""
    return (card.get("status") != "in_progress", card.get("created_at") or "", card.get("id") or "")


def plan(cards, repo="", skip=None):
    """동시 실행 묶음 계산. skip(loc) 이 참인 범위는 겹침 판정에서 뺌(공용 파일처럼 따로 처리할 것).
    반환 {waves: [[id…]…], suggest: [{card, after, card_loc, after_loc}], cycle: [id…]}.
    suggest 는 의존이 없어 같은 묶음에 들 수 있는 겹친 쌍 — card 가 after 를 기다리게 하는 의존을 제안"""
    order = sorted(cards, key=_rank)
    ids = {c["id"] for c in order}
    deps = {c["id"]: {b for b in blockers(c) if b in ids} for c in order}
    locs = {c["id"]: [l for l in scope(c, repo) if not (skip and skip(l))] for c in order}
    suggest = []
    for i, first in enumerate(order):
        for later in order[i + 1:]:
            a, b = first["id"], later["id"]
            hit = clash(locs[b], locs[a])
            if hit and not _reach(deps, a, b) and not _reach(deps, b, a):
                deps[b].add(a)
                suggest.append({"card": b, "after": a, "card_loc": bs.loc_text(hit[0]), "after_loc": bs.loc_text(hit[1])})
    waves, left = [], [c["id"] for c in order]
    while left:
        done = {x for w in waves for x in w}
        wave = [x for x in left if deps[x] <= done]
        if not wave:
            break
        waves.append(wave)
        left = [x for x in left if x not in wave]
    return {"waves": waves, "suggest": suggest, "cycle": left}


def integration(cards, repo=""):
    """공용 경로를 건드리는 카드 → 통합 카드 분리 제안 {cards: [id…], paths: [범위…]}. 없으면 None"""
    paths, hit, locs = shared(), [], []
    for c in cards:
        mine = [l for l in scope(c, repo) if is_shared(l, paths)]
        if mine:
            hit.append(c["id"])
            locs += [bs.loc_text(l) for l in mine if bs.loc_text(l) not in locs]
    return {"cards": hit, "paths": locs} if hit else None
