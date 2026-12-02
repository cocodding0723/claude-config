#!/usr/bin/env python3
"""Unity 자원 조회·실측 기록. unity-run·unity_slot.sh 가 호출함.

사용:
  unity_res.py probe              남은 메모리·스왑아웃·부하·코어 수를 JSON 한 줄로 출력
  unity_res.py rss <pid>          pid 와 자식 프로세스 RSS 합(MB)
  unity_res.py log <JSON>         실측 한 건을 기록 파일 끝에 추가
  unity_res.py path               기록 파일 경로
  unity_res.py allow <사용 중 수>  지금 허용할 Unity 자리 수(1~4). LRM_UNITY_SLOTS 가 있으면 그 값
  unity_res.py tier <작업이름>     대기 등급(user·focus·maint·nightly). LRM_SLOT_TIER > LRM_SLOT_PRIORITY=1 > 프로젝트 원본 > maint
  unity_res.py pick <대기 폴더>    다음 차례 대기표 파일 이름(등급 점수 + 대기 시간 가산)
환경: LRM_UNITY_METRICS(기록 파일, 기본 ~/orca/board/metrics/unity-run.jsonl)
      LRM_SYSINFO_JSON(probe 결과 고정. 시험용) LRM_UNITY_SLOT_DIR(스왑 이력 위치)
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
SLOT_MIN, SLOT_MAX = 1, 4
EST_DEFAULT_MB = 6144    # 기록 없을 때 Unity 1개 추정치. 12GB 는 남은 26.8GB 에서 자리 1개만 나옴(12-02). 실측이 쌓이면 중앙값으로 대체
LOAD_PER_CORE = 2.0      # 부하 > 코어×이 값이면 압박. 짧은 프로세스가 많아 부하가 코어 수를 넘어도 CPU 유휴 35~49%(11-25 실측)
EST_SAMPLES = 20         # 중앙값에 쓸 최근 기록 수
RESERVE_MB = 8192        # OS·에이전트·브라우저 몫으로 남길 메모리
SWAP_WINDOW_S = 300      # '최근' 스왑 판단 구간
SWAP_PAGES_MAX = 16384   # 구간 내 스왑아웃 허용치(16KB 페이지 기준 약 256MB)

# 대기 등급 점수. 한 등급 차이 = 100점, 대기 18초마다 1점 → 30분 기다리면 한 등급 위와 같아짐(굶주림 방지)
TIERS = {"user": 300, "focus": 200, "maint": 100, "nightly": 0}
TIER_DEFAULT = "maint"
AGE_S_PER_POINT = 18
PROJECT_TIERS = os.environ.get("LRM_PROJECT_TIERS") or os.path.expanduser("~/orca/board/project_tiers.tsv")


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

    def load(self):
        return float(_sh("sysctl", "-n", "vm.loadavg").split()[1])

    def cores(self):
        return int(_sh("sysctl", "-n", "hw.ncpu").strip() or 8)

    def snapshot(self):
        fixed = os.environ.get("LRM_SYSINFO_JSON")
        if fixed:
            return json.loads(fixed)
        return {**self.vm(), "load": self.load(), "cores": self.cores()}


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


def allowed(used, snap, est_mb, swap_d):
    """허용 자리 수. 압박(최근 스왑 증가·부하 > 코어×LOAD_PER_CORE)이면 늘리지 않음. 실행 중 자리는 줄이지 않음"""
    by_mem = used + max(0, (snap["avail_mb"] - RESERVE_MB) // est_mb)
    if swap_d > SWAP_PAGES_MAX or snap["load"] > snap["cores"] * LOAD_PER_CORE:
        by_mem = used
    return max(SLOT_MIN, min(SLOT_MAX, by_mem))


def allow_cmd(used, probe, now=None):
    fixed = os.environ.get("LRM_UNITY_SLOTS")
    if fixed:
        return int(fixed)
    snap = probe.snapshot()
    hist = os.path.join(os.environ.get("LRM_UNITY_SLOT_DIR", "/tmp/lrm-unity-slots"), "swap.hist")
    return allowed(used, snap, estimate_mb(), swap_delta(snap["swapouts"], now or time.time(), hist))


def project_tier(name, path=None):
    """프로젝트 우선순위 원본 조회 지점. 지금은 tsv(접두어→등급), 나중에 작업판 등으로 바꿔 끼움"""
    try:
        with open(path or PROJECT_TIERS, encoding="utf-8") as fh:
            rows = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip() and not ln.startswith("#")]
    except OSError:
        return TIER_DEFAULT
    hits = [r[1] for r in sorted(rows, key=lambda r: -len(r[0])) if len(r) > 1 and name.startswith(r[0]) and r[1] in TIERS]
    return hits[0] if hits else TIER_DEFAULT


def resolve_tier(name, env=os.environ):
    t = env.get("LRM_SLOT_TIER", "")
    if t in TIERS:
        return t
    if env.get("LRM_SLOT_PRIORITY") == "1":
        return "user"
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
    elif cmd == "tier" and len(argv) == 2:
        print(resolve_tier(argv[1]))
    elif cmd == "pick" and len(argv) == 2:
        print(pick(argv[1]))
    elif cmd == "path":
        print(METRICS)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
