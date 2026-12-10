"""PR 스모크가 쓰는 QA 수정 모드·경로(12-10 되살림, 00b2cf66 이전 qa_fix 에서 모드 읽기·큐 이름만).
수정 큐 실행기(feature_open 호출)는 되살리지 않음: qa-fix.mode 가 off 면 큐는 쌓이기만 함."""
import os

import qa_core

OFF, DRY, ON = "off", "dry", "on"
MODES = (OFF, DRY, ON)
KEY_RE = qa_core.KEY_RE
QUEUE = qa_core.QUEUE_FILE


def hub_dir() -> str:
    return os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")


def read_mode(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            mode = f.read().strip().lower()
    except OSError:
        return OFF
    return mode if mode in MODES else OFF
