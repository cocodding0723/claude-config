#!/usr/bin/env python3
"""기능 착수 대기열: 선행 PR 이 dev 에 병합된 대기표 줄을 feature_open.sh 로 열고 Slack 봇으로 알림. launchd(ai.lrm.featurequeue) 10분 주기.

대기표(hubs/feature_queue.tsv, 탭 구분 id·after·open_args·note)의 after 조건을 전부 충족한 줄만 엶.
충족한 줄은 Jira 순위(work_rank) 순서로 열고, 동시 진행(연 줄 중 티켓이 미완료로 확인된 것) 10개·4순위 3개 상한을 넘으면 다음 회차로 미룸.
  ticket:<키>  base 가 dev 인 병합 PR 중 제목·브랜치에 키가 단어 경계로 있는 것이 하나 이상
  pr:<번호>    그 PR 이 병합됨, base 가 dev
연 줄은 상태 파일의 opened 에 id 로 기록하고 다시 열지 않음(대기표는 고치지 않음). 알림 실패는 다음 회차에 알림만 다시 보냄.
feature_open 실패는 기록하지 않아 다음 회차에 다시 시도. gh 조회 실패는 그 줄만 건너뜀(미충족으로 보지 않음, 로그 결과 gh_error).
상태 파일이 손상되면 bad_state 로 아무 줄도 열지 않음. 상태 파일을 못 쓰면 state_failed 로 그 회차의 나머지 줄을 열지 않음(기록 없이 열면 회차마다 다시 엶).
open_failed·gh_error·bad_row·bad_state·state_failed 는 Slack 경고(--kind warn --from feature_queue). 같은 줄·결과는 slack_notify 의 하루 1회 판정으로 10분 주기에도 한 번만.
같은 상태 파일을 쓰는 회차가 이미 돌고 있으면 아무것도 하지 않음(파일 잠금).

로그: 이미 연 줄은 회차마다 요약 한 줄(id=-), 나머지는 줄마다 한 줄 '<시각> 회차=<회차> id=<줄 id> 결과=<결과> <설명>' 을 표준 출력에. 결과 waiting·opened·open_failed·gh_error·notify_failed·done·would_open·bad_row·bad_state·state_failed
환경: LRM_FEATURE_QUEUE_TSV 대기표 · LRM_FEATURE_QUEUE_STATE 상태 파일(기본 ~/.config/lrm-hubs/feature-queue.state.json)
      LRM_GH gh 실행 파일 · LRM_FEATURE_OPEN feature_open.sh · LRM_NOTIFY slack_notify.sh · LRM_REPO 조회 저장소
종료 코드: 0 회차 정상(대기 포함) · 1 gh·feature_open·알림·대기표 줄·상태 파일 쓰기 중 실패 있음 · 2 인자 오류·대기표 없음·상태 파일 손상 · 3 다른 회차 실행 중
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))  # 링크 설치에서도 저장소의 대기표·feature_open 을 찾음

# ---------- 정책값(한 곳) ----------
BASE_BRANCH = "dev"
INTERVAL_SEC = 600  # --once 없이 돌 때 회차 간격. launchd plist 의 StartInterval 과 같은 값
PR_LIMIT = 300  # 최근 병합 PR 조회 수(브랜치 이름에만 키가 있는 PR 대비)
SEARCH_LIMIT = 50  # 키 검색 조회 수(오래전 병합 대비)
GH_TIMEOUT_SEC = 120
OPEN_TIMEOUT_SEC = 1800  # 허브 생성·코디네이터 기동까지 기다림
NOTIFY_TIMEOUT_SEC = 60
GH_FALLBACK = ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")  # launchd 짧은 PATH 대비
DEFAULT_REPO = "Basakansoft/LoveRevolutionMaker"
STATE_DIR = "~/.config/lrm-hubs"  # install.sh 설치 위치와 같음
STATE_NAME = "feature-queue.state.json"
NOTIFY_TAG = "feature-queue"
NOTIFY_FROM = "feature_queue"  # slack_notify --from: 하루 1회 판정 키
# 경고 알림 결과별 원인·조치. 여기 없는 결과는 경고하지 않음
WARN_HINTS = {
    "open_failed": ("선행 조건은 충족됐는데 feature_open.sh 가 실패함", "feature-queue.log 의 종료 줄 확인(Orca 실행·스프린트 시작일 파일·gh 인증)"),
    "gh_error": ("gh 조회 실패로 착수 여부를 판정 못 함", "gh auth status 확인"),
    "bad_row": ("대기표 줄 형식 오류로 이 줄을 건너뜀", "hubs/feature_queue.tsv 의 해당 줄 수정"),
    "bad_state": ("상태 파일을 읽을 수 없어 모든 줄 착수 중단", "상태 파일 내용 확인 뒤 고치거나 다른 이름으로 옮김(옮기면 연 줄 기록도 사라짐)"),
    "state_failed": ("상태 파일 쓰기 실패로 이 회차 착수 중단", "상태 폴더 쓰기 권한·디스크 여유 확인"),
}
# 순위(work_rank) 기반 착수 순서. 연 줄 중 티켓이 미완료로 확인된 것(ticket_open)만 동시 진행으로 셈
FEATURE_MAX = 10  # 기능 코디네이터 동시 상한
SIDE_RANK, SIDE_MAX = 4, 3  # 따로 떨어진 리팩터링·문서는 동시 3개까지(12-15 오너 승인)
UNKNOWN_RANK = 5  # 순위 모름은 맨 뒤
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COND_RE = re.compile(r"^(ticket|pr):(\S+)$")

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_LOCKED = 0, 1, 2, 3


class GhError(Exception):
    pass


class StateError(Exception):
    pass


def env_path(name, default):
    return os.path.expanduser(os.environ.get(name) or default)


def table_path():
    return env_path("LRM_FEATURE_QUEUE_TSV", os.path.join(HERE, "..", "feature_queue.tsv"))


def state_path():
    return env_path("LRM_FEATURE_QUEUE_STATE", os.path.join(STATE_DIR, STATE_NAME))


def gh_bin():
    if os.environ.get("LRM_GH"):
        return os.environ["LRM_GH"]
    return shutil.which("gh") or next((p for p in GH_FALLBACK if os.access(p, os.X_OK)), "gh")


def repo():
    return os.environ.get("LRM_REPO") or DEFAULT_REPO


def parse_after(text):
    """'ticket:LRM-1,pr:2' → [('ticket','LRM-1'), ('pr','2')]. 형식 오류는 ValueError"""
    conds = []
    for part in text.split(","):
        m = COND_RE.match(part.strip())
        if not m or (m.group(1) == "pr" and not m.group(2).isdigit()):
            raise ValueError(f"조건 형식 오류: {part!r} — ticket:<키> 또는 pr:<번호>")
        conds.append((m.group(1), m.group(2)))
    return conds


def read_table(path):
    """대기표 → (줄 목록, 형식 오류 목록). 줄은 {id, after, args}"""
    rows, bad, seen = [], [], set()
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip() or line.startswith("#"):
                continue
            cols = line.rstrip("\n").split("\t")
            rid = cols[0].strip() if cols else ""
            try:
                if len(cols) < 3 or not ID_RE.match(rid):
                    raise ValueError(f"{n}행: 칸 수 {len(cols)}·id {rid!r} — 탭 구분 id·after·open_args·note")
                if rid in seen:  # 완료 기록이 id 기준이라 둘째 줄은 조용히 건너뛰어짐
                    raise ValueError(f"{n}행: id {rid!r} 중복 — 다른 id 로 바꿈")
                seen.add(rid)
                rows.append({"id": rid, "after": parse_after(cols[1]), "args": shlex.split(cols[2])})
            except ValueError as err:
                bad.append((rid or f"line{n}", str(err)))
    return rows, bad


def gh_json(*args):
    try:
        res = subprocess.run([gh_bin(), *args], capture_output=True, text=True, timeout=GH_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise GhError(f"gh 실행 실패({err}) — gh 설치·LRM_GH 확인")
    if res.returncode != 0:
        raise GhError(f"gh 종료 {res.returncode}: {res.stderr.strip()[:160]} — gh auth status 확인")
    try:
        return json.loads(res.stdout)
    except ValueError:
        raise GhError("gh 출력이 JSON 아님 — gh --version 확인")


class Checker:
    """한 회차의 gh 조회 결과를 모아 조건 판정. 같은 조회는 한 번만"""

    FIELDS = "number,title,headRefName,baseRefName"

    def __init__(self):
        self.cache = {}

    def _get(self, key, fn):
        if key not in self.cache:
            try:
                self.cache[key] = fn()
            except GhError as err:
                self.cache[key] = err
        hit = self.cache[key]
        if isinstance(hit, GhError):
            raise hit
        return hit

    def merged_list(self, search=None):
        args = ["pr", "list", "-R", repo(), "--state", "merged", "--base", BASE_BRANCH, "--json", self.FIELDS]
        args += ["--search", search, "--limit", str(SEARCH_LIMIT)] if search else ["--limit", str(PR_LIMIT)]
        prs = self._get(("list", search), lambda: gh_json(*args))
        if not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
            raise GhError("gh pr list 출력이 PR 목록 아님 — gh --version 확인")
        return prs

    def ticket_met(self, key):
        word = re.compile(rf"\b{re.escape(key)}\b")
        prs = self.merged_list() + self.merged_list(key)
        return any(p.get("baseRefName") == BASE_BRANCH and (word.search(p.get("title") or "") or word.search(p.get("headRefName") or ""))
                   for p in prs)

    def pr_met(self, number):
        info = self._get(("pr", number), lambda: gh_json("pr", "view", number, "-R", repo(), "--json", "number,state,baseRefName"))
        if not isinstance(info, dict):
            raise GhError(f"gh pr view {number} 출력이 객체 아님 — gh --version 확인")
        return info.get("state") == "MERGED" and info.get("baseRefName") == BASE_BRANCH

    def unmet(self, conds):
        """충족 안 된 조건 목록. gh 실패는 GhError 로 올림"""
        return [f"{k}:{v}" for k, v in conds if not (self.ticket_met(v) if k == "ticket" else self.pr_met(v))]


def load_state(path):
    """상태 파일 → dict. 손상·형식 오류는 StateError(빈 상태로 보면 연 줄을 다시 엶)"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"opened": {}}
    except (OSError, ValueError) as err:
        raise StateError(f"읽기 실패({err})")
    opened = data.get("opened", {}) if isinstance(data, dict) else None
    if not isinstance(opened, dict) or not all(isinstance(v, dict) for v in opened.values()):
        raise StateError("형식 오류 — {\"opened\": {<id>: {at, notified}}} 아님")
    data["opened"] = opened
    return data


