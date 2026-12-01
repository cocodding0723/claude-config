#!/usr/bin/env python3
"""글 종류(kind) → Slack 채널 ID 표 조회. 표는 slack-channels.json 한 곳.

사용:
  channel_table.py resolve --kind <종류>   채널 ID 한 줄 출력(미등록·빈 종류는 default)
  channel_table.py list                    표의 채널 ID 를 줄마다 출력(수신기가 읽을 목록)
표 위치: 환경 변수 LRM_CHANNELS, 없으면 ~/.config/lrm-hubs/slack-channels.json.
오류는 stderr 에 원인·조치 한 줄, 종료 코드 2. 토큰은 쓰지 않음.
"""
import argparse
import json
import os
import re
import sys

ID_RE = re.compile(r"^[CGD][A-Z0-9]{8,}$")
DEFAULT_PATH = "~/.config/lrm-hubs/slack-channels.json"


class TableError(Exception):
    """표를 못 읽거나 내용이 틀림. 메시지는 원인 + 조치."""


class ChannelTable:
    def __init__(self, names, kinds, default):
        self._names = names
        self._kinds = kinds
        self._default = default

    @classmethod
    def load(cls, path):
        path = os.path.expanduser(path)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            raise TableError(f"채널 표 없음: {path}. install.sh 를 다시 실행하거나 LRM_CHANNELS 로 경로 지정")
        except (OSError, json.JSONDecodeError) as e:
            raise TableError(f"채널 표 읽기 실패: {path} ({e}). JSON 문법 확인")
        return cls._parse(data, path)

    @classmethod
    def _parse(cls, data, path):
        if not isinstance(data, dict):
            raise TableError(f"채널 표 형식 오류: {path} 최상위가 객체가 아님. channels·kinds·default 로 구성")
        names = data.get("channels")
        kinds = data.get("kinds", {})
        default = data.get("default")
        if not isinstance(names, dict) or not names:
            raise TableError(f"channels 없음: {path}. 이름: 채널 ID 객체 추가")
        for name, cid in names.items():
            if not isinstance(cid, str) or not ID_RE.match(cid):
                raise TableError(f"채널 ID 형식 오류: channels.{name}={cid!r}. C·G·D 로 시작하는 대문자·숫자 9자 이상")
        if default not in names:
            raise TableError(f"default 가 channels 에 없음: {default!r}. channels 의 이름 중 하나로 지정")
        if not isinstance(kinds, dict):
            raise TableError(f"kinds 형식 오류: {path}. 종류: 채널 이름 객체로 작성")
        for kind, name in kinds.items():
            if name not in names:
                raise TableError(f"kinds.{kind} 가 없는 채널을 가리킴: {name!r}. channels 에 추가하거나 이름 수정")
        return cls(names, kinds, default)

    def channel_for(self, kind):
        name = self._kinds.get(kind or "") or self._default
        return self._names[name]

    def channels(self):
        return set(self._names.values())


def main(argv=None):
    ap = argparse.ArgumentParser(description="글 종류 → Slack 채널 ID 표 조회. 표 위치는 LRM_CHANNELS(기본 " + DEFAULT_PATH + ")")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve", help="종류의 채널 ID 출력. 예: channel_table.py resolve --kind warn")
    r.add_argument("--kind", default="", help="글 종류(비면 default)")
    sub.add_parser("list", help="채널 ID 를 줄마다 출력")
    args = ap.parse_args(argv)
    try:
        table = ChannelTable.load(os.environ.get("LRM_CHANNELS") or DEFAULT_PATH)
    except TableError as e:
        print(e, file=sys.stderr)
        return 2
    if args.cmd == "resolve":
        print(table.channel_for(args.kind))
    else:
        print("\n".join(sorted(table.channels())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
