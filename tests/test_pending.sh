#!/bin/bash
# slack_pending.sh 케이스: 정상·원문 이력·수정 상한·수정 재시도·빈 목록·이력 실패 차단·전송 직후 이력 실패·429·시간 예산·중복 실행
. "$(dirname "$0")/lib.sh"
PEND="$SCRIPTS/slack_pending.sh"
export LRM_RETRY_CAP=0
NOW=$(date +%s)
# 채널 표: 대기 목록은 decide 종류 채널로 게시(기록의 옛 DM 채널 DTEST 와 다름)
CHT=$(mktemp); trap 'rm -f "$CHT"' EXIT
printf '{"channels":{"work":"CWORK0001","decide":"CDECID001"},"kinds":{"decide":"decide"},"default":"work"}' > "$CHT"; export LRM_CHANNELS="$CHT"

# 결정 3건: D1 미답, D2 답함(반응 a), D3 미답
seed() {
  cat > "$HUB/slack-sent.jsonl" <<J
{"at":$NOW,"channel":"DTEST","ts":"1.1","thread_ts":"","kind":"text","title":"결정: 첫째","tag":"","form_kind":"decide","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"1.2","thread_ts":"","kind":"text","title":"결정: 둘째","tag":"","form_kind":"decide","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"1.3","thread_ts":"","kind":"text","title":"결정: 셋째","tag":"","form_kind":"decide","options":{"1":"A","2":"B"}}
J
  echo '{"type":"reaction","emoji":"a","action":"a","parent_ts":"1.2","received_at":'"$NOW"'}' > "$HUB/slack-inbox.jsonl"
}
answer() { echo '{"type":"reaction","emoji":"a","action":"a","parent_ts":"'"$1"'","received_at":'"$NOW"'}' >> "$HUB/slack-inbox.jsonl"; }
seed_posted() { echo '{"at":'"$NOW"',"event":"pending_posted","ts":"8.1","channel":"DTEST","titles":["결정: 첫째"]}' > "$(H_FILE)"; }
H_FILE() { echo "$HUB/slack-pending-history.jsonl"; }
ev() { grep -c "\"event\": \"$1\"" "$(H_FILE)" || true; }
PERMA='"chat.getPermalink":[{"ok":true,"permalink":"https://example.test/p"}]'
UPD='"chat.update":[{"ok":true}]'
DEL='"chat.delete":[{"ok":true}]'
# 수정 직전 원문 조회 응답. 둘째는 여러 줄 원문
ORIG='"conversations.history":[{"ok":true,"messages":[{"ts":"1.1","text":"결정: 첫째"},{"ts":"1.2","text":"결정: 둘째\n원문 본문 전체"},{"ts":"1.3","text":"결정: 셋째"}]}]'
POST1='"chat.postMessage":[{"ok":true,"ts":"9.1"},{"ok":true,"ts":"9.2"}]'

echo "[정상] 답한 결정 수정 + 새 대기 메시지, 처음엔 삭제 없음"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
OUT=$(bash "$PEND"); RC=$?
check "종료 코드" 0 "$RC"
check "메시지 수정 1회(답한 결정만)" 1 "$(count chat.update)"
check "수정 본문에 결과 표시" 1 "$(grep -c '✅ 결정: 둘째 — 답: a' "$LOG")"
check "새 대기 메시지 1회" 1 "$(count chat.postMessage)"
check "대기 목록은 표의 decide 채널로(기록의 옛 DM 채널 아님)" 1 "$(grep -c '"channel": "CDECID001"' "$LOG")"
check "삭제 없음(이전 목록 없음)" 0 "$(count chat.delete)"
check "대기 항목 2개" 1 "$(grep -c '답을 기다리는 결정 2개' "$LOG")"
check "이력: 수정 전 기록" 1 "$(ev answered_update)"
check "이력: 수정 전 원문 보존" 1 "$(grep '"answered_update"' "$(H_FILE)" | grep -c '원문 본문 전체')"
check "이력: 새 목록 기록" 1 "$(ev pending_posted)"

