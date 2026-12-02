#!/bin/bash
# 가짜 PR 병합 정리기. 받은 인자를 FAKE_DIR/cleanup.calls 에 한 줄로 남김(실제 작업 공간·카드는 건드리지 않음)
echo "$*" >> "${FAKE_DIR:?}/cleanup.calls"
