#!/usr/bin/env python3
"""주디봇 배포 실행기(main 병합 기준): dev→main 병합 + 버전 패치+1 → Mac·Windows IL2CPP 빌드 → Steam 업로드 → PR 병합·태그 → 스레드 보고.

빌드·검사·스테이징·업로드는 게임 저장소의 scripts/steam_delivery.py 를 그대로 부름(런북 docs/plans/development-automation/07-steam-delivery.md).
흐름: origin/main 에서 origin/<원천>(기본 dev)을 --no-ff 병합 → bundleVersion 패치+1 커밋 → 임시 브랜치 deploy/v<버전> push
  (Windows 원격 빌드는 push 된 커밋만 빌드) → 빌드·업로드
  성공: deploy/v<버전> → main PR 을 만들어 병합(main 은 PR 로만 병합, docs/rules/release.md) → 그 main 병합 커밋 SHA 에 태그 v<버전>
  실패·미리보기: main·태그는 그대로, 임시 브랜치만 삭제
같은 버전 태그가 이미 있거나 main 이 빌드 중 앞으로 나가면 병합·태그하지 않고 보고.
Steamworks 기본 브랜치 반영(SetLive)은 하지 않고 안내만. Steam 계정·토큰은 환경 변수(ALLADRIFT_STEAMCMD·ALLADRIFT_STEAM_USER)와 SteamCMD 로그인 캐시만 씀.

설정: ~/.config/lrm-hubs/deploy.alladrift.json (LRM_DEPLOY_CONF 로 바꿈)
  repo 배포 전용 체크아웃(작업하지 않는 사본) · out_root 빌드 결과 상위 폴더 · keep 남길 이전 결과 수 · min_free_gb 빌드 전 최소 여유
  remote Windows ssh 별칭 · remote_env ALLADRIFT_REMOTE_* 값 · branches main 에 병합할 수 있는 원천 브랜치 · allow 명령 허용 Discord 사용자 ID
명령: qa_deploy.py run --branch <원천> --thread <스레드ID> [--preview] · qa_deploy.py plan --branch <원천>(버전·병합할 커밋 목록 JSON)
종료 코드: 0 성공, 1 단계 실패, 2 설정·인자 오류, 4 다른 배포 진행 중
"""
import argparse
import concurrent.futures
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_discord  # noqa: E402

DIR = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
CONF = os.environ.get("LRM_DEPLOY_CONF") or os.path.join(DIR, "deploy.alladrift.json")
SETTINGS = "ProjectSettings/ProjectSettings.asset"
VERSION_LINE = re.compile(r"^(  bundleVersion: )(\S+)\s*$", re.MULTILINE)
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
BUILD_TIMEOUT_S = 4 * 3600
UPLOAD_TIMEOUT_S = 3600
EXIT_FAIL, EXIT_CONF, EXIT_BUSY = 1, 2, 4


def load_env(path: str) -> dict:
    """discord-bot.env 읽기. 수신기(qa_discord_socket)를 import 하면 순환 import 라 따로 둠"""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    return out


class Fail(Exception):
    pass


def load_conf() -> dict:
    with open(CONF, encoding="utf-8") as f:
        c = json.load(f)
    for k in ("repo", "out_root"):
        c[k] = os.path.expanduser(c[k])
    c.setdefault("keep", 2)
    c.setdefault("min_free_gb", 40)
    c.setdefault("branches", ["dev"])
    return c


class Reporter:
    """스레드 진행 보고. 줄마다 시작부터 걸린 시간(분)을 붙임. 보고 실패해도 배포는 계속(로그에만 남김)"""

    def __init__(self, thread: str) -> None:
        self.start = time.time()
        env = load_env(os.path.join(DIR, "discord-bot.env"))
        self.api, self.thread = qa_discord.Rest(env.get("DISCORD_BOT_TOKEN", "")), thread

    def say(self, text: str) -> None:
        text = f"[{(time.time() - self.start) / 60:.0f}분] {text}"
        print(text, flush=True)
        if not self.thread:
            return
        try:
            self.api.call("POST", f"/channels/{self.thread}/messages", {"content": text[:1990], "allowed_mentions": {"parse": []}})
        except qa_discord.ApiError as err:
            print(f"보고 실패 {err}", file=sys.stderr)


def git(repo: str, *args, check=True) -> str:
    res = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise Fail(f"git {args[0]} 실패: {(res.stderr or '').strip().splitlines()[-1:] }")
    return res.stdout.strip()