echo "[재실행] 새로 보내고 이전 목록을 이력 기록 뒤 삭제, 수정은 반복 안 함"
answer 1.1
: > "$LOG"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "수정 1회(새로 답한 첫째만)" 1 "$(count chat.update)"
check "삭제 1회" 1 "$(count chat.delete)"
check "삭제 대상은 이전 목록 ts" 1 "$(grep -c '"ts": "9.1"' "$LOG")"
check "이력: 삭제 의도 기록" 1 "$(ev pending_deleted)"
check "이력: 삭제 완료 기록" 1 "$(ev delete_done)"
check "이력에 이전 목록 내용" 1 "$(grep '"pending_deleted"' "$(H_FILE)" | grep -c '결정: 첫째')"
check "이력에 삭제 뒤 처리된 결정" 1 "$(grep '"pending_deleted"' "$(H_FILE)" | grep -c '"answered_at"')"
stop_stub

echo "[원문 조회 실패] 원문을 못 얻으면 그 메시지는 수정하지 않고 다음 주기로"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,\"conversations.history\":[{\"ok\":false,\"error\":\"ratelimited\"}],$POST1}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "수정 0회" 0 "$(count chat.update)"
check "수정 사건 기록 없음" 0 "$(ev answered_update)"
swap_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null
check "원문 조회 복구 뒤 수정 1회" 1 "$(count chat.update)"
stop_stub

echo "[수정 상한] 회당 LRM_UPDATE_MAX 개까지, 나머지는 다음 실행"
new_hub; seed; answer 1.1; answer 1.3
start_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
LRM_UPDATE_MAX=2 bash "$PEND" >/dev/null
check "첫 실행 수정 2회" 2 "$(count chat.update)"
: > "$LOG"
LRM_UPDATE_MAX=2 bash "$PEND" >/dev/null
check "다음 실행 남은 1회" 1 "$(count chat.update)"
stop_stub

echo "[수정 재시도] 일시 오류는 다음 실행에 다시, 최종 오류는 다시 안 함"
new_hub; seed
start_stub "{$PERMA,\"chat.update\":[{\"ok\":false,\"error\":\"ratelimited\"}],$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null
check "1회차 수정 시도 1회" 1 "$(count chat.update)"
swap_stub "{$PERMA,\"chat.update\":[{\"ok\":false,\"error\":\"message_not_found\"}],$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null
check "일시 오류 뒤 재시도 1회" 1 "$(count chat.update)"
swap_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null
check "최종 오류 뒤 재시도 0회" 0 "$(count chat.update)"
stop_stub

echo "[수정 호출 예외] 429 로 수정이 끝나도 재시도 가능 표시를 남겨 다음 실행에 다시 수정"
new_hub; seed
start_stub "{$PERMA,\"chat.update\":[{\"_status\":429,\"_headers\":{\"Retry-After\":\"0\"},\"ok\":false}],$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드 1" 1 "$RC"
check "이력: 일시 실패 표시" 1 "$(grep '"update_failed"' "$(H_FILE)" | grep -c '"final": false')"
swap_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null 2>&1
check "다음 실행에서 수정 재시도 1회" 1 "$(count chat.update)"
stop_stub

echo "[빈 목록] 전부 답함 → 새 메시지 없이 이전 목록만 정리"
new_hub; seed; answer 1.1; answer 1.3
seed_posted
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"ok\":true,\"ts\":\"9.1\"}]}"
OUT=$(bash "$PEND"); RC=$?
check "종료 코드" 0 "$RC"
check "출력" "대기 0" "$OUT"
check "새 메시지 0회" 0 "$(count chat.postMessage)"
check "이전 목록 삭제 1회" 1 "$(count chat.delete)"
stop_stub

echo "[빈 목록·이력 없음] 기록 파일 없는 첫 실행도 정상"
new_hub; : > "$HUB/slack-sent.jsonl"; : > "$HUB/slack-inbox.jsonl"
start_stub "{$PERMA}"
OUT=$(bash "$PEND"); RC=$?
check "종료 코드" 0 "$RC"
check "출력" "대기 0" "$OUT"
check "API 호출 0회" 0 "$(wc -l < "$LOG" | tr -d ' ')"
stop_stub

