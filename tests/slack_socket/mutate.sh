#!/usr/bin/env bash
# 수신기 연결 감시 변이 검증: 수신기 사본에 결함을 하나씩 심고 tests/slack_socket/run.sh 가 실패하는지 확인함.
# 원본 작업 트리는 바꾸지 않고 임시 사본(mktemp -d)에서만 실행. ONLY="W1 W3" 처럼 일부만 실행 가능. 검출 못 한 변이가 있으면 종료 코드 1.
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1

HERE=$(cd "$(dirname "$0")" && pwd -P)
SRC="$HERE/../../hubs/scripts/slack_socket.py"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/cc-sockmut.XXXXXX")
trap 'rm -rf "${WORK:?}"' EXIT
MISSED=0
# 수신기는 같은 폴더의 공용 모듈(import)을 찾으므로 변이 사본도 scripts 사본 폴더 안에 둠(밖에 두면 import 실패로 전부 '검출'돼 무의미)
cp -R "$HERE/../../hubs/scripts" "$WORK/scripts"
MUT="$WORK/scripts/mut.py"

case_run() { # 번호 설명 perl 치환식 [원본 대체 파일]: 대체 파일이 있으면 그 내용을 원본으로 삼아 치환(없으면 치환 없이 통째로 시험)
  local id="$1" desc="$2" expr="$3" base="${4:-$SRC}" out rc first
  if [ -n "${ONLY:-}" ] && [[ " $ONLY " != *" $id "* ]]; then return; fi
  cp "$base" "$MUT"
  [ -n "$expr" ] && perl -0pi -e "$expr" "$MUT"
  if [ -n "$expr" ] && cmp -s "$SRC" "$MUT"; then printf '| %s | %s | 정의 오류 | - |\n' "$id" "$desc"; MISSED=$((MISSED + 1)); return; fi
  out=$(SOCK_SCRIPT="$MUT" bash "$HERE/run.sh" 2>&1); rc=$?
  first=$(echo "$out" | grep '^FAIL' | head -1 | sed 's/^FAIL  //' | cut -c1-70)
  if [ "$rc" != 0 ]; then printf '| %s | %s | 검출 | %s |\n' "$id" "$desc" "$first"
  else printf '| %s | %s | **미검출** | - |\n' "$id" "$desc"; MISSED=$((MISSED + 1)); fi
}

