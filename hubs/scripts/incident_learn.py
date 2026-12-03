#!/usr/bin/env python3
"""반복 문제 자동 학습: 사건 기록·보호 훅 거부·Unity 컴파일 오류에서 같은 원인이 반복되면 개선 카드를 만들고 결정 카드로 올림.

왜: 같은 문제(작업판 방치·Unity 백업 창·빈 서브모듈 등)를 사용자가 매번 짚어야 고쳐졌음(12-02). 기록은 쌓이는데 읽는 단계가 없었음.
하는 일: 최근 days 일 기록을 원인별로 묶고 min_count 이상이면 후보. 후보마다 작업판 개선 카드(learn:<해시>)를 만들거나 횟수를 갱신.
         새 후보·횟수가 repropose_ratio 배 이상 는 후보만 결정 카드 1장(상위 top 개)으로 올림. 고치는 일은 승인 뒤 사람·허브가 함.
규칙 값은 hubs/incident_learn.tsv 한 곳.

사용: incident_learn.py [--dry-run] [--json]
      --dry-run  카드·보고 없이 후보만 출력
환경: LRM_INCIDENT_LEARN_POLICY 규칙 표 · LRM_HUB_REPORT hub_report.py · LRM_HOOK_STATS hook_stats.py · BOARD_BD bd 실행 파일 · LRM_INCIDENT_LEARN_NOW 현재 epoch(시험용)
종료 코드: 0 성공(후보 0 포함) · 1 카드·보고 실패 · 2 규칙 표 오류
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
REQUIRED = ("days", "min_count", "top", "repropose_ratio", "incidents", "unity_logs", "unity_error_re", "ignore_re",
            "hook_stats", "recent_days", "state", "board_dir", "card_label", "key_label_prefix", "hub")
NUM_RE = re.compile(r"\b[0-9a-f]{6,40}\b|\d+")  # 커밋 해시·번호는 건마다 달라 묶음을 쪼갬
TMP = os.path.realpath(__import__("tempfile").gettempdir())
CAUSE_MAX = 70  # 원인 묶음 키 길이. 뒤쪽은 경로·번호처럼 건마다 달라 묶음을 쪼갬


def load_policy():
    path = os.environ.get("LRM_INCIDENT_LEARN_POLICY") or os.path.join(HERE, "..", "incident_learn.tsv")
    cfg = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                parts = line.rstrip("\n").split("\t")
                cfg[parts[0]] = parts[1] if len(parts) > 1 else ""
    missing = [k for k in REQUIRED if k not in cfg]
    if missing:
        raise ValueError(f"규칙 표에 없는 키: {', '.join(missing)} ({path})")
    return cfg


def cause_key(text):
    return NUM_RE.sub("N", " ".join(str(text).split()))[:CAUSE_MAX]


def from_incidents(cfg, since, ignore):
    out = []
    try:
        with open(os.path.expanduser(cfg["incidents"]), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    at = dt.datetime.fromisoformat(r["at"]).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                cause = str(r.get("cause", ""))
                if at < since or ignore.search(cause) or (r.get("state") and os.path.realpath(str(r["state"])).startswith(TMP)):
                    continue  # 임시 상태 파일 = 시험이 남긴 기록
                out.append((f"사건 {r.get('kind', '?')}", cause_key(cause), cause[:200], at))
    except OSError:
        pass
    return out


def from_hooks(cfg, days):
    if cfg["hook_stats"] != "on":
        return []
    script = os.environ.get("LRM_HOOK_STATS") or os.path.join(HERE, "hook_stats.py")
    try:
        p = subprocess.run([sys.executable, script, "--days", str(days), "--json", "--top", "50"],
                           capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        reasons = json.loads(p.stdout).get("reasons") or [] if p.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return []
    now = time.time()  # 훅 집계는 건별 시각이 없어 지금 일어난 것으로 봄
    return [("훅 거부", cause_key(r.get("reason", "")), str(r.get("sample", ""))[:200], now)
            for r in reasons for _ in range(int(r.get("count") or 0))]


def from_unity(cfg, since):
    pat, out = re.compile(cfg["unity_error_re"]), []
    for g in cfg["unity_logs"].split(","):
        for path in glob.glob(os.path.expanduser(g.strip())):
            try:
                if os.path.getmtime(path) < since:
                    continue
                at = os.path.getmtime(path)
                with open(path, encoding="utf-8", errors="replace") as f:
                    seen = set()
                    for line in f:
                        m = pat.search(line)
                        if m and line not in seen:  # 같은 로그 안 같은 줄은 한 번(재컴파일마다 반복 출력)
                            seen.add(line)
                            out.append(("Unity 컴파일 오류", m.group(1), line.strip()[:200], at))
            except OSError:
                continue
    return out


def group(rows, min_count, recent):
    """recent 이후 한 번도 안 난 원인은 이미 고쳐진 것으로 보고 뺌(12-01 이후 멈춘 '원글 채널' 67건 같은 경우)"""
    groups = {}
    for source, key, sample, at in rows:
        g = groups.setdefault((source, key), {"source": source, "key": key, "count": 0, "sample": sample, "last": 0})
        g["count"] += 1
        g["last"] = max(g["last"], at)
    found = [g for g in groups.values() if g["count"] >= min_count and g["last"] >= recent]
    for g in found:
        g["id"] = hashlib.sha1(f"{g['source']}|{g['key']}".encode()).hexdigest()[:8]
    return sorted(found, key=lambda g: -g["count"])


class Board:
    def __init__(self, cfg):
        self.dir = os.path.expanduser(cfg["board_dir"])
        self.bin = os.environ.get("BOARD_BD", "bd")
        self.kind, self.prefix = cfg["card_label"], cfg["key_label_prefix"]

    def bd(self, *args):
        p = subprocess.run([self.bin, *args], cwd=self.dir, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr

    def upsert(self, g, days):
        """원인별 개선 카드 id. 열린 카드가 있으면 설명만 갱신, 없으면 만듦"""
        label = self.prefix + g["id"]
        rc, out, _ = self.bd("list", "--label", label, "--json", "-n", "0")
        cards = [c for c in json.loads(out or "[]") if c.get("status") != "closed"] if rc == 0 else []
        desc = (f"최근 {days}일 {g['count']}회 반복({g['source']}).\n원인: {g['key']}\n예: {g['sample']}\n"
                "할 일: 같은 실수가 다시 나지 않게 구조(훅·스크립트 검사·기본값)로 막는다. make-mistakes-impossible 기준.")
        if cards:
            rc, _, err = self.bd("update", cards[0]["id"], "--description", desc)
            return cards[0]["id"] if rc == 0 else None
        title = f"[반복 {g['count']}회] {g['source']}: {g['key'][:40]}"
        rc, out, err = self.bd("create", title, "--labels", f"{self.kind},{label}", "--description", desc, "--json")
        try:
            return json.loads(out)["id"] if rc == 0 else None
        except (ValueError, KeyError, TypeError):
            return None


def due(groups, state, ratio):
    """처음 보거나 횟수가 ratio 배 이상 는 후보만 다시 올림(같은 후보를 매일 묻지 않음)"""
    return [g for g in groups if g["count"] >= ratio * state.get(g["id"], 0) or g["id"] not in state]


def send(cfg, picks, cards, dry):
    lines = [f"반복 문제 {len(picks)}건 구조 개선 착수"]
    lines += [f"• {i}. {g['source']} {g['count']}회: {g['key'][:50]}" for i, g in enumerate(picks, 1)]
    lines += ["배경: 같은 문제가 기록에서 반복됨. 사람이 짚기 전에 구조로 막을 후보.",
              "용어: 개선 카드 — 작업판의 kind:improve 카드(" + ", ".join(c for c in cards if c) + ")"]
    did = "D-LEARN" + hashlib.sha1("".join(g["id"] for g in picks).encode()).hexdigest()[:6]
    cmd = [sys.executable, os.environ.get("LRM_HUB_REPORT") or os.path.join(HERE, "hub_report.py"), "add",
           "--hub", cfg["hub"], "--task", "없음", "--kind", "decide", "--text", "\n".join(lines),
           "--options", "1=착수 => 개선 카드를 진행 대기로 두고 허브가 처리,2=보류 => 횟수가 두 배가 되면 다시 물음",
           "--recommend", "1", "--decision-id", did, "--reversible", "쉬움", "--no-doc"]
    if dry:
        cmd.append("--dry-run")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        print(f"오류: 결정 카드 기록 실패 — {(p.stderr or p.stdout).strip()[:200]}", file=sys.stderr)
    return p.returncode == 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="incident_learn", description="반복 문제를 개선 카드·결정 카드로 올림. 규칙은 incident_learn.tsv")
    ap.add_argument("--dry-run", action="store_true", help="카드·보고 없이 후보만 출력")
    ap.add_argument("--json", action="store_true", help="후보를 JSON 으로 출력")
    args = ap.parse_args(argv)
    try:
        cfg = load_policy()
        days, ratio = int(cfg["days"]), float(cfg["repropose_ratio"])
        ignore = re.compile(cfg["ignore_re"])
    except (OSError, ValueError, re.error) as e:
        print(f"오류: {e}. 조치: hubs/incident_learn.tsv 확인", file=sys.stderr)
        return 2
    os.environ["PATH"] = os.environ.get("PATH", "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"  # launchd 짧은 PATH 에서 bd 찾기
    now = float(os.environ.get("LRM_INCIDENT_LEARN_NOW") or time.time())
    since = now - days * 86400
    rows = from_incidents(cfg, since, ignore) + from_hooks(cfg, days) + from_unity(cfg, since)
    groups = group(rows, int(cfg["min_count"]), now - float(cfg["recent_days"]) * 86400)
    state_path = os.path.expanduser(cfg["state"])
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    picks = due(groups, state, ratio)[:int(cfg["top"])]
    if args.json:
        print(json.dumps({"candidates": groups, "propose": [g["id"] for g in picks]}, ensure_ascii=False))
    else:
        for g in groups:
            print(f"{'*' if g in picks else ' '} {g['count']:4d}  {g['source']}: {g['key']}")
    if args.dry_run or not picks:
        return 0
    board = Board(cfg)
    cards = [board.upsert(g, days) for g in picks]
    ok = send(cfg, picks, cards, False)
    if ok:
        state.update({g["id"]: g["count"] for g in picks})
        os.makedirs(os.path.dirname(state_path) or ".", exist_ok=True)
        with open(state_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(state_path + ".tmp", state_path)
    return 0 if ok and all(cards) else 1


if __name__ == "__main__":
    sys.exit(main())