echo "[이력 선검사] 쓰기 불가면 전송·수정·삭제 모두 안 함"
new_hub; seed
seed_posted; chmod 444 "$(H_FILE)"
start_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드 1" 1 "$RC"
check "삭제 0회" 0 "$(count chat.delete)"
check "수정 0회" 0 "$(count chat.update)"
check "새 메시지 0회" 0 "$(count chat.postMessage)"
stop_stub

echo "[이력 선검사·답한 결정 없음] 수정이 없어도 대기 목록 전송을 막음"
new_hub; seed; : > "$HUB/slack-inbox.jsonl"
seed_posted; chmod 444 "$(H_FILE)"
start_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드 1" 1 "$RC"
check "새 메시지 0회" 0 "$(count chat.postMessage)"
stop_stub

echo "[전송 직후 이력 실패] 방금 보낸 메시지를 회수하고 이전 목록은 남김"
new_hub; seed; : > "$HUB/slack-inbox.jsonl"
seed_posted
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"ok\":true,\"ts\":\"9.1\",\"_chmod\":\"$(H_FILE)\"}]}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드 1" 1 "$RC"
check "삭제는 방금 보낸 것 1회" 1 "$(count chat.delete)"
check "삭제 대상 ts" 1 "$(grep -c '"ts": "9.1"' "$LOG")"
check "이전 목록 삭제 안 함" 0 "$(grep -c '"ts": "8.1"' "$LOG")"
stop_stub

echo "[429] 새 메시지 전송이 계속 거절되면 이전 목록을 지우지 않음"
new_hub; seed
seed_posted
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"_status\":429,\"_headers\":{\"Retry-After\":\"0\"},\"ok\":false}]}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드 1" 1 "$RC"
check "전송 재시도 포함 3회" 3 "$(count chat.postMessage)"
check "삭제 0회" 0 "$(count chat.delete)"
stop_stub

echo "[429 한 번] Retry-After 후 재시도 성공"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"_status\":429,\"_headers\":{\"Retry-After\":\"0\"},\"ok\":false},{\"ok\":true,\"ts\":\"9.1\"}]}"
bash "$PEND" >/dev/null 2>&1; RC=$?
check "종료 코드" 0 "$RC"
check "전송 2회" 2 "$(count chat.postMessage)"
stop_stub

echo "[Retry-After] 알려 준 시간만큼 쉼"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"_status\":429,\"_headers\":{\"Retry-After\":\"2\"},\"ok\":false},{\"ok\":true,\"ts\":\"9.1\"}]}"
T0=$(now_ms); LRM_RETRY_CAP=20 bash "$PEND" >/dev/null 2>&1; T1=$(now_ms)
check "대기 2초 이상" yes "$([ $((T1 - T0)) -ge 1900 ] && echo yes || echo no)"
stop_stub

echo "[시간 예산] 남은 예산보다 긴 대기는 쉬지 않고 실패 처리"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,$ORIG,\"chat.postMessage\":[{\"_status\":429,\"_headers\":{\"Retry-After\":\"30\"},\"ok\":false}]}"
T0=$(now_ms); LRM_RETRY_CAP=20 LRM_PENDING_BUDGET=2 bash "$PEND" >/dev/null 2>&1; RC=$?; T1=$(now_ms)
check "종료 코드 1" 1 "$RC"
check "2초 안에 종료" yes "$([ $((T1 - T0)) -lt 2500 ] && echo yes || echo no)"
check "전송 1회" 1 "$(count chat.postMessage)"
stop_stub

echo "[중복 실행] 잠금이 있으면 호출 없이 종료"
new_hub; seed; mkdir "$HUB/.slack-pending.lock"
start_stub "{$PERMA}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드 75(잠금으로 건너뜀)" 75 "$RC"
check "API 호출 0회" 0 "$(wc -l < "$LOG" | tr -d ' ')"
stop_stub

echo "[dry-run] 전송·수정·이력 없음"
new_hub; seed
start_stub "{$PERMA}"
bash "$PEND" --dry-run >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "전송 0회" 0 "$(count chat.postMessage)"
check "이력 파일 없음" no "$([ -e "$(H_FILE)" ] && echo yes || echo no)"
stop_stub