# 무변이 사본이 통과해야 아래 '검출'이 변이 때문임을 믿을 수 있음
cp "$SRC" "$MUT"
if ! SOCK_SCRIPT="$MUT" bash "$HERE/run.sh" >/dev/null 2>&1; then echo "무변이 사본이 시험을 통과하지 못함 — 변이 결과 무의미"; exit 1; fi
echo '| 변이 | 내용 | 결과 | 먼저 실패한 검사 |'
echo '|---|---|---|---|'
case_run W1 "끊김 임계 비교 반전(>= → <)" 's/now - down_since >= timing\.down_s/now - down_since < timing.down_s/'
case_run W2 "끊김 재연결 호출 삭제" 's/(elif now - down_since >= timing\.down_s:\n\s+try:\n\s+)client = swap\(client, make\)/$1client = client/'
case_run W3 "5연속 실패 종료 삭제" 's/if fails >= MAX_FAILS:/if False:/'
case_run W4 "생존 로그에 값 추가(pid)" 's/(재연결=\{pulse\.reconnects\}회)"/$1 pid={os.getpid()}"/'
case_run W5 "정기 재연결 0 이어도 수행" 's/if up and down_since is None and timing\.refresh_s and /if up and down_since is None and /'
case_run W6 "생존 로그 주기 무시(매 점검)" 's/if now - last_alive >= timing\.alive_s:/if True:/'
case_run W7 "실패 로그에 예외 본문 포함" 's/재연결 실패 \{type\(err\)\.__name__\} \{fails\}/재연결 실패 {type(err).__name__} {err} {fails}/'
case_run W8 "봇 자신 이벤트 필터 제거" 's/event\.get\("bot_id"\) or \(me and/(me and/'
case_run W9 "옛 클라이언트 정리 삭제" 's/    retire\(old\)\n/    pass\n/'
case_run W10 "재연결 성공 뒤 실패 횟수 초기화 삭제" 's/down_since, fails, last_refresh = None, 0, now/down_since, last_refresh = None, now/'
case_run W11 "끊김 재연결 뒤 수집 트리거 삭제" 's/(                log\("재연결됨"\)\n)                trigger\.fire\("재연결"\)\n(            up = is_up)/$1$2/'
# 리뷰 지적(예외 없는 연결 실패·runner 누수·늦은 연결)과 기본값·폭주·리스너 변이
case_run W12 "연결 뒤 is_connected 확인 삭제(연결 안 됨을 성공으로 처리)" 's/    if not is_up\(client\):\n        raise ConnectionError\("연결 안 됨"\)\n//'
case_run W13 "첫 연결에서 연결 확인 생략" 's/        connect_checked\(client\)\n/        client.connect()\n/'
case_run W14 "옛 클라이언트 runner 종료 삭제" 's/    bounded\("runner", lambda: end_runner\(client\), RETIRE_TIMEOUT_S\)\n//'
case_run W15 "close 뒤 disconnect 재호출 삭제" 's/    quiet\("disconnect", lambda: client\.disconnect\(\)\)\n//'
case_run W16 "runner 종료 전 terminated 플래그 삭제(join 영구 대기)" 's/        state\.terminated = True[^\n]*\n/        pass\n/'
case_run W17 "실패한 새 클라이언트 정리 삭제" 's/        retire\(fresh\)\n        raise/        raise/'
case_run R1 "끊김 임계 기본값 60→600" 's/env_secs\("LRM_SOCKET_DOWN_S", 60\.0\)/env_secs("LRM_SOCKET_DOWN_S", 600.0)/'
case_run R2 "정기 재연결 기본 단위 오류(6*3600→6*60)" 's/6 \* 3600\.0/6 * 60.0/'
case_run R4 "SDK 자체 복구 때 실패 횟수 초기화 안 함" 's/down_since, fails = None, 0/down_since = None/'
case_run R5 "새 클라이언트에 수신 리스너 안 붙임" 's/    fresh = make\(\)\n/    fresh = make()\n    fresh.socket_mode_request_listeners.clear()\n/'
case_run R6 "정기 재연결 뒤 주기 갱신 삭제(매 점검 재연결 폭주)" 's/            last_refresh = now  # 실패해도/            pass  # 실패해도/'
# runner 정리 시간 상한(SDK join 영구 대기 대비)
case_run W18 "runner 정리 상한 제거(join 무기한)" 's/worker\.join\(limit_s\)/worker.join()/'
case_run W19 "runner 정리를 스레드 없이 직접 호출" 's/    worker\.start\(\)\n    worker\.join\(limit_s\)\n/    worker.run()\n/'
case_run W20 "시간 초과 로그 삭제" 's/        log\(f"정리 \{step\} 시간 초과 \{limit_s:g\}초"\)/        pass/'
case_run W21 "정리 상한 환경 변수 무시" 's/RETIRE_TIMEOUT_S = env_secs\("LRM_SOCKET_RETIRE_TIMEOUT_S", 5\.0\)/RETIRE_TIMEOUT_S = 5.0/'
case_run R7 "정리 상한 기본값 5→500" 's/"LRM_SOCKET_RETIRE_TIMEOUT_S", 5\.0/"LRM_SOCKET_RETIRE_TIMEOUT_S", 500.0/'
# 잠금 재시도
case_run L1 "잠금 응답 재시도 삭제" 's/        if is_locked\(out\.stdout\):\n            self\._retry\(reason, attempt\)/        pass/'
case_run L2 "재시도 상한 무시" 's/if attempt >= self\._retry_max:/if False:/'
case_run L3 "새 이벤트가 예약한 뒤에도 재시도 예약(타이머 중복)" 's/if self\._timer is None:  # 새 이벤트/if True:  # 새 이벤트/'
case_run L4 "파싱 실패도 재시도" 's/    except ValueError:\n        return False/    except ValueError:\n        return True/'
# 이벤트 큐: 큐 제거·직접 처리·이벤트마다 스레드·동시성 복원·버튼 큐 경유·중복 판정 제거·큐 도입 전 코드
PARENT=$(mktemp "$WORK/parent.XXXXXX")
git -C "$HERE" show "${QUEUE_BASE:-548c4b6^}:hubs/scripts/slack_socket.py" > "$PARENT" 2>/dev/null || : > "$PARENT"
case_run Q1 "큐 제거(수신 콜백에서 직접 처리)" 's/        events\.put\(req\)[^\n]*\n/        process(req)\n/'
case_run Q2 "이벤트마다 새 스레드로 처리(큐 대신)" 's/        events\.put\(req\)[^\n]*\n/        threading.Thread(target=process, args=(req,), daemon=True).start()\n/'
case_run Q3 "SDK 클라이언트 concurrency=1 제거(풀 10)" 's/SocketModeClient\(app_token=app_token, concurrency=1\)/SocketModeClient(app_token=app_token)/'
case_run Q4 "버튼 클릭도 큐로 처리" 's/            threading\.Thread\(target=handle_click, args=\(req,\), daemon=True\)\.start\(\)\n            return/            events.put(req)\n            return/; s/(    def process\(req: SocketModeRequest\) -> None:\n)/$1        if req.type == "interactive":\n            return handle_click(req)\n/'
case_run Q5 "버튼 클릭을 수신 콜백에서 직접 실행(concurrency=1 이라 뒤 ack 가 밀림)" 's/            threading\.Thread\(target=handle_click, args=\(req,\), daemon=True\)\.start\(\)\n/            handle_click(req)\n/'
case_run Q6 "중복 event_id 판정 제거" 's/if not seen\.first\(\(req\.payload or \{\}\)\.get\("event_id"\) or ""\):/if False:/'
case_run Q7 "소비 예외 뒤 처리 중단(on_error 가 SystemExit)" 's/lambda err: log\(f"이벤트 처리 실패 \{type\(err\)\.__name__\}"\)/lambda err: (_ for _ in ()).throw(SystemExit(1))/'
case_run Q8 "큐 도입 전 코드(부모 커밋)" '' "$PARENT"
echo
[ "$MISSED" = 0 ] && echo "변이 전부 검출" || echo "미검출·정의 오류 ${MISSED}건"
[ "$MISSED" = 0 ]
