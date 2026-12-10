#!/bin/bash
# 가짜 gh. pr view → 고정 JSON, pr diff → FAKE_DIR/diff.txt(FAKE_BIG 이면 300파일 초과 거절), api → files.jsonl·댓글 기록
echo "$*" >> "${FAKE_DIR:?}/gh.log"
case "$1 $2" in
  "pr view") echo '{"number":'"$3"',"title":"[LRM-400] eye","headRefName":"feat/LRM-400","body":"본문"}' ;;
  "pr diff") [ -n "${FAKE_BIG:-}" ] && { echo "HTTP 406: Sorry, the diff exceeded the maximum number of files (300)." >&2; exit 1; }; cat "$FAKE_DIR/diff.txt" ;;
  "api repos/"*"/files") cat "$FAKE_DIR/files.jsonl" ;;
  "api repos/"*"/comments") cat "$FAKE_DIR/comment.id" 2>/dev/null; true ;;
  "api -X") echo "$*" >> "$FAKE_DIR/comment.log"; [ "$3" = POST ] && echo 99 > "$FAKE_DIR/comment.id"; echo '{}' ;;
  *) exit 1 ;;
esac