def next_version(current: str, tags: list) -> str:
    """bundleVersion 이 최신 태그와 같으면 patch+1. 더 높은 major·minor 의 patch 0 이면 그대로(release_version.py 와 같은 규칙)"""
    cur = tuple(int(x) for x in current.split("."))
    vers = [tuple(map(int, m.groups())) for m in (TAG_RE.match(t) for t in tags) if m]
    if not vers:
        return current
    latest = max(vers)
    if cur[:2] > latest[:2] and cur[2] == 0:
        return current
    if cur != latest:
        raise Fail(f"bundleVersion {current} 이 최신 태그 v{'.'.join(map(str, latest))} 와 다름 — 사람이 맞춘 뒤 다시")
    return f"{latest[0]}.{latest[1]}.{latest[2] + 1}"


def prepare(c: dict, branch: str) -> dict:
    """배포 사본을 origin/main 에 맞추고 버전·병합할 커밋 목록 반환. 병합은 하지 않음"""
    repo = c["repo"]
    if branch not in c["branches"]:
        raise Fail(f"main 에 병합할 수 있는 브랜치 아님: {branch} (허용 {', '.join(c['branches'])})")
    if git(repo, "status", "--porcelain"):
        raise Fail("배포 사본에 커밋 안 된 변경이 있음 — 사본에서 작업하지 않음, 직접 정리 필요")
    git(repo, "fetch", "--prune", "--tags", "origin")
    git(repo, "checkout", "-q", "--detach", "origin/main")
    found = VERSION_LINE.findall(open(os.path.join(repo, SETTINGS), encoding="utf-8").read())
    if len(found) != 1:
        raise Fail("bundleVersion 줄이 하나가 아님")
    current = found[0][1]
    version = next_version(current, git(repo, "tag", "-l", "--merged", "origin/main", "v*").splitlines())
    if git(repo, "tag", "-l", f"v{version}"):
        raise Fail(f"태그 v{version} 이 이미 있음 — 중단")
    commits = git(repo, "log", "--oneline", "--no-merges", f"origin/main..origin/{branch}").splitlines()
    return {"current": current, "next": version, "commits": commits}


def merge_source(c: dict, branch: str) -> None:
    """main 위에 원천 브랜치를 --no-ff 병합. 충돌이면 되돌리고 실패"""
    res = subprocess.run(["git", "-C", c["repo"], "merge", "--no-ff", "-q", "-m", f"merge: {branch} main 병합(주디봇 배포)", f"origin/{branch}"],
                         capture_output=True, text=True)
    if res.returncode != 0:
        files = git(c["repo"], "diff", "--name-only", "--diff-filter=U", check=False).splitlines()
        git(c["repo"], "merge", "--abort", check=False)
        raise Fail(f"{branch} → main 병합 충돌: {', '.join(files)[:500] or '원인 불명'} — 사람이 해결 필요")
    if not os.path.exists(os.path.join(c["repo"], "scripts", "steam_delivery.py")):
        raise Fail("병합 결과에 scripts/steam_delivery.py 없음(Steam 빌드 도구 #175 가 dev 에 아직 병합되지 않음)")


def bump(c: dict, version: str) -> str:
    """bundleVersion 을 바꾼 커밋을 만들고 해시 반환"""
    repo, path = c["repo"], os.path.join(c["repo"], SETTINGS)
    text = open(path, encoding="utf-8").read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(VERSION_LINE.sub(lambda m: m.group(1) + version, text, count=1))
    git(repo, "add", SETTINGS)
    git(repo, "commit", "-q", "-m", f"chore: 버전 {version} 갱신\n\n주디봇 배포(/deploy)가 Steam 업로드용으로 올림.")
    return git(repo, "rev-parse", "HEAD")


def free_gb(path: str) -> float:
    return shutil.disk_usage(path).free / 1024 ** 3


def make_room(c: dict, say) -> None:
    """여유가 모자라면 out_root 의 오래된 결과부터 지움(최근 keep 개 유지). 그래도 모자라면 실패"""
    root = c["out_root"]
    os.makedirs(root, exist_ok=True)
    olds = sorted((os.path.join(root, d) for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))), key=os.path.getmtime)
    removed = []
    while free_gb(root) < c["min_free_gb"] and len(olds) > c["keep"]:
        victim = olds.pop(0)
        shutil.rmtree(victim, ignore_errors=True)
        removed.append(os.path.basename(victim))
    if removed:
        say(f"디스크 정리: 이전 빌드 결과 {len(removed)}개 삭제({', '.join(removed)[:300]})")
    if free_gb(root) < c["min_free_gb"]:
        raise Fail(f"디스크 여유 {free_gb(root):.0f}GB < 필요 {c['min_free_gb']}GB — 이전 결과 {c['keep']}개만 남은 상태, 다른 공간 확보 필요")


