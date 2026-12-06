#!/usr/bin/env bash
# Stop: 허브 세션이 "다음 행동: …"만 쓰고 멈추면 1회 되돌려 계속 진행시킴.
# 왜: 코디네이터가 스스로 정한 다음 행동을 보고만 하고 턴을 끝내, 사용자가 다시 말할 때까지 작업이 멈춤(12-02).
# 대상: 허브(경로에 coord-* 폴더) 또는 ORCA_ROLE=coordinator|hub|worker. 메인·일반 세션은 대상 아님.
# 기다림 표현(확인하겠·…나오면 확인)인데 마지막 입력 뒤 깨울 장치 호출이 없으면 1회 되돌림.
# 통과: 재진입(stop_hook_active), 마지막 문단에 기다림 신호(사용자 답·승인·카드·대기·CI·작업자)가 있을 때.
input=$(cat)
read -r active cwd tp < <(printf '%s' "$input" | jq -r '[(.stop_hook_active // false | tostring), (.cwd // "" | gsub("\\s";"_")), (.transcript_path // "")] | @tsv' 2>/dev/null | tr '\t' ' ')
[ "$active" = true ] && exit 0
role="${ORCA_ROLE:-}"
if [ -n "$role" ]; then
  case "$role" in coordinator|hub|worker) ;; *) exit 0;; esac
else
  case "/$cwd/" in */coord-*/*) ;; *) exit 0;; esac
fi
msg=$(printf '%s' "$input" | jq -r '.last_assistant_message // ""' 2>/dev/null)
if [ -z "$msg" ] && [ -f "$tp" ]; then
  msg=$(tail -c 300000 "$tp" | grep '"type":"assistant"' | tail -1 | jq -r '[.message.content[]? | select(.type=="text") | .text] | join("\n")' 2>/dev/null)
fi
[ -n "$msg" ] || exit 0
# 마지막 빈 줄 뒤 문단만 봄. 본문 중간의 "승인 카드를 올립니다" 같은 계획 문장에 속지 않게
last=$(printf '%s\n' "$msg" | awk 'NF{p=p $0 "\n"; next} {if(p!="") q=p; p=""} END{print (p!="" ? p : q)}')
# 기다림 끝맺음에 깨울 장치가 없으면 1회 되돌림(LRM-1069: "CI 나오면 확인하겠다"로 끝나 2일 멈춤). 장치 표시는 coord_watch.WAKER_MARKS 와 같음
if printf '%s' "$last" | grep -qE '확인하겠|(나오면|끝나면|오면|통과하면|되면) .*(확인|이어|진행)' && [ -f "$tp" ]; then
  if ! tail -c 300000 "$tp" | python3 -c '
import json,sys
hit=False
for ln in sys.stdin:
    try: r=json.loads(ln)
    except ValueError: continue
    b=(r.get("message") or {}).get("content") if isinstance(r,dict) else None
    if r.get("type")=="user" and isinstance(b,str) and b.strip(): hit=False
    if r.get("type")=="assistant" and isinstance(b,list):
        c=json.dumps([x for x in b if isinstance(x,dict) and x.get("type")=="tool_use"],ensure_ascii=False)
        hit=hit or any(m in c for m in ("automations watch-pr","automations create","--once","ScheduleWakeup","CronCreate","hub_wait"))
sys.exit(0 if hit else 1)'; then
    jq -cn '{decision:"block",reason:"[keep-going] 기다림으로 끝내려 하지만 깨울 장치가 없다. orca automations watch-pr·--once 대기·리마인더 중 하나를 만들고 그 id 를 보고에 남긴 뒤 멈춘다. \"확인하겠다\"만으로 끝내면 아무도 깨우지 않는다."}'
    exit 0
  fi
  exit 0
fi
printf '%s' "$last" | grep -qE '다음 (행동|단계|할 일)|이어서 .*(합니다|하겠습니다|씁니다|갑니다)' || exit 0
printf '%s' "$last" | grep -qE '기다|대기|답(을|이|변)|승인|확인 부탁|결정 (카드|요청)|카드를 올렸|hub_wait|백그라운드|CI|(작업자|워커)|(보고하|끝나|오|되|들어오|통과하)면|막혔|차단' && exit 0
jq -cn '{decision:"block",reason:"[keep-going] 마지막 문단에 다음 행동을 적고 멈췄다. 기다릴 신호(사용자 답·승인·작업자·CI)가 없으면 보고로 끝내지 말고 지금 그 행동을 실행한다. 정말 사람 판단이 필요하면 decide 카드를 올리고 무엇을 기다리는지 한 줄로 적은 뒤 멈춘다."}'
