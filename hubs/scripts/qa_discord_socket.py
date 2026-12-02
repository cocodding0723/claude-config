#!/usr/bin/env python3
"""QA 봇 Discord 수신기: 게이트웨이로 상호작용을 받아 qa_discord 로 넘기고 응답·후속 작업을 실행. launchd 상주.

discord.py 는 연결·심박·재연결만 맡김. 상호작용은 원본 JSON 그대로 받아(enable_debug_events) 흐름 코드가 discord.py 에 묶이지 않게 함.
환경 파일: ~/.config/lrm-hubs/discord-bot.env (DISCORD_BOT_TOKEN·DISCORD_USER_ID·QA_CHANNEL·DISCORD_GUILD_ID·QA_ROLE_ID).
python: ~/.config/lrm-hubs/venv (discord.py 설치). 값은 로그에 남기지 않음.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import qa_discord  # noqa: E402
import qa_choice  # noqa: E402
import qa_deploy_bot  # noqa: E402
import qa_media  # noqa: E402
import qa_relay  # noqa: E402

DIR = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
COMMANDS = [{"name": "qa", "type": 1, "description": "QA 버그 제보 양식 열기(이미지·영상 첨부 가능)", "options": [
    {"type": 3, "name": "심각도", "description": "기본 보통", "required": False,
     "choices": [{"name": s, "value": s} for s in qa_discord.SEVERITIES]}]}] + qa_deploy_bot.COMMAND_DEFS


def log(msg: str) -> None:
    print(f"{time.strftime('%m-%d %H:%M:%S')} {msg}", flush=True)


def load_env(path: str) -> dict:
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.removeprefix("export ").strip()] = value.strip().strip('"').strip("'")
    return values


def dispatch(bot, api, it: dict) -> None:
    """응답을 먼저 보내고 후속 작업 실행. 응답이 3초를 넘기면 Discord 가 '상호작용 실패'를 띄움"""
    if qa_choice.is_choice(it):
        choose(api, it)
        return
    try:
        if qa_deploy_bot.is_deploy(it):
            reply, after = qa_deploy_bot.handle(it, load_env(os.path.join(DIR, "discord-bot.env")), api, log)
        else:
            reply, after = bot.handle(it)
    except Exception as err:  # 수신기는 어떤 입력에도 죽지 않음
        log(f"QA 처리 예외 {type(err).__name__}")
        return
    if reply:
        try:
            api.call("POST", f"/interactions/{it['id']}/{it['token']}/callback", reply)
        except qa_discord.ApiError as err:
            log(f"QA 응답 실패 {err}")
    if after:
        try:
            after()
        except Exception as err:
            log(f"QA 후속 작업 예외 {type(err).__name__}")
        kick_fix()


def choose(api, it: dict) -> None:
    """감독님 선택 카드 클릭: 카드 갱신 응답 후 맡은 코디네이터로 선택 전달"""
    env = load_env(os.path.join(DIR, "discord-bot.env"))
    th = str(it.get("channel_id", ""))

    def relay(question, label, who, link):
        text = f"[선택 카드 응답]\n질문: {question}\n선택: {label}"
        if not qa_relay.relay(DIR, th, who, text, link, [], log):
            log(f"선택 전달 실패 — 스레드 {th} 경로 없음")
    try:
        reply = qa_choice.handle(it, env.get("DIRECTOR_ID", ""), relay)
        api.call("POST", f"/interactions/{it['id']}/{it['token']}/callback", reply)
    except Exception as err:
        log(f"선택 처리 예외 {type(err).__name__}")


def kick_fix() -> None:
    """발급으로 큐에 줄이 생겼을 수 있으니 수정 실행기 1회차. 실행기가 잠금·상한·모드를 스스로 판정"""
    import subprocess
    script = os.path.join(os.path.dirname(os.path.realpath(__file__)), "qa_fix.py")
    try:
        res = subprocess.run([sys.executable, "-I", script], capture_output=True, text=True, timeout=15 * 60)
        log(f"수정 실행기 {res.stdout.strip()[-300:] or f'종료 {res.returncode}'}")
    except (OSError, subprocess.TimeoutExpired) as err:
        log(f"수정 실행기 실패 {type(err).__name__}")


def media_notes(api, atts: list, out: str) -> str:
    """영상·음성 첨부를 읽어 시각별 화면 프레임·받아쓰기 줄을 덧붙임. 실패는 종류만"""
    notes = []
    for i, a in enumerate(atts):
        what = qa_media.kind(a.get("filename", ""), a.get("content_type", ""))
        if not what:
            continue
        try:
            body = qa_media.from_bytes(api.fetch(a["url"]), a.get("filename", ""), os.path.join(out, str(i)), what)
        except Exception as err:
            body = f"(분석 실패 {type(err).__name__})"
        notes.append(f"\n\n[첨부 분석: {a.get('filename', '')} — 화면 프레임은 그림 파일로 열어 볼 것]\n{body}")
        log(f"첨부 분석 {what} {a.get('filename', '')[:40]}")
    return "".join(notes)


def forward(d: dict, api=None) -> None:
    """QA 스레드에 사람이 쓴 글을 맡은 코디네이터로 전달. 봇 글은 무시"""
    author = d.get("author") or {}
    if author.get("bot") or not d.get("channel_id"):
        return
    link = f"https://discord.com/channels/{d.get('guild_id', '@me')}/{d['channel_id']}/{d.get('id', '')}"
    atts = [a for a in d.get("attachments") or [] if a.get("url")]
    files = [a["url"] for a in atts]
    text = d.get("content") or ""
    if api is not None and qa_relay.Routes(DIR).get(str(d["channel_id"])):
        text += media_notes(api, atts, os.path.join(DIR, "qa", "media", str(d["channel_id"]), str(d.get("id", ""))))
    try:
        qa_relay.relay(DIR, str(d["channel_id"]), f"{author.get('global_name') or author.get('username', '?')}({author.get('id', '')})",
                       text, link, files, log, str(d.get("id", "")), api)
    except Exception as err:  # 전달 실패가 수신기를 멈추지 않음
        log(f"답글 전달 예외 {type(err).__name__}")


def main() -> int:
    try:
        env = load_env(os.path.join(DIR, "discord-bot.env"))
    except OSError:
        log("discord-bot.env 없음 — DISCORD_BOT_TOKEN·QA_CHANNEL 을 넣고 권한 600")
        return 2
    if not env.get("DISCORD_BOT_TOKEN"):
        log("DISCORD_BOT_TOKEN 없음")
        return 2
    try:
        import discord
    except ImportError:
        log("discord.py 없음 — ~/.config/lrm-hubs/venv 에 pip install discord.py")
        return 2
    api = qa_discord.Rest(env["DISCORD_BOT_TOKEN"])
    bot = qa_discord.load(DIR, env, api, log)
    if not bot:
        return 2
    intents = discord.Intents.default()
    intents.message_content = True  # 스레드 답글 본문 전달용(개발자 포털에서 켜 둠)
    client = discord.Client(intents=intents, enable_debug_events=True)

    @client.event
    async def on_ready():
        guild = env.get("DISCORD_GUILD_ID", "")
        if guild:  # 서버 단위 등록은 즉시 반영됨(전역 등록은 최대 1시간)
            try:
                await asyncio.to_thread(api.call, "PUT", f"/applications/{client.application_id}/guilds/{guild}/commands", COMMANDS)
            except qa_discord.ApiError as err:
                log(f"/qa 등록 실패 {err}")
        log("연결됨")

    @client.event
    async def on_disconnect():
        log("연결 끊김 — 자동 재연결 대기")

    @client.event
    async def on_resumed():
        log("연결 재개")

    @client.event
    async def on_socket_raw_receive(raw):
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):
            return
        if msg.get("t") == "INTERACTION_CREATE":
            await asyncio.to_thread(dispatch, bot, api, msg.get("d") or {})
        elif msg.get("t") == "MESSAGE_CREATE":
            await asyncio.to_thread(forward, msg.get("d") or {}, api)

    client.run(env["DISCORD_BOT_TOKEN"], log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
