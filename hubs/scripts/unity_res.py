#!/usr/bin/env python3
"""Unity 자원 조회·실측 기록. unity-run·unity_slot.sh 가 호출함.

사용:
  unity_res.py probe              남은 메모리·스왑아웃·부하·코어 수를 JSON 한 줄로 출력
  unity_res.py rss <pid>          pid 와 자식 프로세스 RSS 합(MB)
  unity_res.py log <JSON>         실측 한 건을 기록 파일 끝에 추가
  unity_res.py path               기록 파일 경로
  unity_res.py allow <사용 중 수>  지금 허용할 Unity 자리 수(1~6). LRM_UNITY_SLOTS 가 있으면 그 값
  unity_res.py why <사용 중 수>    허용 수와 근거 한 줄(탭 구분)
  unity_res.py tier <작업이름>     대기 등급(user·sprint·focus·maint·nightly). LRM_SLOT_TIER > LRM_SLOT_PRIORITY=1 > Jira 순위(work_rank) > 현재 스프린트 > 프로젝트 원본 > maint
  unity_res.py pick <대기 폴더>    다음 차례 대기표 파일 이름(등급 점수 + 대기 시간 가산)
  unity_res.py busy <자리 폴더>    실제로 쓰는 자리 수(트리에 Unity 가 떠 있거나 받은 지 유예 시간 안) + 슬롯 밖 Unity 수
  unity_res.py outside <자리 폴더> [--record]  슬롯 밖 Unity '<pid>\t<프로젝트 폴더>' 줄. --record 는 처음 본 pid 를 사건(unity_outside)으로 기록
환경: LRM_UNITY_METRICS(기록 파일, 기본 ~/orca/board/metrics/unity-run.jsonl)
      LRM_SYSINFO_JSON(probe 결과 고정. 시험용) LRM_UNITY_SLOT_DIR(스왑 이력 위치)
      LRM_PS_TABLE(ps 대신 읽을 'pid ppid command' 파일. 시험용)
      LRM_PROJECT_TIERS(프로젝트 등급 표 tsv: 작업이름 접두어<TAB>등급)
"""
import json
import os
import re
import subprocess
import sys
import time

# 실측 기록 위치. 설정은 여기 한 곳
METRICS = os.environ.get("LRM_UNITY_METRICS") or os.path.expanduser("~/orca/board/metrics/unity-run.jsonl")

# 동적 자리 기준. 근거: 12-01 실측 부하 4.3·남은 메모리 약 36GB 였지만 4일간 스왑아웃 4,500만(누적값이라 압박 판단엔 최근 증가량만 씀)
# 상한 6: 12-03 15:40 실측(M5 Max 18코어·64GB) CPU 유휴 52%·메모리 여유 68%·압축 13GB·Unity 1개 약 4.7GB·자리 4개 중 2개 사용, 대기 0.
# 여유가 없으면 아래 allowed() 가 메모리·부하·스왑으로 줄임. 되돌리기: LRM_UNITY_SLOTS=4 고정 또는 이 값을 4로
SLOT_MIN, SLOT_MAX = 1, 6
EST_DEFAULT_MB = 4813    # 기록 없을 때 Unity 1개 추정치. 12-03 실측 약 4.7GB(기록 367건 중앙값 3.3GB·상위 10% 4.7GB)
LOAD_PER_CORE = 2.0      # 보조 지표: CPU 유휴율을 못 잴 때만 씀. macOS 부하는 IO 대기(Spotlight·du)도 세서 CPU 52% 유휴에도 높게 나옴
IDLE_MIN_PCT = 15        # CPU 유휴율이 이 값 밑이면 압박
FREE_MIN_PCT = 25        # memory_pressure 의 free %(kern.memorystatus_level)가 이 값 밑이면 압박. 압축·회수 가능 몫을 반영한 값
EST_SAMPLES = 20         # 중앙값에 쓸 최근 기록 수
RESERVE_MB = 8192        # OS·에이전트·브라우저 몫으로 남길 메모리
SWAP_WINDOW_S = 300      # '최근' 스왑 판단 구간
SWAP_PAGES_MAX = 16384   # 구간 내 스왑아웃 허용치(16KB 페이지 기준 약 256MB)