def save_state(path, state):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".feature-queue.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def take_lock(path):
    """잠금 파일 fd. 이미 잡혀 있으면 None"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def stamp():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def opt(args, name):
    return next((args[i + 1] for i, a in enumerate(args[:-1]) if a == name), "")


def run_open(args):
    cmd = [env_path("LRM_FEATURE_OPEN", os.path.join(HERE, "feature_open.sh")), *args]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=OPEN_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, f"실행 실패({err})"
    tail = (res.stderr or res.stdout).strip().splitlines()[-1:] or [""]
    return res.returncode == 0, f"종료 {res.returncode} {tail[0][:160]}".strip()


def send_slack(kind, rid, text, *extra):
    cmd = [env_path("LRM_NOTIFY", os.path.join(HERE, "slack_notify.sh")), "--kind", kind, "--tag", NOTIFY_TAG,
           "--from", NOTIFY_FROM, "--subject", rid, *extra, text]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=NOTIFY_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, f"실행 실패({err})"
    return res.returncode == 0, f"종료 {res.returncode}"


def notify(row):
    name = opt(row["args"], "--name") or row["id"]
    text = (f"기능 코디네이터 자동 착수: `{name}`\n\n"
            f"• 무엇: 대기표 `{row['id']}` 줄을 `feature_open.sh` 로 엶\n"
            f"• 왜: 선행 PR 이 {BASE_BRANCH} 에 병합됨\n\n"
            f"참고: {' · '.join(f'{k}:{v}' for k, v in row['after'])}")
    return send_slack("done", row["id"], text)


def warn(rid, result, detail):
    """실패 결과 경고. --state 가 결과라 같은 줄에서 결과가 바뀌면 하루 안에도 다시 보냄"""
    why, fix = WARN_HINTS[result]
    detail = detail.replace(" / ", " - ")  # 양식 A 가 ' / ' 로 이은 줄을 거부
    text = (f"착수 대기열 경고: {rid} {result}\n\n"
            f"- 무엇: {why}\n- 왜: {detail}\n- 결과: {fix}. 고쳐질 때까지 10분마다 재시도\n\n"
            "참고: feature_queue.py")
    return send_slack("warn", rid if rid != "-" else "queue", text, "--state", result)


def rank_data():
    """work_rank 캐시. 모듈·Jira 문제면 빈 값(전부 순위 모름 → 표 순서)"""
    try:
        sys.path.insert(0, HERE)
        import work_rank
        return work_rank.cached()
    except Exception:  # noqa: BLE001
        return {"ranks": {}}


def ticket_open(row, data):
    """미완료로 확인된 티켓만 True. 키 없는 줄·캐시 밖 키는 확인할 수 없어 세지 않음(못 세면 덜 막을 뿐 영구 정지는 없음)"""
    key = opt(row["args"], "--ticket").upper()
    return bool(key) and key in data["ranks"]


def row_rank(row, data):
    """순위 1~4, 모르면 0. 모듈 문제면 0(표 순서)"""
    args = row["args"]
    try:
        import work_rank
        return work_rank.rank(f"{opt(args, '--ticket')} {opt(args, '--type')}/{row['id']}", data)
    except Exception:  # noqa: BLE001
        return 0


def run_round(dry_run):
    """한 회차. 반환은 종료 코드"""
    tbl, sp = table_path(), state_path()
    rnd = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")

    def log(rid, result, detail=""):
        if result in WARN_HINTS and not dry_run:
            ok, why = warn(rid, result, detail)
            detail += "" if ok else f" · 경고 알림 실패 {why}"
        print(f"{stamp()} 회차={rnd} id={rid} 결과={result} {detail}".rstrip(), flush=True)

    if not os.path.isfile(tbl):
        log("-", "bad_table", f"대기표 없음: {tbl} — LRM_FEATURE_QUEUE_TSV 확인")
        return EXIT_USAGE
    try:
        lock = take_lock(sp)
    except OSError as err:
        log("-", "state_failed", f"잠금 파일 생성 실패({err}) — 상태 폴더 확인")
        return EXIT_FAIL
    if lock is None:
        log("-", "locked", "다른 회차 실행 중 — 이번 회차 건너뜀")
        return EXIT_LOCKED
    try:
        rows, bad = read_table(tbl)
        rc = EXIT_FAIL if bad else EXIT_OK
        for rid, why in bad:
            log(rid, "bad_row", why)
        try:
            state = load_state(sp)
        except StateError as err:
            log("-", "bad_state", f"{sp} {err} — 열지 않음")
            return EXIT_USAGE

        def persist(rid):
            try:
                save_state(sp, state)
                return True
            except OSError as err:
                log(rid, "state_failed", f"{sp} 쓰기 실패({err}) — 이 회차 나머지 줄 열지 않음")
                return False

        if not dry_run and not persist("-"):  # 열기 전에 쓰기 가능 확인
            return EXIT_FAIL
        opened = state["opened"]
        checker = Checker()
        ready = []
        quiet = []  # 할 일 없는 완료 줄: 줄마다 쓰면 하루 144회 × 줄 수만큼 쌓임
        for row in rows:
            rid = row["id"]
            done = opened.get(rid)
            if done:
                if done.get("notified") or dry_run:
                    quiet.append(rid)
                    continue
                ok, why = notify(row)
                done["notified"] = ok
                log(rid, "done" if ok else "notify_failed", f"알림 재시도 {why}")
                rc = rc if ok else EXIT_FAIL
                if not persist(rid):
                    return EXIT_FAIL
                continue
            try:
                missing = checker.unmet(row["after"])
            except GhError as err:
                log(rid, "gh_error", f"조회 실패로 건너뜀 {err}")
                rc = EXIT_FAIL
                continue
            if missing:
                log(rid, "waiting", "미충족 " + ",".join(missing))
                continue
            ready.append(row)
        # 조건이 맞은 줄은 Jira 순위 순서로, 동시 상한 안에서만 엶
        ranks = rank_data()
        live = [r for r in rows if r["id"] in opened and ticket_open(r, ranks)]
        n_live = len(live)
        n_side = sum(1 for r in live if row_rank(r, ranks) == SIDE_RANK)
        for row in sorted(ready, key=lambda r: row_rank(r, ranks) or UNKNOWN_RANK):
            rid, rk = row["id"], row_rank(row, ranks)
            if n_live >= FEATURE_MAX:
                log(rid, "waiting", f"동시 상한 {FEATURE_MAX} — 순위 {rk}, 다음 회차")
                continue
            if rk == SIDE_RANK and n_side >= SIDE_MAX:
                log(rid, "waiting", f"4순위 동시 상한 {SIDE_MAX} — 다음 회차")
                continue
            if dry_run:
                n_live += 1
                n_side += rk == SIDE_RANK
                log(rid, "would_open", "조건 충족 — dry-run 이라 열지 않음")
                continue
            ok, why = run_open(row["args"])
            if not ok:
                log(rid, "open_failed", f"다음 회차 재시도 {why}")
                rc = EXIT_FAIL
                continue
            n_live += 1
            n_side += rk == SIDE_RANK
            opened[rid] = {"at": stamp(), "notified": False}
            if not persist(rid):  # 알림 전에 기록: 알림 실패로 두 번 여는 일 방지
                return EXIT_FAIL
            sent, nwhy = notify(row)
            opened[rid]["notified"] = sent
            if not persist(rid):
                return EXIT_FAIL
            log(rid, "opened" if sent else "notify_failed", f"feature_open {why} · 알림 {nwhy}")
            rc = rc if sent else EXIT_FAIL
        if quiet:
            log("-", "done", f"이미 연 줄 {len(quiet)}개 {','.join(quiet)}")
        return rc
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)


def build_parser():
    p = argparse.ArgumentParser(prog="feature_queue.py", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description=__doc__.split("\n\n")[0],
                                epilog="""예시:
  feature_queue.py --once --dry-run   # 조건 판정만, feature_open·알림·상태 파일 쓰기 없음(잠금 파일은 만듦)
  feature_queue.py --once             # 한 회차 실행(launchd 가 부르는 형태)
종료 코드: 0 정상 · 1 일부 실패 · 2 인자 오류·대기표 없음 · 3 다른 회차 실행 중""")
    p.add_argument("--once", action="store_true", help=f"한 회차만 돌고 끝냄. 없으면 {INTERVAL_SEC}초마다 반복")
    p.add_argument("--dry-run", action="store_true", help="판정·로그만. feature_open·알림 호출과 상태 파일 쓰기 없음. 상태 폴더와 잠금 파일(<상태 파일>.lock)은 만듦")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    while True:
        rc = run_round(args.dry_run)
        if args.once:
            return rc
        time.sleep(INTERVAL_SEC)


if __name__ == "__main__":
    sys.exit(main())
