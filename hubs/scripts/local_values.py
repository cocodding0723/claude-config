#!/usr/bin/env python3
"""이 컴퓨터의 설정 값(values.env) 읽기. 셸 쪽은 lib/chat.sh 가 같은 파일을 읽음.
파일: CLAUDE_CONFIG_VALUES(시험용) → ~/.config/claude-config/values.env. 없거나 못 읽으면 빈 값."""
import contextlib
import os


def path() -> str:
    return os.environ.get("CLAUDE_CONFIG_VALUES") or os.path.expanduser("~/.config/claude-config/values.env")


def get(key: str, env: str = "") -> str:
    """KEY=값 줄의 값(앞뒤 공백 제거). 없으면 ''.
    env: 재정의 환경 변수 이름. 설정돼 있으면 빈 값이어도 그 값을 씀(시험에서 이 컴퓨터 값 끄기)"""
    if env and env in os.environ:
        return os.environ[env].strip()
    with contextlib.suppress(OSError):
        with open(path(), encoding="utf-8") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k == key:
                    return v.strip()
    return ""