# 받은 뒤 Unity 가 뜨기까지의 유예. verify.sh 같은 래퍼는 준비·대기 동안 Unity 없이 자리만 쥠(12-07 Unity 0개인데 자리 4개 '사용 중')
SLOT_GRACE_S = int(os.environ.get("LRM_SLOT_GRACE_S") or 180)
UNITY_BIN = "Unity.app/Contents/MacOS/Unity"
# 임포트 작업자는 에디터가 띄우는 자식이라 에디터와 함께 한 개로 봄
WORKER_MARK = "AssetImportWorker"
# 12-09: 슬롯 밖 GUI 에디터 하나가 42GB 까지 커져 스왑 150GB. 떠 있는 Unity RSS 합이 총 메모리의 이 비율을 넘으면 새 자리 없음
UNITY_RSS_MAX_PCT = 60

# 대기 등급 점수. 한 등급 차이 = 100점, 대기 18초마다 1점 → 30분 기다리면 한 등급 위와 같아짐(굶주림 방지)
# sprint: 현재 스프린트 작업(브랜치·작업 공간에 sprint-<시작일>)은 user 바로 다음. 유지보수(memprobe 등)·야간보다 앞(12-03 사용자 지시)
TIERS = {"user": 300, "sprint": 250, "focus": 200, "maint": 100, "nightly": 0}
TIER_DEFAULT = "maint"
AGE_S_PER_POINT = 18
PROJECT_TIERS = os.environ.get("LRM_PROJECT_TIERS") or os.path.expanduser("~/orca/board/project_tiers.tsv")
# 현재 스프린트 시작일. feature_open.sh 와 같은 원본(LRM_SPRINT_DATE > 설정 파일)
SPRINT_FILE = os.environ.get("LRM_SPRINT_FILE") or os.path.expanduser("~/.config/lrm-hubs/sprint-start")


def _sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout


class Probe:
    """macOS 자원 조회. 시험은 같은 메서드를 가진 가짜로 바꿔 끼움"""

    def vm(self):
        out = _sh("vm_stat")
        page = int(re.search(r"page size of (\d+)", out).group(1)) if "page size" in out else 4096
        n = {k.strip().strip('"'): int(v.strip().rstrip(".")) for k, v in re.findall(r"^([^:\n]+):\s+(\d+)\.?$", out, re.M)}
        # 즉시 쓸 수 있는 몫: free + inactive + speculative. Activity Monitor 의 '사용 가능'과 같은 기준
        avail = (n.get("Pages free", 0) + n.get("Pages inactive", 0) + n.get("Pages speculative", 0)) * page
        return {"avail_mb": avail // 2**20, "swapouts": n.get("Swapouts", 0)}

    def mem(self):
        """총 메모리와 시스템 free %. free % 는 압축·회수 가능 몫까지 반영(memory_pressure 와 같은 값)"""
        try:
            lvl = int(_sh("sysctl", "-n", "kern.memorystatus_level").strip())
        except ValueError:
            lvl = None
        try:
            total = int(_sh("sysctl", "-n", "hw.memsize").strip()) // 2**20
        except ValueError:
            total = None
        return {"free_pct": lvl, "total_mb": total}

    def cpu_idle(self):
        """1초 간격 두 번째 표본의 유휴율. 첫 표본은 부팅 뒤 누적이라 버림"""
        m = re.findall(r"([\d.]+)% idle", _sh("top", "-l", "2", "-n", "0", "-s", "1"))
        return float(m[-1]) if m else None

    def load(self):
        return float(_sh("sysctl", "-n", "vm.loadavg").split()[1])

    def cores(self):
        return int(_sh("sysctl", "-n", "hw.ncpu").strip() or 8)

    def unity_mb(self):
        """떠 있는 모든 Unity(임포트 작업자 포함) RSS 합. 슬롯 밖 에디터도 셈"""
        total = 0
        for ln in _sh("ps", "-A", "-o", "rss=,command=").splitlines():
            f = ln.split(None, 1)
            if len(f) == 2 and f[0].isdigit() and f[1].split(None, 1)[0].endswith(UNITY_BIN):
                total += int(f[0])
        return total // 1024

    def snapshot(self):
        fixed = os.environ.get("LRM_SYSINFO_JSON")
        if fixed:
            return json.loads(fixed)
        return {**self.vm(), **self.mem(), "idle": self.cpu_idle(), "load": self.load(), "cores": self.cores(),
                "unity_mb": self.unity_mb()}


def tree_rss_mb(pid, table=None):
    """pid 와 모든 자손의 RSS 합. Unity 는 셸·래퍼 아래에서 뜨므로 트리 전체를 셈"""
    if table is None:
        table = [tuple(int(x) for x in ln.split()) for ln in _sh("ps", "-A", "-o", "pid=,ppid=,rss=").splitlines() if ln.strip()]
    kids = {}
    rss = {}
    for p, pp, r in table:
        kids.setdefault(pp, []).append(p)
        rss[p] = r
    total, stack, seen = 0, [int(pid)], set()
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        total += rss.get(p, 0)
        stack += kids.get(p, [])
    return total // 1024


def ps_table():
    """(pid, ppid, command) 목록. LRM_PS_TABLE(같은 형식 파일)이 있으면 그 내용. 시험이 실제 Unity 를 세지 않게"""
    fixed = os.environ.get("LRM_PS_TABLE")
    if fixed:
        with open(fixed, encoding="utf-8") as fh:
            out = fh.read()
    else:
        out = _sh("ps", "-A", "-o", "pid=,ppid=,command=")
    rows = []
    for ln in out.splitlines():
        f = ln.split(None, 2)
        if len(f) >= 2 and f[0].isdigit() and f[1].isdigit():
            rows.append((int(f[0]), int(f[1]), f[2] if len(f) > 2 else ""))
    return rows


def tree_has_unity(pids, table):
    kids, cmd = {}, {}
    for p, pp, c in table:
        kids.setdefault(pp, []).append(p)
        cmd[p] = c
    stack, seen = list(pids), set()
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        if UNITY_BIN in cmd.get(p, ""):
            return True
        stack += kids.get(p, [])
    return False


def _slot_pids(path):
    pids = []
    for f in ("pid", "child"):
        try:
            with open(os.path.join(path, f), encoding="utf-8") as fh:
                pids.append(int(fh.read().strip()))
        except (OSError, ValueError):
            pass
    return pids


def _slot_dirs(slot_dir):
    names = sorted(os.listdir(slot_dir)) if os.path.isdir(slot_dir) else []
    return [os.path.join(slot_dir, d) for d in names if d.startswith("slot-") and os.path.isdir(os.path.join(slot_dir, d))]


def is_editor(cmd):
    """실행 파일이 Unity 인 프로세스. 명령 문자열에 경로만 든 셸·grep(12-09 실측 '$WS'·'$PWD')과 임포트 작업자는 제외"""
    exe = cmd.split(None, 1)[0] if cmd.strip() else ""
    return exe.endswith(UNITY_BIN) and WORKER_MARK not in cmd


def descendants(pids, table):
    kids = {}
    for p, pp, _ in table:
        kids.setdefault(pp, []).append(p)
    stack, seen = list(pids), set()
    while stack:
        p = stack.pop()
        if p not in seen:
            seen.add(p)
            stack += kids.get(p, [])
    return seen


def project_of(cmd):
    m = re.search(r"-projectPath[= ]+(\"[^\"]+\"|\S+)", cmd, re.I)
    return m.group(1).strip('"') if m else "?"


def outside(slot_dir, table=None):
    """슬롯 트리 밖 Unity [(pid, 프로젝트)]. open·직접 실행·래퍼가 SIGKILL 돼 launchd 로 넘어간 에디터(12-09)"""
    table = ps_table() if table is None else table
    inside = set()
    for path in _slot_dirs(slot_dir):
        inside |= descendants(_slot_pids(path), table)
    return [(p, project_of(c)) for p, _, c in table if is_editor(c) and p not in inside]


def record_outside(slot_dir, found, record=None):
    """처음 본 슬롯 밖 pid 만 사건으로 남김. 대기 루프가 5초마다 불러도 한 번만"""
    seen_path = os.path.join(slot_dir, "outside.seen")
    try:
        with open(seen_path, encoding="utf-8") as fh:
            seen = {ln.strip() for ln in fh if ln.strip()}
    except OSError:
        seen = set()
    live = {str(p) for p, _ in found}
    new = [(p, proj) for p, proj in found if str(p) not in seen]
    if record is None:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "board", "lib"))
        try:
            import incident
            record = incident.record
        except ImportError:
            record = lambda *a, **k: False  # noqa: E731
    for p, proj in new:
        record("unity_outside", f"unity-run 밖 Unity pid {p} ({proj})", source="unity_res", pid=p, project=proj)
    os.makedirs(slot_dir, exist_ok=True)
    with open(seen_path, "w", encoding="utf-8") as fh:
        fh.writelines(f"{p}\n" for p in sorted(live))
    return new


def busy(slot_dir, table=None, now=None):
    """실제 쓰는 자리 수 = 쓰는 슬롯 + 슬롯 밖 Unity. 래퍼만 살아 있고 Unity 가 없는 자리는 유예 뒤 세지 않음(자리 폴더는 소유자가 반납)"""
    table = ps_table() if table is None else table
    now = now or time.time()
    n = len(outside(slot_dir, table))
    for path in _slot_dirs(slot_dir):
        if now - os.path.getmtime(path) < SLOT_GRACE_S or tree_has_unity(_slot_pids(path), table):
            n += 1
    return n