def delivery(c: dict, *args, timeout: int) -> subprocess.CompletedProcess:
    env = dict(os.environ, **{k: str(v) for k, v in (c.get("remote_env") or {}).items()})
    return subprocess.run([sys.executable, "scripts/steam_delivery.py", *args], cwd=c["repo"], env=env,
                          capture_output=True, text=True, timeout=timeout)


def build_all(c: dict, out: str, say) -> dict:
    """Mac(로컬)·Windows(원격) 빌드를 함께 실행. 둘 다 성공해야 통과. {플랫폼: 빌드 폴더}(표준 출력 마지막 줄)"""
    jobs = {"windows": ["build", "windows", "--remote", c["remote"], "--out", os.path.join(out, "build", "windows")],
            "macos": ["build", "macos", "--out", os.path.join(out, "build", "macos")]}
    folders, bad = {}, []
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        futs = {name: ex.submit(delivery, c, *args, timeout=BUILD_TIMEOUT_S) for name, args in jobs.items()}
        for name, fut in futs.items():
            res = fut.result()
            lines = (res.stdout or "").strip().splitlines()
            if res.returncode == 0 and lines:
                folders[name] = lines[-1].strip()
                say(f"{name} 빌드 성공")
            else:
                bad.append(name)
                say(f"{name} 빌드 실패(종료 {res.returncode})\n" + "\n".join((res.stderr or res.stdout or "").strip().splitlines()[-3:]))
    if bad:
        raise Fail(f"빌드 실패: {', '.join(bad)}")
    return folders


def stage_upload(c: dict, out: str, folders: dict, commit: str, real: bool) -> dict:
    """스테이징 2개 → Steam Preview 또는 업로드. 성공 판정은 종료 0, 또는 업로드면 receipt exit_code 0·build_id 있음
    (steam_delivery 알려진 결함: 업로드 성공해도 depot manifest 를 못 읽어 status unknown·종료 3)"""
    short = commit[:12]
    for plat in ("windows", "macos"):
        res = delivery(c, "stage", "--commit", short, "--out", os.path.join(out, "staged"), plat, folders[plat], timeout=1800)
        if res.returncode != 0:
            raise Fail(f"{plat} 스테이징 실패(종료 {res.returncode})")
    res = delivery(c, "upload", "--commit", short, "--staged", os.path.join(out, "staged"), *(["--upload"] if real else []), timeout=UPLOAD_TIMEOUT_S)
    try:
        with open(os.path.join(out, "staged", short, "receipt.json"), encoding="utf-8") as f:
            receipt = json.load(f)
    except (OSError, ValueError):
        receipt = {}
    ok = res.returncode == 0 or (real and receipt.get("exit_code") == 0 and receipt.get("build_id"))
    if not ok:
        raise Fail(f"Steam {'업로드' if real else 'Preview'} 실패(종료 {res.returncode}, status {receipt.get('status', '?')})"
                   + (" — 업로드 여부 모름, Steamworks 빌드 목록 확인 전 재시도 금지" if res.returncode == 3 else ""))
    return receipt


def clean_repo(c: dict) -> None:
    """Mac batchmode 부산물(추적 파일 재저장·성능 테스트 임시 파일)을 배포 전용 사본에서 되돌림"""
    git(c["repo"], "checkout", "--", ".", check=False)
    git(c["repo"], "clean", "-fdq", "--", "Assets/Resources", "Assets/Resources.meta", check=False)


def merge_to_main(c: dict, temp: str, version: str, build_id) -> str:
    """임시 브랜치 → main PR 병합 후 main 병합 커밋 SHA 반환. main 이 움직였으면 실패"""
    repo, slug = c["repo"], c.get("github", "vittgenorg/alladrift")
    git(repo, "fetch", "-q", "origin", "main")
    if subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", "origin/main", "HEAD"]).returncode != 0:
        raise Fail("빌드하는 동안 main 이 앞으로 나감 — 이번 결과는 병합·태그하지 않음(Steam 업로드는 됨, BuildID 기록 참고)")
    body = (f"주디봇 /deploy 배포. dev 를 main 에 병합하고 bundleVersion 을 {version} 으로 올림.\n\n"
            f"- Steam BuildID: {build_id}\n- Mac·Windows IL2CPP 빌드·검사·업로드 통과\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)")
    url = subprocess.run(["gh", "pr", "create", "-R", slug, "--base", "main", "--head", temp, "--title", f"release: v{version} 배포",
                          "--body", body], capture_output=True, text=True)
    if url.returncode != 0:
        raise Fail(f"main PR 생성 실패: {(url.stderr or '').strip()[:200]}")
    pr = url.stdout.strip()
    res = subprocess.run(["gh", "pr", "merge", pr, "-R", slug, "--merge", "--subject", f"merge: v{version} 배포 main 병합"], capture_output=True, text=True)
    if res.returncode != 0:
        raise Fail(f"main PR 병합 실패({pr}): {(res.stderr or '').strip()[:200]}")
    git(repo, "fetch", "-q", "origin", "main")
    return git(repo, "rev-parse", "origin/main"), pr


