"""화면 변경 PR 의 비포·애프터 캡처 경고(12-18 오너): LRM 에서 .prefab·.unity·UI .cs 가 바뀌었는데 본문에 표·'캡처 없음' 이 없으면 알림. 막지 않음."""
import json
import re
import subprocess

REPOS = re.compile(r"(?:^|/)LoveRevolutionMaker$")
SCREEN = re.compile(r"\.(?:prefab|unity|uxml|uss)$|/UI/.*\.cs$|(?:View|Popup|Panel|Window)\.cs$")
TABLE = re.compile(r"\|\s*비포\s*\|\s*애프터\s*\|")
NONE = re.compile(r"캡처 없음\s*:")
MSG = ("화면 변경 파일({files})이 있는데 PR 본문에 '| 비포 | 애프터 |' 표도 '캡처 없음: <이유>' 도 없음. "
       "gh pr edit {n} --body-file <본문> --attach '<캡처>#<설명>' 로 넣기(create-pr 「화면 캡처」). 경고만, ready 는 진행됨")


def warn(repo, files, body):
    if not REPOS.search(repo or ""):
        return None
    hit = [f for f in files if SCREEN.search(f)]
    if not hit or TABLE.search(body or "") or NONE.search(body or ""):
        return None
    return hit


def check(repo, num):
    """조회 실패는 경고 없이 통과"""
    try:
        out = subprocess.run(["gh", "pr", "view", str(num), "-R", repo, "--json", "files,body"],
                             capture_output=True, text=True, timeout=20)
        d = json.loads(out.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    hit = warn(repo, [f.get("path", "") for f in d.get("files") or []], d.get("body", ""))
    if not hit:
        return None
    return MSG.format(files=", ".join(hit[:3]) + (" 외" if len(hit) > 3 else ""), n=num)
