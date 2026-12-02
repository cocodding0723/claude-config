#!/usr/bin/env python3
"""가짜 qa_fix.py: 받은 환경을 FAKE_QA_FIX_OUT 에 남김. LRM_QA_CONF 파일이 없으면 실제 qa_fix 처럼 알림 실패 사유를 stderr 에 씀.
경로가 섞인 stderr 줄(실행기 실패)도 함께 내 실행기 기록에 안 남는지 확인함."""
import json
import os
import sys

KEYS = ("LRM_HUB_DIR", "LRM_QA_FIX_POLICY", "LRM_QA_CONF", "LRM_QA_FIX_MODE")

with open(os.environ["FAKE_QA_FIX_OUT"], "w", encoding="utf-8") as f:
    json.dump({k: os.environ.get(k) for k in KEYS}, f)
if not os.path.isfile(os.environ.get("LRM_QA_CONF") or ""):
    for _ in range(2):  # 같은 사유는 한 번만 기록되는지
        print("qa_fix: 알림 없이 진행 — 설정 읽기 실패 FileNotFoundError", file=sys.stderr)
print(f"수정 실행기 실패: {os.environ['LRM_HUB_DIR']}/secret-path", file=sys.stderr)
print(json.dumps({"mode": "on", "items": [], "stopped": ""}))
