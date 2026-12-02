#!/usr/bin/env python3
"""QA 스레드에 글·파일 올리기. 코디네이터가 감독님께 질문·진행 보고·캡처 검수 요청을 남길 때 씀.

사용: qa_thread_post.py <스레드ID> "<본문>" [--ask] [--file 경로 ...]
  --ask   감독님(discord-bot.env 의 DIRECTOR_ID) 태그. 본문에 직접 멘션을 넣지 않음(중복 태그 방지)
  --file  파일 첨부(여러 번). 본문 글을 먼저 올리고 파일을 하나씩 올림
토큰은 discord-bot.env 에서 읽고 출력하지 않음. 종료 코드: 0 성공, 1 Discord 호출 실패, 2 인자·환경 오류
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_discord  # noqa: E402
import qa_discord_socket  # noqa: E402

DIR = os.environ.get("LRM_HUB_DIR", os.path.expanduser("~/.config/lrm-hubs"))
TEXT_MAX = 1990


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QA 스레드에 글·파일 올리기")
    ap.add_argument("thread")
    ap.add_argument("text")
    ap.add_argument("--ask", action="store_true", help="감독님 태그")
    ap.add_argument("--file", action="append", default=[], help="첨부 파일 경로(여러 번)")
    a = ap.parse_args(argv)
    if not a.thread.isdigit():
        print("스레드 ID 는 숫자", file=sys.stderr)
        return 2
    missing = [f for f in a.file if not os.path.isfile(f)]
    if missing:
        print(f"파일 없음: {', '.join(missing)}", file=sys.stderr)
        return 2
    env = qa_discord_socket.load_env(os.path.join(DIR, "discord-bot.env"))
    director = env.get("DIRECTOR_ID", "")
    if a.ask and not director:
        print("discord-bot.env 에 DIRECTOR_ID 없음", file=sys.stderr)
        return 2
    api = qa_discord.Rest(env.get("DISCORD_BOT_TOKEN", ""))
    text = f"<@{director}> {a.text}" if a.ask else a.text
    try:
        m = api.call("POST", f"/channels/{a.thread}/messages",
                     {"content": text[:TEXT_MAX], "allowed_mentions": {"users": [director] if a.ask else []}})
        for f in a.file:
            api.upload(a.thread, f, os.path.basename(f))
    except (qa_discord.ApiError, OSError) as err:
        print(f"올리기 실패 {err}", file=sys.stderr)
        return 1
    print("ok", m.get("id"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
