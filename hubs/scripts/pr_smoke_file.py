#!/usr/bin/env python3
"""PR 스모크 4단계(실패 처리): 실패 PR마다 재현 영상을 붙인 Jira 버그를 LRM-1133(jira_parent) 하위로 발급하고 qa/fix-queue.jsonl 에 넣음.

티켓: 라벨 pr-smoke·no-auto. no-auto 는 ~/.orca-triage 의 jira-fix-prompt(매시 담당 티켓 수정)가 같은 티켓을 집지 않게 하는 기존 제외 규칙.
  수정 착수는 큐 → qa_fix.py(qa-fix.mode) 한 경로. 이 단계는 qa-fix.mode 를 바꾸지 않음(켜기는 오너 결정).
큐 줄: qa_core.Store.enqueue 와 같은 형식(key·symptoms·area + pr·day·reporter). 증상은 판정 종류를 symptom_<종류> 로 바꾼 qa-bot 증상 id.
  qa_fix 는 qa-fix-policy.tsv 의 allow_area·allow_symptom 안인 것만 착수, 나머지는 사람 확인 댓글.
같은 회차·PR 은 filed.json 으로 한 번만 발급(다시 돌려도 중복 없음). 영상은 압축본이 attach_max_mb 이하일 때만 첨부.
모드(qa-pr-smoke.mode): off 아무것도 안 함 · dry 발급·큐 없이 filed.json 에 would_file 만 · on 실제 발급·큐.
Jira 는 Tracker 주입점(시험은 가짜). 실패는 종류만 기록(응답 본문에 비밀 값이 섞일 수 있음).

사용: pr_smoke_file.py [--day D]
종료: 0 기록(발급 실패 포함, filed.json 에 남김) · 1 정책 표·판정 없음 · 2 인자 오류
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import pr_smoke_core as core  # noqa: E402
import qa_core  # noqa: E402
import qa_policy  # noqa: E402

KIND_NAMES = {"crash": "튕김", "anr": "멈춤(ANR)", "log": "오류 로그", "screen": "화면 다름", "item": "점검 항목"}


def symptoms(pol: core.Policy, v: dict) -> list:
    kinds = []
    for d in v["devices"]:
        for k in d.get("kinds", []):
            if k not in kinds:
                kinds.append(k)
    return [pol.text(f"symptom_{k}") for k in kinds], kinds


def description(pol: core.Policy, v: dict, day: str) -> str:
    lines = [f"야간 실기기 PR 스모크({day})가 PR #{v['pr']} 병합 뒤 개발 빌드에서 찾은 문제다.", "",
             f"*PR*: {v['url']} — {v['title']}", f"*영역*: {v['area']}", "", "*재현*"]
    for d in v["devices"]:
        if d["verdict"] != "fail":
            continue
        how = (f"입구 {v['entry']} 로 진입" if d.get("route") == "entry"
               else f"adb shell monkey -p {pol.text('app')} -s {d.get('seed')} --throttle {pol.text('monkey_throttle')} "
                    f"--pct-syskeys 0 --pct-appswitch 0 {pol.text('monkey_events')}")
        lines += [f"# 기기 {d['device']}: 개발 빌드 설치 → 앱 실행({d.get('started')}) → {how}",
                  f"   결과: {', '.join(d['why'])}"]
    lines += ["", "*기대 결과*: 튕김·ANR·오류 로그 없이 화면이 유지된다", "", "*로그 발췌*", "{noformat}"]
    for d in v["devices"]:
        lines += [f"[{d['device']}] {ln}" for ln in d.get("excerpt", [])]
    lines += ["{noformat}", "", "*영상*: 첨부(기기별). 전체 기록은 아침 보고 페이지"]
    return "\n".join(lines)


def attachments(pol: core.Policy, v: dict, day_path: str) -> list:
    out, cap = [], pol.num("attach_max_mb") * 1024 * 1024
    for d in v["devices"]:
        if d["verdict"] != "fail" or not d.get("files", {}).get("video"):
            continue
        src = os.path.join(core.run_dir(day_path, v["pr"], d["device"]), d["files"]["video"])
        clip = core.compress(pol, src, os.path.join(day_path, "report", "videos", core.clip_name(v["pr"], d["device"])))
        if clip and os.path.getsize(clip) <= cap:
            out.append(clip)
    return out


def file_one(pol: core.Policy, tracker, store, v: dict, day: str, day_path: str, mode: str) -> dict:
    syms, kinds = symptoms(pol, v)
    reason = "·".join(KIND_NAMES.get(k, k) for k in kinds)
    title = pol.text("jira_title").format(pr=v["pr"], title=v["title"], reason=reason)
    row = {"pr": v["pr"], "title": title, "symptoms": syms, "area": v["area"]}
    if mode == core.DRY:
        return dict(row, state="would_file")
    try:
        key = tracker.create(title, description(pol, v, day), pol.text("jira_priority"), labels=pol.lists["jira_labels"])
    except Exception as err:
        return dict(row, state="issue_failed", reason=type(err).__name__)
    row.update(key=key, state="filed", attached=[])
    for clip in attachments(pol, v, day_path):
        try:
            with open(clip, "rb") as f:
                tracker.attach(key, os.path.basename(clip), f.read())
            row["attached"].append(os.path.basename(clip))
        except Exception as err:
            row.setdefault("attach_failed", []).append(type(err).__name__)
    try:
        store.enqueue({"key": key, "symptoms": syms, "area": v["area"], "reporter": "pr-smoke", "pr": v["pr"], "day": day,
                       "chat": "", "channel": "", "qid": 0, "ts": "", "at": int(time.time())})
        row["queued"] = True
    except OSError as err:
        row.update(queued=False, queue_error=type(err).__name__)
    return row


def run(root: str, day: str, mode: str, tracker=None) -> dict:
    if mode == core.OFF:
        return {"day": day, "mode": mode, "filed": []}
    pol = core.Policy(core.policy_path(root))
    path = core.day_dir(root, day)
    data = core.read_json(os.path.join(path, "verdicts.json"))
    if not data:
        raise qa_policy.PolicyError(f"verdicts.json 없음 — pr_smoke_judge.py --day {day} 먼저")
    filed_path = os.path.join(path, "filed.json")
    filed = core.read_json(filed_path, {}) or {}
    store = qa_core.Store(root)
    if mode == core.ON and tracker is None:
        tracker = real_tracker(root, pol)
    for v in data["verdicts"]:
        prev = filed.get(str(v["pr"]))
        if v["verdict"] != "fail" or (prev and prev.get("state") == "filed" and prev.get("mode") == mode):
            continue
        filed[str(v["pr"])] = dict(file_one(pol, tracker, store, v, day, path, mode), mode=mode)
        core.write_json(filed_path, filed)  # 건마다 저장: 중간에 끊겨도 발급한 티켓을 다시 발급하지 않음
    core.write_json(filed_path, filed)
    return {"day": day, "mode": mode, "filed": [{k: r.get(k) for k in ("pr", "key", "state", "queued")} for r in filed.values()]}


def real_tracker(root: str, pol: core.Policy):
    import qa_jira
    import qa_notify
    env = qa_notify.load_env(os.path.join(root, "slack-bot.env"))
    with open(os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json")), encoding="utf-8") as f:
        conf = json.load(f).get("jira") or {}
    conf = dict(conf, parent=pol.text("jira_parent"), assignee=env.get("JIRA_ASSIGNEE") or conf.get("assignee", ""))
    os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")
    jira = qa_jira.Jira(conf, env.get("JIRA_EMAIL", ""), env.get("JIRA_TOKEN", ""))
    if not jira.ready:
        raise qa_policy.PolicyError("Jira 설정 없음 — slack-bot.env 의 JIRA_EMAIL·JIRA_TOKEN, qa-bot.json jira.base 확인")
    return jira


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 스모크 실패 처리: Jira 발급(영상 첨부) → 수정 큐(파일 머리말 참고)")
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘)")
    a = ap.parse_args(argv)
    root = core.hub_dir()
    try:
        res = run(root, a.day or core.today(), core.mode(root))
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except (qa_policy.PolicyError, OSError) as err:
        print(f"실패 처리 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