def log(rec, path=METRICS):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **rec}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def estimate_mb(path=METRICS):
    """Unity 1개 메모리 추정치 = 최근 기록 peak_rss_mb 중앙값. 기록 없으면 기본값"""
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
    except (OSError, ValueError):
        rows = []
    v = sorted(r["peak_rss_mb"] for r in rows[-EST_SAMPLES:] if isinstance(r.get("peak_rss_mb"), int) and r["peak_rss_mb"] > 0)
    return v[len(v) // 2] if v else EST_DEFAULT_MB


def swap_delta(swapouts, now, hist_path):
    """구간 안 스왑아웃 증가량. 표본을 파일에 쌓고 구간 밖은 버림"""
    try:
        with open(hist_path, encoding="utf-8") as fh:
            hist = [tuple(map(float, ln.split())) for ln in fh if ln.strip()]
    except (OSError, ValueError):
        hist = []
    hist = [h for h in hist if now - h[0] <= SWAP_WINDOW_S] + [(now, float(swapouts))]
    os.makedirs(os.path.dirname(hist_path) or ".", exist_ok=True)
    with open(hist_path, "w", encoding="utf-8") as fh:
        fh.writelines(f"{t:.0f} {v:.0f}\n" for t, v in hist)
    return int(hist[-1][1] - hist[0][1])


def pressure(snap, swap_d):
    """압박 이유. 없으면 빈 문자열. CPU 유휴율·메모리 free % 우선, 부하는 유휴율을 못 잴 때만"""
    idle, free = snap.get("idle"), snap.get("free_pct")
    if swap_d > SWAP_PAGES_MAX:
        return f"최근 스왑 {swap_d}쪽"
    if free is not None and free < FREE_MIN_PCT:
        return f"메모리 free {free}%"
    um, total = snap.get("unity_mb"), snap.get("total_mb")
    if um and total and um * 100 > total * UNITY_RSS_MAX_PCT:
        return f"Unity 합계 {um // 1024}GB(총 {total // 1024}GB 의 {UNITY_RSS_MAX_PCT}% 초과)"
    if idle is not None:
        return f"CPU 유휴 {idle:.0f}%" if idle < IDLE_MIN_PCT else ""
    if snap["load"] > snap["cores"] * LOAD_PER_CORE:
        return f"부하 {snap['load']}"
    return ""


def avail_mb(snap):
    """쓸 수 있는 메모리. vm_stat 즉시 몫과 free %×총량(압축·회수 가능 포함) 중 큰 값"""
    by_pct = snap["total_mb"] * snap["free_pct"] // 100 if snap.get("free_pct") is not None and snap.get("total_mb") else 0
    return max(snap["avail_mb"], by_pct)


def decide(used, snap, est_mb, swap_d):
    """(허용 자리 수, 이유 한 줄). 압박이면 늘리지 않음. 실행 중 자리는 줄이지 않음"""
    mem = avail_mb(snap)
    by_mem = used + max(0, (mem - RESERVE_MB) // est_mb)
    why = pressure(snap, swap_d)
    if why:
        by_mem = used
    n = max(SLOT_MIN, min(SLOT_MAX, by_mem))
    idle = snap.get("idle")
    return n, (f"메모리 {mem // 1024}GB(free {snap.get('free_pct', '?')}%)·1개 {est_mb / 1024:.1f}GB→{by_mem} · "
               f"CPU 유휴 {'?' if idle is None else f'{idle:.0f}%'} · 부하 {snap['load']}/{snap['cores']}코어(보조)"
               f"{' · 압박: ' + why if why else ''} · 범위 {SLOT_MIN}~{SLOT_MAX}")


def allowed(used, snap, est_mb, swap_d):
    return decide(used, snap, est_mb, swap_d)[0]


def allow_cmd(used, probe, now=None):
    return why_cmd(used, probe, now)[0]


def why_cmd(used, probe, now=None):
    fixed = os.environ.get("LRM_UNITY_SLOTS")
    if fixed:
        return int(fixed), "LRM_UNITY_SLOTS 고정값"
    snap = probe.snapshot()
    hist = os.path.join(os.environ.get("LRM_UNITY_SLOT_DIR", "/tmp/lrm-unity-slots"), "swap.hist")
    return decide(used, snap, estimate_mb(), swap_delta(snap["swapouts"], now or time.time(), hist))


def project_tier(name, path=None):
    """프로젝트 우선순위 원본 조회 지점. 지금은 tsv(접두어→등급), 나중에 작업판 등으로 바꿔 끼움"""
    try:
        with open(path or PROJECT_TIERS, encoding="utf-8") as fh:
            rows = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip() and not ln.startswith("#")]
    except OSError:
        return TIER_DEFAULT
    hits = [r[1] for r in sorted(rows, key=lambda r: -len(r[0])) if len(r) > 1 and name.startswith(r[0]) and r[1] in TIERS]
    return hits[0] if hits else TIER_DEFAULT


def current_sprint(env=os.environ, path=None):
    d = env.get("LRM_SPRINT_DATE", "").strip()
    if not d:
        try:
            with open(path or SPRINT_FILE, encoding="utf-8") as fh:
                d = fh.read().strip()
        except OSError:
            return ""
    return d if re.fullmatch(r"\d{8}", d) else ""


def work_context(cwd=None):
    """스프린트 판별 재료: 작업 폴더 경로 + 현재 브랜치"""
    cwd = cwd or os.getcwd()
    branch = subprocess.run(["git", "-C", cwd, "branch", "--show-current"], capture_output=True, text=True, check=False).stdout.strip()
    return f"{cwd} {branch}"


# work_rank 순위 → 등급. 1(빌드·테스터 막힘)은 사용자 요청과 같은 자리
RANK_TIERS = {1: "user", 2: "sprint", 3: "focus", 4: "maint"}


def work_rank(text):
    """Jira 순위 1~4, 모르면 0. 모듈·캐시 문제는 0 으로 보고 기존 판정으로"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import work_rank as wr
        # 캐시만 읽음. Jira 갱신은 feature_queue(10분 주기)가 맡아 대기 루프를 막지 않음
        return wr.rank(text, data=wr.load(), fallback=False)
    except Exception:  # noqa: BLE001
        return 0


def resolve_tier(name, env=os.environ, ctx=None, ranker=None):
    """명시 등급 > 우선 요청 > Jira 키 순위 > 현재 스프린트 작업 > 프로젝트 원본 > maint. 브랜치 유형 보조 판정은 쓰지 않음(스프린트·프로젝트 표를 가림)"""
    t = env.get("LRM_SLOT_TIER", "")
    if t in TIERS:
        return t
    if env.get("LRM_SLOT_PRIORITY") == "1":
        return "user"
    text = f"{name} {work_context() if ctx is None else ctx}"
    r = (ranker or work_rank)(text)
    if r in RANK_TIERS:
        return RANK_TIERS[r]
    sprint = current_sprint(env)
    if sprint and f"sprint-{sprint}" in text:
        return "sprint"
    return project_tier(name)


def score(tier, waited_s):
    return TIERS.get(tier, TIERS[TIER_DEFAULT]) + waited_s / AGE_S_PER_POINT


def pick(qdir, now=None):
    """대기표 형식: 1행 '소유pid 이름', 2행 '등급 등록시각'. 점수 최고, 같으면 먼저 온 표"""
    now = now or time.time()
    best = None
    for f in sorted(os.listdir(qdir)):
        try:
            with open(os.path.join(qdir, f), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            tier, since = lines[1].split()[:2]
            key = (-score(tier, now - float(since)), float(since), f)
        except (OSError, IndexError, ValueError):
            key = (-score(TIER_DEFAULT, 0), now, f)
        if best is None or key < best:
            best = key
    return best[2] if best else ""


def main(argv, probe=None):
    probe = probe or Probe()
    cmd = argv[0] if argv else ""
    if cmd == "probe":
        print(json.dumps(probe.snapshot()))
    elif cmd == "rss" and len(argv) == 2:
        print(tree_rss_mb(argv[1]))
    elif cmd == "log" and len(argv) == 2:
        log(json.loads(argv[1]))
    elif cmd == "allow" and len(argv) == 2:
        print(allow_cmd(int(argv[1]), probe))
    elif cmd == "why" and len(argv) == 2:
        print("%d\t%s" % why_cmd(int(argv[1]), probe))
    elif cmd == "tier" and len(argv) == 2:
        print(resolve_tier(argv[1]))
    elif cmd == "pick" and len(argv) == 2:
        print(pick(argv[1]))
    elif cmd == "busy" and len(argv) == 2:
        print(busy(argv[1]))
    elif cmd == "outside" and len(argv) in (2, 3):
        found = outside(argv[1])
        if argv[2:] == ["--record"]:
            record_outside(argv[1], found)
        for p, proj in found:
            print(f"{p}\t{proj}")
    elif cmd == "path":
        print(METRICS)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
