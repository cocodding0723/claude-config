"""야간 실기기 PR 스모크 공용: 정책 표(pr-smoke.tsv)·모드·회차 폴더·JSON 읽고 쓰기.

회차 폴더: <작업 폴더>/qa/pr-smoke/<day>/
  scenarios.json  수집 결과(PR별 시나리오)
  runs/<pr>-<기기>/  run.json·video.mp4·logcat.txt·exit-info.txt·screen.png
  verdicts.json   판정
  filed.json      발급·큐 결과
  report/         아침 보고 페이지(index.html·videos/)
day 는 수집 시각의 로컬 날짜. 23:00 회차가 다음 날 07:00 보고까지 같은 day 를 씀(--day 로 지정).
"""
import contextlib
import datetime
import json
import os
import re
import time

import qa_fix
import qa_policy

OFF, DRY, ON = "off", "dry", "on"
MODE_FILE = "qa-pr-smoke.mode"
POLICY_FILE = "pr-smoke.tsv"
LIST_KEYS = ("qa_heading", "skip_path", "skip_ext", "area_rule", "device", "log_error", "log_ignore", "jira_labels", "boot_fail", "login_screen")
OPTIONAL = {"entry_cmd": "", "apk_branch": ""}
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Device:
    def __init__(self, cell: str) -> None:
        parts = cell.split(":")
        if len(parts) != 3 or parts[2] not in ("wipe", "keep") or not parts[0]:
            raise qa_policy.PolicyError(f"device 형식 오류(시리얼:이름:wipe|keep): {cell}")
        self.serial, self.name, self.wipe = parts[0], parts[1], parts[2] == "wipe"

    def as_dict(self) -> dict:
        return {"serial": self.serial, "name": self.name, "wipe": self.wipe}


class Policy:
    """키는 쓰는 곳에서 text·num 으로 읽음(없으면 PolicyError). 목록 키는 lists, 기기는 devices"""

    def __init__(self, path: str) -> None:
        self.raw = qa_policy.Policy(path)
        self.lists = {k: self.raw.items(k) for k in LIST_KEYS}
        self.devices = [Device(c) for c in self.lists["device"]]
        if not self.devices:
            raise qa_policy.PolicyError("device 줄이 없음 — pr-smoke.tsv 에 시리얼:이름:wipe|keep 추가")

    def text(self, key: str) -> str:
        if key in OPTIONAL:
            return (self.raw.items(key) or [OPTIONAL[key]])[0]
        return self.raw.text(key)

    def num(self, key: str) -> int:
        return self.raw.num(key)

    def real(self, key: str) -> float:
        try:
            return float(self.raw.text(key))
        except ValueError:
            raise qa_policy.PolicyError(f"정책 표 값이 수가 아님: {key}") from None

    def path(self, key: str) -> str:
        return os.path.expanduser(self.text(key))

    def area_rules(self) -> list:
        """[(경로 일부, 영역, 입구 id)]"""
        out = []
        for cell in self.lists["area_rule"]:
            parts = cell.split(":")
            if len(parts) != 3:
                raise qa_policy.PolicyError(f"area_rule 형식 오류(경로 일부:영역:입구): {cell}")
            out.append(tuple(parts))
        return out


def hub_dir() -> str:
    return qa_fix.hub_dir()


def policy_path(root: str) -> str:
    return os.environ.get("LRM_PR_SMOKE_POLICY") or os.path.join(root, POLICY_FILE)


def mode(root: str) -> str:
    return qa_fix.read_mode(os.environ.get("LRM_PR_SMOKE_MODE") or os.path.join(root, MODE_FILE))


def now() -> float:
    """LRM_PR_SMOKE_NOW(epoch 초)는 시험용"""
    return float(os.environ.get("LRM_PR_SMOKE_NOW") or time.time())


def today(at: float = None) -> str:
    return datetime.date.fromtimestamp(now() if at is None else at).isoformat()


def day_dir(root: str, day: str) -> str:
    if not DAY_RE.match(day or ""):
        raise ValueError(f"day 형식 오류(YYYY-MM-DD): {day}")
    return os.path.join(root, "qa", "pr-smoke", day)


def read_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def run_dir(day_path: str, pr: int, device_name: str) -> str:
    return os.path.join(day_path, "runs", f"{pr}-{device_name}")


def compress(pol: Policy, src: str, dst: str, run=None) -> str:
    """보고·티켓용 영상 압축(ffmpeg, video_args). 이미 있으면 다시 만들지 않음. 실패하면 빈 문자열.
    임시 파일에 쓰고 성공해야 옮김: 실패한 반쪽 파일이 다음 회차에 완성본으로 쓰이지 않게"""
    import shlex
    import subprocess
    if os.path.isfile(dst):
        return dst
    if not os.path.isfile(src):
        return ""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part.mp4"
    try:
        (run or subprocess.run)(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", src, *shlex.split(pol.text("video_args")), part],
                                check=True, capture_output=True, timeout=600)
        os.replace(part, dst)
    except (subprocess.SubprocessError, OSError):
        with contextlib.suppress(OSError):
            os.remove(part)
        return ""
    return dst


def clip_name(pr: int, device: str) -> str:
    return f"pr{pr}-{device}.mp4"
