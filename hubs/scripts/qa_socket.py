#!/usr/bin/env python3
"""강QA 수신기: Slack Socket Mode 로 /qa 슬래시·버튼·창 제출을 받아 qa_bot 에 위임.

강비서 수신기(slack_socket.py)와 앱·토큰·프로세스를 분리함. QA 앱 장애·재설치가 강비서 결정 카드에 번지지 않게 하려는 분리.
토큰(QA_BOT_TOKEN·QA_APP_TOKEN)과 검수자(SLACK_USER_ID)는 slack-bot.env 에서 읽고 출력하지 않음.
수신 본문은 데이터로만 다룸(실행·eval 없음).

연결 감시: SDK 가 자동 재연결하고, 끊김이 DOWN 임계 이상 이어지면 종료 코드 3 으로 끝내 launchd KeepAlive 가 새로 띄움.

사용: qa_socket.py            (launchd ai.lrm.qasocket 가 상주 실행)
환경: LRM_HUB_DIR 작업 폴더(기본 ~/.config/lrm-hubs) · LRM_QA_CHECK_S 감시 간격(30) · LRM_QA_DOWN_S 끊김 판정(300)
종료 코드: 2 설정 오류(토큰 없음)·첫 연결 실패, 3 장시간 끊김(launchd 가 재시작)
"""
import os
import sys
import threading
import time

os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")

from slack_sdk import WebClient
from slack_sdk.socket_mode import SocketModeClient
from slack_sdk.socket_mode.response import SocketModeResponse

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크·-I 실행에서도 같은 폴더의 qa_* 모듈을 찾음
import qa_bot  # noqa: E402

DIR = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
EXIT_CONFIG, EXIT_RESTART = 2, 3
CHECK_S = float(os.environ.get("LRM_QA_CHECK_S", "30"))
DOWN_S = float(os.environ.get("LRM_QA_DOWN_S", "300"))


def log(msg: str) -> None:
    print(f"{time.strftime('%m-%d %H:%M:%S')} [qa-socket] {msg}", flush=True)


def load_env(path: str) -> dict:
    """slack_socket.load_env 와 같은 파싱. 그쪽은 강비서 전용 모듈이라 import 하지 않고 복제함"""
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.removeprefix("export ").strip()
            values[key] = value.strip().strip('"').strip("'")
    return values


def start_after(fn) -> None:
    """ack 뒤 후속 작업(Slack·Jira 호출)을 별도 스레드로. 콜백이 막히면 뒤 요청 ack 가 밀림"""
    def run() -> None:
        try:
            fn()
        except Exception as err:  # 후속 실패로 수신기가 죽지 않게 종류만 남김
            log(f"QA 후속 실패 {type(err).__name__}")
    threading.Thread(target=run, daemon=True).start()


class Receiver:
    def __init__(self, qa, log_fn=log, spawn=start_after) -> None:
        self.qa, self.log, self.spawn = qa, log_fn, spawn

    def on_request(self, client, req) -> None:
        payload = req.payload or {}
        body, after = None, None
        if self.qa.claims(req.type, payload):
            try:
                # handle 은 입력 검사만 하고 Slack 호출은 after 로 미룸. 검사 오류는 ack 본문이어야 창 칸 밑에 표시됨
                body, after = self.qa.handle(req.type, payload)
            except Exception as err:
                self.log(f"QA 처리 실패 {type(err).__name__}")
                body, after = None, None
        client.send_socket_mode_response(SocketModeResponse(envelope_id=req.envelope_id, payload=body))
        if after:
            self.spawn(after)


def watch(client) -> int:
    down_since = None
    while True:
        time.sleep(CHECK_S)
        if client.is_connected():
            down_since = None
            continue
        now = time.monotonic()
        down_since = down_since or now
        if now - down_since >= DOWN_S:
            log("연결 끊김 지속 — 종료 후 launchd 재시작")
            return EXIT_RESTART


def main() -> int:
    try:
        env = load_env(os.path.join(DIR, "slack-bot.env"))
    except OSError:
        env = {}
    app_token, bot_token = env.get("QA_APP_TOKEN", ""), env.get("QA_BOT_TOKEN", "")
    if not app_token.startswith("xapp-") or not bot_token:
        log("QA_APP_TOKEN(xapp-) 또는 QA_BOT_TOKEN 없음 — slack-bot.env 확인")
        return EXIT_CONFIG
    web = WebClient(token=bot_token)
    qa = qa_bot.load(DIR, env, web, log)
    if qa is None:
        return EXIT_CONFIG  # 사유는 load 가 로그에 남김

    client = SocketModeClient(app_token=app_token, web_client=web)
    client.socket_mode_request_listeners.append(Receiver(qa).on_request)
    try:
        client.connect()
    except Exception as err:  # 토큰 오류·네트워크. 전체 예외 문자열은 토큰이 섞일 수 있어 남기지 않음
        log(f"연결 실패 {type(err).__name__} — QA_APP_TOKEN·네트워크 확인")
        return EXIT_CONFIG
    log("연결됨")
    return watch(client)


if __name__ == "__main__":
    sys.exit(main())
