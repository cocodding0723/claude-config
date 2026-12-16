#!/usr/bin/env python3
"""표(hubs/mcp_off.tsv)의 폴더마다 MCP 서버를 꺼 둠. Claude Code 의 프로젝트별 disabledMcpServers 를 씀.

봇 자동 실행에 claude.ai 연결 도구가 실리지 않게 하려는 것(12-16). 환경 변수 ENABLE_CLAUDEAI_MCP_SERVERS 는
Orca 봇 채팅 실행에 넣을 길이 없고, 폴더 .claude/settings.json 의 env 는 연결보다 늦게 읽혀 일부만 꺼짐.
사용: mcp_off.py [--apply] [--table 경로] [--config .claude.json 경로]...   기본은 바꿀 것만 출력
  --config 를 안 주면 ~/.claude.json 과 Orca 계정 폴더(claude-profiles/*/home/.claude.json) 전부
종료 코드: 0 성공(바꿀 것 없음 포함), 1 설정 파일 쓰기 실패, 2 표·인자 오류
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
TABLE = os.path.join(HERE, "..", "mcp_off.tsv")
PROFILES = "~/Library/Application Support/orca/claude-profiles/*/home/.claude.json"


def rows(path: str) -> dict:
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            folder, _, names = line.rstrip("\n").partition("\t")
            if not names:
                raise ValueError(f"칸 부족: {line.strip()} — 폴더<TAB>서버들")
            out[os.path.expanduser(folder)] = [n.strip() for n in names.split(",") if n.strip()]
    return out


def configs() -> list:
    found = [os.path.expanduser("~/.claude.json"), *glob.glob(os.path.expanduser(PROFILES))]
    return [p for p in found if os.path.isfile(p)]


def plan(data: dict, table: dict) -> dict:
    """{폴더: 더할 서버}. 이미 꺼진 것은 뺌"""
    projects = data.get("projects") or {}
    todo = {}
    for folder, names in table.items():
        have = set((projects.get(folder) or {}).get("disabledMcpServers") or [])
        add = [n for n in names if n not in have]
        if add:
            todo[folder] = add
    return todo


def apply(path: str, table: dict) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    todo = plan(data, table)
    if not todo:
        return {}
    for folder, add in todo.items():
        proj = data.setdefault("projects", {}).setdefault(folder, {})
        proj["disabledMcpServers"] = list(proj.get("disabledMcpServers") or []) + add
    with open(path + ".mcp_off.tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(path + ".mcp_off.tmp", path)
    return todo


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mcp_off.py", description="폴더별 MCP 서버 끄기")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--table", default=TABLE)
    p.add_argument("--config", action="append", default=[])
    a = p.parse_args(argv)
    try:
        table = rows(a.table)
    except (OSError, ValueError) as err:
        sys.stderr.write(f"오류: 표 읽기 실패 {err} — {a.table} 확인\n")
        return 2
    rc = 0
    for path in a.config or configs():
        try:
            if a.apply:
                todo = apply(path, table)
            else:
                with open(path, encoding="utf-8") as f:
                    todo = plan(json.load(f), table)
        except (OSError, ValueError) as err:
            sys.stderr.write(f"오류: {path} {err} — 파일 권한·JSON 확인\n")
            rc = 1
            continue
        for folder, add in todo.items():
            print(f"{'끔' if a.apply else '끌 것'}\t{path}\t{folder}\t{', '.join(add)}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
