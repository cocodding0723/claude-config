#!/usr/bin/env python3
"""Unity 자원 조회·실측 기록. unity-run·unity_slot.sh 가 호출함.

사용:
  unity_res.py probe              남은 메모리·스왑아웃·부하·코어 수를 JSON 한 줄로 출력
  unity_res.py rss <pid>          pid 와 자식 프로세스 RSS 합(MB)
  unity_res.py log <JSON>         실측 한 건을 기록 파일 끝에 추가
  unity_res.py path               기록 파일 경로
환경: LRM_UNITY_METRICS(기록 파일, 기본 ~/orca/board/metrics/unity-run.jsonl)
      LRM_SYSINFO_JSON(probe 결과 고정. 시험용)
"""
import json
import os
import re
import subprocess
import sys
import time

# 실측 기록 위치. 설정은 여기 한 곳
METRICS = os.environ.get("LRM_UNITY_METRICS") or os.path.expanduser("~/orca/board/metrics/unity-run.jsonl")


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


def main(argv, probe=None):
    probe = probe or Probe()
    cmd = argv[0] if argv else ""
    if cmd == "probe":
        print(json.dumps(probe.snapshot()))
    elif cmd == "rss" and len(argv) == 2:
        print(tree_rss_mb(argv[1]))
    elif cmd == "log" and len(argv) == 2:
        log(json.loads(argv[1]))
    elif cmd == "path":
        print(METRICS)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
