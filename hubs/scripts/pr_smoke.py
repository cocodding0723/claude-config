#!/usr/bin/env python3
"""야간 실기기 PR 스모크 진입점: precheck · night(23:00, 수집→실행→판정→실패 처리) · morning(07:00, 보고 페이지).

단계 스크립트(pr_smoke_collect·run·judge·file·report)를 차례로 부름. 각 단계는 따로 다시 돌릴 수 있음(--day 같은 값).
night: 수집이 실패하면 멈춤. 실행이 실패해도(도구·기기 없음) 판정·실패 처리는 돌아 확인 불가로 남김.
모드(qa-pr-smoke.mode): off 면 night 은 아무것도 안 함. dry 는 기기 실행·판정까지 하고 발급·큐·보고 전송은 안 함. on 은 전부.
precheck: 실행 전 확인(gh 인증·기기 도구·등록 기기 1대 이상 연결(끊긴 기기는 참고)·CI 개발 APK·ffmpeg·Pillow·Jira 설정·qa-fix.mode). 하나라도 빠지면 종료 1.
  자동화 precheck 제한(120초) 안에 끝나야 해 APK 는 받지 않고 산출물만 확인하고(받기는 night), 바깥 호출마다 정책 표의 precheck_*_timeout 을 씀.
기록: 회차 폴더 night.json(단계별 결과·종료 코드).

사용: pr_smoke.py precheck | night [--day D] | morning [--day D]
종료: 0 성공 · 1 단계 실패(night.json 에 남김)·precheck 미통과 · 2 인자 오류 · 143 SIGTERM
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import pr_smoke_collect  # noqa: E402
import pr_smoke_core as core  # noqa: E402
import pr_smoke_file  # noqa: E402
import pr_smoke_judge  # noqa: E402
import pr_smoke_report  # noqa: E402
import pr_smoke_run  # noqa: E402
import qa_fix  # noqa: E402
import qa_policy  # noqa: E402

STAGE_ERRORS = (qa_policy.PolicyError, OSError, subprocess.SubprocessError, ValueError)


def night(root: str, day: str, mode: str, tool=None, gh=None, tracker=None, sleep=None) -> dict:
    out = {"day": day, "mode": mode, "stages": {}}
    if mode == core.OFF:
        return out

    def stage(name, fn):
        try:
            out["stages"][name] = {"ok": True, "result": fn()}
            return True
        except STAGE_ERRORS as err:
            out["stages"][name] = {"ok": False, "error": str(err)[:300] if isinstance(err, qa_policy.PolicyError) else type(err).__name__}
            return False

    if stage("collect", lambda: pr_smoke_collect.run(root, day, gh)):
        kw = {"sleep": sleep} if sleep else {}
        stage("run", lambda: pr_smoke_run.run(root, day, tool, **kw))
        if stage("judge", lambda: pr_smoke_judge.run(root, day)):
            stage("file", lambda: pr_smoke_file.run(root, day, mode, tracker))
    core.write_json(os.path.join(core.day_dir(root, day), "night.json"), out)
    return out


def precheck(root: str, run=subprocess.run, tool=None) -> dict:
    checks = []

    def add(name, ok, fix="", optional=False):
        """optional: 실패해도 참고로만 남기고 precheck 은 막지 않음"""
        checks.append({"name": name, "ok": bool(ok), **({"fix": fix} if not ok else {}), **({"optional": True} if optional else {})})

    try:
        pol = core.Policy(core.policy_path(root))
    except qa_policy.PolicyError as err:
        add("정책 표", False, str(err))
        return {"ok": False, "checks": checks}
    add("정책 표", True)
    mode = core.mode(root)
    add(f"모드 {mode}", mode != core.OFF, f"echo dry > {os.path.join(root, core.MODE_FILE)} (또는 on)")
    try:
        gh = run(["gh", "auth", "status"], capture_output=True, text=True, timeout=pol.num("precheck_gh_timeout")).returncode == 0
    except (OSError, subprocess.SubprocessError):
        gh = False
    add("gh 인증", gh, "gh auth login")
    tool = tool or pr_smoke_run.Tool(pol)
    missing = tool.ready()
    add("기기 도구", not missing, missing)
    online, why = set(), "기기 도구 설치 뒤 다시"
    if not missing:
        try:
            online, why = tool.online(pol.num("precheck_device_timeout")), ""
        except pr_smoke_run.StepError as err:
            why = str(err)
    for d in pol.devices:
        add(f"기기 {d.name}", d.serial in online,
            f"{why or f'기기 {d.serial} 연결 안 됨'} — 무선 디버깅 켜기·adb -P {pol.text('adb_port')} connect", optional=True)
    linked = sum(d.serial in online for d in pol.devices)
    add(f"연결 기기 {linked}/{len(pol.devices)}", linked, f"{why or '등록 기기가 모두 끊김'} — 한 대 이상 연결해야 함")
    branch = pol.text("apk_branch")
    name = f"CI 개발 APK({branch or '최신'})"
    if missing:
        add(name, False, "기기 도구 설치 뒤 다시")
    else:
        try:
            tool.apk_ready(branch, pol.text("repo"), pol.num("precheck_apk_timeout"))
            add(name, True)
        except pr_smoke_run.StepError as err:
            add(name, False, f"{err} — release-build 개발 빌드 산출물 확인")
    add("ffmpeg", shutil.which("ffmpeg"), "brew install ffmpeg")
    add("Pillow python", os.path.isfile(pol.path("image_python")), "기준 화면 비교만 빠짐(입구 없을 땐 영향 없음)", optional=True)
    jira_env = os.path.isfile(os.path.join(root, "slack-bot.env")) and os.path.isfile(os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json")))
    add("Jira 설정", jira_env or mode != core.ON, "slack-bot.env·qa-bot.json 확인(on 모드 발급에 필요)")
    fix_mode = qa_fix.read_mode(os.path.join(root, "qa-fix.mode"))
    checks.append({"name": f"qa-fix.mode {fix_mode}", "ok": True, "note": "on 이 아니면 큐에 넣기만 하고 수정 착수 안 함"})
    hard = [c for c in checks if not c["ok"] and not c.get("optional")]
    return {"ok": not hard, "checks": checks}


class Terminated(BaseException):
    pass


def _on_term(signum, frame):
    import signal
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise Terminated()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="야간 실기기 PR 스모크: precheck | night | morning (파일 머리말 참고)")
    ap.add_argument("op", choices=["precheck", "night", "morning"])
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘. 07:00 morning 은 전날 회차라 --day 필요)")
    a = ap.parse_args(argv)
    root = core.hub_dir()
    if a.op == "precheck":
        res = precheck(root)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res["ok"] else 1
    import signal
    signal.signal(signal.SIGTERM, _on_term)
    day = a.day or core.today()
    try:
        if a.op == "morning":
            res = pr_smoke_report.build(root, day)
        else:
            res = night(root, day, core.mode(root))
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except STAGE_ERRORS as err:
        print(f"{a.op} 실패: {err}", file=sys.stderr)
        return 1
    except (Terminated, pr_smoke_run.Terminated):
        print(f"{a.op} 중단(SIGTERM)", file=sys.stderr)
        return 143
    print(json.dumps(res, ensure_ascii=False))
    return 0 if all(s["ok"] for s in res.get("stages", {}).values()) else 1


if __name__ == "__main__":
    sys.exit(main())