# 번호 카드 3장: T1 터미널에서 답함(버튼 줄 모양, source terminal), T2 글 답만 옴, T3 미답
seed_cards() {
  cat > "$HUB/slack-sent.jsonl" <<J
{"at":$NOW,"channel":"DTEST","ts":"2.1","thread_ts":"","kind":"text","title":"계획 승인: 첫째","tag":"","form_kind":"decide","decision_id":"D-T1","options":{"1":"승인","2":"보류"}}
{"at":$NOW,"channel":"DTEST","ts":"2.2","thread_ts":"","kind":"text","title":"둘째 정하기","tag":"","form_kind":"decide","decision_id":"D-T2","options":{"1":"A 안","2":"B 안"}}
{"at":$NOW,"channel":"DTEST","ts":"2.3","thread_ts":"","kind":"text","title":"셋째 정하기","tag":"","form_kind":"decide","decision_id":"D-T3","options":{"1":"A 안","2":"B 안"}}
J
  cat > "$HUB/slack-inbox.jsonl" <<J
{"type":"button","parent_ts":"2.1","channel":"DTEST","title":"계획 승인: 첫째","decision_id":"D-T1","kind":"decide","option_text":"승인","received_at":$NOW,"action":"pick","pick":1,"text":"승인할게","source":"terminal"}
{"type":"thread_reply","ts":"2.25","parent_ts":"2.2","kind":"decide","decision_id":"D-T2","action":"free","text":"잠깐만 보고 답할게","received_at":$NOW}
J
}

echo "[터미널 답] 닫힘 기록 파일 없이도 답 기록만으로 대기에서 빠지고, 고쳐 쓴 글에 답 내용이 보임"
new_hub; seed_cards
start_stub "{$PERMA,$UPD,$DEL,\"conversations.history\":[{\"ok\":true,\"messages\":[{\"ts\":\"2.1\",\"text\":\"계획 승인: 첫째\"}]}],$POST1}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "터미널에서 답한 카드만 수정 1회" 1 "$(count chat.update)"
check "수정 글에 답 내용" 1 "$(grep -c '✅ 계획 승인: 첫째 — 답: 승인' "$LOG")"
check "대기 항목 2개(글 답 카드는 닫지 않음)" 1 "$(grep -c '답을 기다리는 결정 2개' "$LOG")"
check "글 답이 온 카드에 표시" 1 "$(grep -c 'D-T2 — 글 답 도착, 담당 확인 중' "$LOG")"
check "미답 카드는 표시 없음" 0 "$(grep -c 'D-T3 — ' "$LOG")"
check "머리글은 버튼으로 답(이모지 안내 없음)" 1,0 "$(grep -c '버튼으로 답' "$LOG"),$(grep -c '이모지로 답' "$LOG")"
stop_stub