def run(branch: str, thread: str, preview: bool) -> int:
    say = Reporter(thread).say
    try:
        c = load_conf()
    except (OSError, ValueError, KeyError) as err:
        say(f"배포 설정 읽기 실패 {type(err).__name__} — {CONF}")
        return EXIT_CONF
    lock = open(os.path.join(DIR, "deploy.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        say("다른 배포가 진행 중 — 끝난 뒤 다시")
        return EXIT_BUSY
    temp, mode = "", "미리보기(Steam 업로드·main 병합 없음)" if preview else "배포"
    try:
        plan = prepare(c, branch)
        version = plan["next"]
        say(f"{mode} 시작: {branch} → main, 버전 {plan['current']} → {version}, 병합할 커밋 {len(plan['commits'])}개")
        merge_source(c, branch)
        commit = bump(c, version)
        temp = f"deploy/v{version}"
        git(c["repo"], "push", "-q", "-f", "origin", f"HEAD:refs/heads/{temp}")
        say(f"main+{branch} 병합·버전 커밋 {commit[:9]} 을 임시 브랜치 {temp} 에 올림(Windows 원격 빌드용, main 은 아직 그대로)")
        make_room(c, say)
        out = os.path.join(c["out_root"], f"v{version}-{commit[:9]}-{time.strftime('%m%d%H%M')}")
        say(f"Windows 빌드 시작(원격 {c.get('remote', '?')}) · Mac 빌드 시작(로컬), 최대 {BUILD_TIMEOUT_S // 3600}시간")
        try:
            folders = build_all(c, out, say)
        finally:
            clean_repo(c)
        receipt = stage_upload(c, out, folders, commit, not preview)
        if preview:
            say(f"미리보기 끝: 병합·빌드·검사·스테이징·Steam Preview 통과(status {receipt.get('status', '?')}). main·버전·태그는 그대로")
            return 0
        build_id = receipt.get("build_id")
        say(f"Steam 업로드 완료: BuildID {build_id}")
        sha, pr = merge_to_main(c, temp, version, build_id)
        temp = ""  # 병합된 브랜치는 PR 병합 뒤 지워도 됨. 남겨도 무해해 그대로 둠
        git(c["repo"], "tag", "-a", f"v{version}", sha, "-m", f"v{version} Steam BuildID {build_id}")
        git(c["repo"], "push", "-q", "origin", f"v{version}")
        url = f"https://github.com/{c.get('github', 'vittgenorg/alladrift')}"
        say(f"배포 완료: main {sha[:9]} 버전 {version}\n- PR {pr}\n- 태그 {url}/releases/tag/v{version}\n- Steam BuildID {build_id}\n"
            "Steamworks 브랜치 반영(기본·베타)은 자동으로 하지 않음 — Steamworks App Admin 에서 이 BuildID 를 직접 반영")
        return 0
    except Fail as err:
        say(f"{mode} 실패: {err}\n되돌린 것: main 병합·버전 커밋은 push 하지 않음(임시 브랜치 {temp or '없음'} 삭제), 태그 없음")
        return EXIT_FAIL
    except subprocess.TimeoutExpired:
        say(f"{mode} 실패: 제한 시간 초과\n되돌린 것: main 병합·버전 커밋은 push 하지 않음(임시 브랜치 {temp or '없음'} 삭제), 태그 없음")
        return EXIT_FAIL
    finally:
        if temp:
            git(c["repo"], "push", "-q", "origin", f":refs/heads/{temp}", check=False)
        if "c" in locals():
            git(c["repo"], "checkout", "-q", "--detach", "origin/main", check=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="주디봇 배포 실행기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--branch", required=True)
    r.add_argument("--thread", default="")
    r.add_argument("--preview", action="store_true", help="업로드·버전·태그 없이 빌드·Steam Preview 까지")
    p = sub.add_parser("plan")
    p.add_argument("--branch", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        try:
            print(json.dumps(prepare(load_conf(), a.branch), ensure_ascii=False))
        except (Fail, OSError, ValueError, KeyError) as err:
            print(f"계획 실패: {err}", file=sys.stderr)
            return EXIT_CONF
        return 0
    return run(a.branch, a.thread, a.preview)


if __name__ == "__main__":
    sys.exit(main())
