#!/bin/bash
# slack_notify.sh 시험용 가짜 curl. 실제 네트워크 접속 없음. 주소가 127.0.0.1 이 아니면 실패(7)해 실제 Slack 으로 못 나가게 막음.
# 기록 폴더는 환경 변수 FAKE_CURL_LOG. 인증 헤더 값은 기록하지 않음(토큰 비노출 시험).
#   calls.log   호출마다 주소 한 줄 + 인자(Authorization 값 가림)
#   post.json   마지막 chat.postMessage / files.completeUploadExternal 본문(-d JSON)
#   posts.log   위 두 호출의 본문 전체(한 줄씩, 순서 보존)
#   fail.link   내용이 있으면 chat.getPermalink 가 실패 응답
#   history.text 내용이 있으면 conversations.history 가 그 글을 가진 메시지 1건으로 응답(없으면 not_found)
#   fail.ts     내용이 있으면 files.info 가 shares 없는 응답(파일 공유 지연 흉내). 없으면 shares.private.Dfake 에 ts 1700000009.000200
#   update.json 마지막 chat.update 본문 · fail.upd 내용이 있으면 chat.update 가 그 오류로 응답
#   fail.api    내용이 있으면 chat.postMessage 가 {"ok":false,"error":"<파일 내용>"} 로 응답
set -u
LOG="${FAKE_CURL_LOG:?}"
url="" body="" prev=""
for a in "$@"; do
  case "$prev" in -d) body="$a" ;; esac
  prev="$a"; url="$a"
done
printf '%s\n' "$url" >> "$LOG/calls.log"
args=""
for a in "$@"; do
  case "$a" in Authorization:*) a="Authorization: <가림>" ;; esac
  args="$args [$a]"
done
printf '  args:%s\n' "$args" >> "$LOG/calls.log"
case "$url" in
  http://127.0.0.1:*) ;;
  *) exit 7 ;;
esac
method="${url##*/}"
case "$method" in
  conversations.open) printf '{"ok":true,"channel":{"id":"Dfake"}}' ;;
  chat.postMessage)
    if [ -s "$LOG/fail.api" ]; then printf '{"ok":false,"error":"%s"}' "$(cat "$LOG/fail.api")"; exit 0; fi
    printf '%s' "$body" > "$LOG/post.json"; printf '%s\n' "$body" >> "$LOG/posts.log"
    printf '{"ok":true,"ts":"1700000000.000100"}' ;;
  chat.update)
    if [ -s "$LOG/fail.upd" ]; then printf '{"ok":false,"error":"%s"}' "$(cat "$LOG/fail.upd")"; exit 0; fi
    printf '%s' "$body" > "$LOG/update.json"
    printf '{"ok":true,"ts":"%s"}' "$(printf '%s' "$body" | jq -r .ts)" ;;
  chat.getPermalink)
    if [ -s "$LOG/fail.link" ]; then printf '{"ok":false,"error":"message_not_found"}'; exit 0; fi
    printf '{"ok":true,"permalink":"https://example.slack.com/archives/Dfake/p1700000000000100"}' ;;
  conversations.history)
    if [ -s "$LOG/history.text" ]; then jq -Rs '{ok:true,messages:[{text:.}]}' "$LOG/history.text"; else printf '{"ok":false,"error":"channel_not_found"}'; fi ;;
  files.getUploadURLExternal) printf '{"ok":true,"upload_url":"http://127.0.0.1:9/upload","file_id":"Ffake1"}' ;;
  upload) ;;
  files.completeUploadExternal)
    printf '%s' "$body" > "$LOG/post.json"; printf '%s\n' "$body" >> "$LOG/posts.log"
    printf '{"ok":true,"files":[{"id":"Ffake1"}]}' ;;
  files.info)
    if [ -s "$LOG/fail.ts" ]; then printf '{"ok":true,"file":{"id":"Ffake1","shares":{}}}'; exit 0; fi
    printf '{"ok":true,"file":{"id":"Ffake1","shares":{"private":{"Dfake":[{"ts":"1700000009.000200"}],"CWORK0001":[{"ts":"1700000009.000200"}],"CDECID001":[{"ts":"1700000009.000200"}],"CALERT001":[{"ts":"1700000009.000200"}]}}}}' ;;
  *) printf '{"ok":false,"error":"no_fixture"}' ;;
esac
