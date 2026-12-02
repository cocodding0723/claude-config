#!/usr/bin/env python3
"""/deploy·/배포 Discord 흐름: 허용 사용자 확인 → 계획 카드(병합할 커밋·버전 현재→다음) → 확인 버튼 → 스레드 만들고 qa_deploy 실행기 시작.

허용 사용자는 배포 설정(deploy.alladrift.json)의 allow, 없으면 discord-bot.env 의 DISCORD_USER_ID·DIRECTOR_ID. 그 밖의 사람은 본인에게만 거절 안내.
custom_id 'deploy:<go|preview|cancel>:<원천>' 에 상태를 담아 봇 재시작 뒤에도 카드 버튼이 동작함.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_deploy  # noqa: E402

NAMES = ("deploy", "배포")
PREFIX = "deploy:"
REPLY, DEFER, UPDATE, EPHEMERAL = 4, 5, 7, 64
COMMITS_MAX = 15
COMMAND_DEFS = [{"name": n, "type": 1, "description": "dev 를 main 에 병합해 Steam 배포(사용자·감독님만)",
                 "options": [{"type": 3, "name": "원천", "description": "main 에 병합할 브랜치(기본 dev)", "required": False}]}
                for n in NAMES]


def allowed(env: dict) -> set:
    try:
        ids = qa_deploy.load_conf().get("allow") or []
    except (OSError, ValueError, KeyError):
        ids = []
    return {str(i) for i in ids} or {env.get("DISCORD_USER_ID", ""), env.get("DIRECTOR_ID", "")} - {""}


def user_of(it: dict) -> dict:
    return (it.get("member") or {}).get("user") or it.get("user") or {}


def is_deploy(it: dict) -> bool:
    data = it.get("data") or {}
    return (it.get("type") == 2 and data.get("name") in NAMES) or (it.get("type") == 3 and str(data.get("custom_id", "")).startswith(PREFIX))


def channel() -> str:
    """배포를 받는 채널(설정 channel). 비면 제한 없음"""
    try:
        return str(qa_deploy.load_conf().get("channel") or "")
    except (OSError, ValueError, KeyError):
        return ""


def deny() -> dict:
    return {"type": REPLY, "data": {"content": "배포는 사용자·감독님만 할 수 있습니다.", "flags": EPHEMERAL}}


def card(branch: str, plan: dict) -> dict:
    commits = plan["commits"]
    shown = "\n".join(f"`{ln[:9]}` {ln[10:90]}" for ln in commits[:COMMITS_MAX]) or "(병합할 새 커밋 없음)"
    more = f"\n… 외 {len(commits) - COMMITS_MAX}개" if len(commits) > COMMITS_MAX else ""
    embed = {"title": f"배포 확인: {branch} → main", "color": 0xED4245,
             "description": f"버전 **{plan['current']} → {plan['next']}** · 병합할 커밋 {len(commits)}개\n{shown}{more}",
             "footer": {"text": "Mac·Windows IL2CPP 빌드 → Steam 업로드 → 성공 시 main PR 병합·태그. 실패하면 main·버전·태그 그대로. 수 시간 걸림"}}
    row = [{"type": 2, "style": 4, "label": "배포 시작", "custom_id": f"{PREFIX}go:{branch}"},
           {"type": 2, "style": 2, "label": "미리보기(업로드 없음)", "custom_id": f"{PREFIX}preview:{branch}"},
           {"type": 2, "style": 2, "label": "취소", "custom_id": f"{PREFIX}cancel:{branch}"}]
    return {"embeds": [embed], "components": [{"type": 1, "components": row}]}


def handle(it: dict, env: dict, api, log):
    """(응답, 후속 작업). 명령은 계획 계산이 3초를 넘을 수 있어 먼저 DEFER 하고 후속 작업에서 카드를 채움"""
    who = user_of(it)
    if str(who.get("id", "")) not in allowed(env):
        return deny(), None
    data = it.get("data") or {}
    only = channel()
    if only and str(it.get("channel_id", "")) != only:
        return {"type": REPLY, "data": {"content": f"배포는 <#{only}> 에서", "flags": EPHEMERAL}}, None
    if it.get("type") == 2:
        branch = next((o.get("value") for o in data.get("options") or [] if o.get("name") == "원천"), None) or "dev"

        def fill():
            path = f"/webhooks/{it['application_id']}/{it['token']}/messages/@original"
            try:
                body = card(branch, qa_deploy.prepare(qa_deploy.load_conf(), branch))
            except Exception as err:
                body = {"content": f"배포 계획 실패: {err}"[:1900]}
            api.call("PATCH", path, body)
        return {"type": DEFER}, fill
    action, _, branch = data["custom_id"][len(PREFIX):].partition(":")
    msg = it.get("message") or {}
    done = [{"type": 1, "components": [dict(c, disabled=True) for c in row.get("components") or []]} for row in msg.get("components") or []]
    name = who.get("global_name") or who.get("username", "?")
    embed = dict((msg.get("embeds") or [{}])[0])
    if action == "cancel":
        embed["footer"] = {"text": f"취소됨 — {name}"}
        return {"type": UPDATE, "data": {"embeds": [embed], "components": done}}, None
    preview = action == "preview"
    embed["footer"] = {"text": f"{'미리보기' if preview else '배포'} 시작 — {name}. 진행은 스레드에"}

    def start():
        th = api.call("POST", f"/channels/{it['channel_id']}/messages/{msg['id']}/threads",
                      {"name": f"{'미리보기' if preview else '배포'} {branch}→main", "auto_archive_duration": 1440})["id"]
        args = [sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)), "qa_deploy.py"), "run", "--branch", branch, "--thread", th]
        logf = open(os.path.join(qa_deploy.DIR, "deploy.log"), "a")
        subprocess.Popen(args + (["--preview"] if preview else []), stdout=logf, stderr=logf, start_new_session=True)
        log(f"배포 시작 {branch} preview={preview} by {who.get('id')}")
    return {"type": UPDATE, "data": {"embeds": [embed], "components": done}}, start