# 목록에 들어가면 안 되는 것 5가지와 들어가야 하는 것 2가지. 설정 표(hubs/pending_rules.tsv): 기한 48시간, 감시기 번호(머리말 + 해시 10자리) 제외
# 판정 경우 자체는 tests/pending_judge 의 표에 있음. 여기는 스크립트가 그 판정을 실제 목록에 쓰는지만 봄
OLD=$((NOW - 3 * 86400))
seed_mixed() {
  cat > "$HUB/slack-sent.jsonl" <<J
{"at":$NOW,"channel":"DTEST","ts":"3.1","thread_ts":"","kind":"text","title":"최근 결정","tag":"","form_kind":"decide","decision_id":"D-N1","options":{"1":"A","2":"B"}}
{"at":$OLD,"channel":"DTEST","ts":"3.2","thread_ts":"","kind":"text","title":"사흘 전 결정","tag":"","form_kind":"decide","decision_id":"D-O1","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"3.3","thread_ts":"","kind":"text","title":"멈춘 워커 감시 — 응답 없음 1건","tag":"","form_kind":"decide","decision_id":"D-ST40a3edd6b4","options":{"1":"알리기","2":"무시"}}
{"at":$NOW,"channel":"DTEST","ts":"3.4","thread_ts":"","kind":"text","title":"재시작 감시","tag":"","form_kind":"decide","decision_id":"D-RS0123456789","options":{"1":"재개","2":"무시"}}
{"at":$NOW,"channel":"DTEST","ts":"3.5","thread_ts":"","kind":"text","title":"Slack 결정 카드를 작업 스레드 안으로","tag":"","form_kind":"progress"}
{"at":$NOW,"channel":"DTEST","ts":"3.6","thread_ts":"","kind":"text","title":"매점은 몇 일차부터 보일까","tag":"","form_kind":"decide","decision_id":"D-STOREDAY","options":{"1":"1일차","2":"3일차"}}
{"at":$NOW,"channel":"DTEST","ts":"3.7","thread_ts":"","kind":"text","title":"선택지 없는 옛 선택 글","tag":"","form_kind":"decide"}
J
  : > "$HUB/slack-inbox.jsonl"
}

echo "[재알림] 최근 결정만. 오래된 결정·자동 알림·제목에 결정이 든 일반 글은 빠짐"
new_hub; seed_mixed
start_stub "{$PERMA,$UPD,$DEL,$POST1}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "대기 항목 2개" 1 "$(grep -c '답을 기다리는 결정 2개' "$LOG")"
check "최근 결정은 있음" 1 "$(grep -c 'D-N1' "$LOG")"
check "감시기와 머리말만 같은 사람 결정은 남음" 1 "$(grep -c 'D-STOREDAY' "$LOG")"
check "오래된 결정·멈춘 워커·재시작 알림·일반 글·선택지 없는 옛 글은 없음" 0,0,0,0,0 "$(grep -c 'D-O1' "$LOG"),$(grep -c 'D-ST40a3edd6b4' "$LOG"),$(grep -c 'D-RS0123456789' "$LOG"),$(grep -c '작업 스레드 안으로' "$LOG"),$(grep -c '선택지 없는 옛 선택 글' "$LOG")"
check "오래된 결정 수를 한 줄로 알림" 1 "$(grep -c '오래된 결정 1개는 다시 알리지 않음' "$LOG")"
stop_stub

echo "[대기 명령] --all 이면 오래된 결정도 표시와 함께 보임. 자동 알림은 여전히 빠짐"
new_hub; seed_mixed
start_stub "{$PERMA,$UPD,$DEL,$POST1}"
bash "$PEND" --all >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "대기 항목 3개" 1 "$(grep -c '답을 기다리는 결정 3개' "$LOG")"
check "오래된 결정에 표시" 1 "$(grep -c 'D-O1 — 오래됨' "$LOG")"
check "자동 알림은 없음" 0 "$(grep -c 'D-ST40a3edd6b4' "$LOG")"
stop_stub

echo "[오래된 것만] 재알림은 보내지 않고, 감시기 카드는 답하면 여전히 고쳐 씀"
new_hub; seed_mixed
python3 - "$HUB/slack-sent.jsonl" <<'PY'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
rows = [r for r in rows if r["ts"] in ("3.2", "3.3")]
open(sys.argv[1], "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
PY
echo "3.3" > "$HUB/slack-done.txt"
start_stub "{$PERMA,$UPD,$DEL,\"conversations.history\":[{\"ok\":true,\"messages\":[{\"ts\":\"3.3\",\"text\":\"멈춘 워커 감시\"}]}],$POST1}"
OUT=$(bash "$PEND"); RC=$?
check "종료 코드" 0 "$RC"
check "새 대기 메시지 0회" 0 "$(count chat.postMessage)"
check "출력" "대기 0" "$OUT"
check "답한 감시기 카드는 고쳐 씀" 1 "$(count chat.update)"
stop_stub

echo "[스레드 안 카드] 대기 목록에 뜨고, 답하면 수정 전 원문을 그 스레드에서 읽어 이력에 남김(채널 이력에는 스레드 답글이 없음)"
new_hub
cat > "$HUB/slack-sent.jsonl" <<J
{"at":$NOW,"channel":"DTEST","ts":"4.2","thread_ts":"4.1","kind":"text","title":"스레드 결정 하나","tag":"","form_kind":"decide","decision_id":"D-TH1","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"4.3","thread_ts":"4.1","kind":"text","title":"스레드 결정 둘","tag":"","form_kind":"decide","decision_id":"D-TH2","options":{"1":"A","2":"B"}}
J
echo "4.2" > "$HUB/slack-done.txt"
start_stub "{$PERMA,$UPD,$DEL,\"conversations.history\":[{\"ok\":true,\"messages\":[{\"ts\":\"4.1\",\"text\":\"스레드 부모 글\"}]}],\"conversations.replies\":[{\"ok\":true,\"messages\":[{\"ts\":\"4.1\",\"text\":\"스레드 부모 글\"},{\"ts\":\"4.2\",\"text\":\"스레드 결정 하나\n스레드 카드 원문\"}]}],$POST1}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "답 없는 스레드 카드는 대기 목록에" 1,1 "$(grep -c '답을 기다리는 결정 1개' "$LOG"),$(grep -c 'D-TH2' "$LOG")"
check "원문은 스레드 답글에서 읽음" 1,4.1 "$(count conversations.replies),$(grep '"conversations.replies"' "$LOG" | jq -r '.query.ts // .body' | grep -o '4\.1' | head -1)"
check "이력: 스레드 카드의 수정 전 원문 보존" 1 "$(grep '"answered_update"' "$(H_FILE)" | grep -c '스레드 카드 원문')"
stop_stub

echo "[스레드 글 답] 작업 스레드에 결정 번호로 시작하는 글이 오면 그 카드에 '글 답 도착' 표시(닫지는 않음). 번호 없는 글·질문은 표시 없음"
new_hub
cat > "$HUB/slack-sent.jsonl" <<J
{"at":$NOW,"channel":"DTEST","ts":"5.2","thread_ts":"5.1","kind":"text","title":"스레드 결정 가","tag":"","form_kind":"decide","decision_id":"D-TW1","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"5.3","thread_ts":"5.1","kind":"text","title":"스레드 결정 나","tag":"","form_kind":"decide","decision_id":"D-TW2","options":{"1":"A","2":"B"}}
{"at":$NOW,"channel":"DTEST","ts":"5.4","thread_ts":"5.1","kind":"text","title":"스레드 결정 다","tag":"","form_kind":"decide","decision_id":"D-TW3","options":{"1":"A","2":"B"}}
J
cat > "$HUB/slack-inbox.jsonl" <<J
{"type":"thread_reply","ts":"5.5","parent_ts":"5.1","text":"D-TW1 둘을 합쳐서 갑니다","channel":"DTEST"}
{"type":"thread_reply","ts":"5.6","parent_ts":"5.1","text":"색을 더 진하게","channel":"DTEST"}
{"type":"thread_reply","ts":"5.7","parent_ts":"5.1","text":"D-TW3 이건 왜 필요한가요?","channel":"DTEST"}
J
start_stub "{$PERMA,$UPD,$DEL,$POST1}"
bash "$PEND" >/dev/null; RC=$?
check "종료 코드" 0 "$RC"
check "세 카드 모두 대기(글 답은 닫지 않음)" 1 "$(grep -c '답을 기다리는 결정 3개' "$LOG")"
check "번호로 시작하는 글이 온 카드에만 표시" 1,0,0 "$(grep -c 'D-TW1 — 글 답 도착' "$LOG"),$(grep -c 'D-TW2 — ' "$LOG"),$(grep -c 'D-TW3 — ' "$LOG")"
stop_stub

echo "[표 오류] 표를 못 읽으면 DM 폴백 없이 원인 출력 후 종료 코드 2, 게시 없음"
new_hub; seed
start_stub "{$PERMA,$UPD,$DEL,$ORIG,$POST1}"
LRM_CHANNELS="$HUB/none.json" bash "$PEND" > "$HUB/o" 2> "$HUB/e"; RC=$?
check "종료 코드 2" 2 "$RC"
check "원인·조치 출력" 1 "$(grep -c '채널 표 없음' "$HUB/e")"
check "게시 호출 0회" 0 "$(count chat.postMessage)"
stop_stub

summary
