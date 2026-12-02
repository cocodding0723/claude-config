#!/usr/bin/env bash
# Stop: 허브 세션이 "다음 행동: …"만 쓰고 멈추면 1회 되돌려 계속 진행시킴.
# 왜: 코디네이터가 스스로 정한 다음 행동을 보고만 하고 턴을 끝내, 사용자가 다시 말할 때까지 작업이 멈춤(12-02).
# 대상: 허브(경로에 coord-* 폴더) 또는 ORCA_ROLE=coordinator|hub|worker. 메인·일반 세션은 대상 아님.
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
printf '%s' "$last" | grep -qE '다음 (행동|단계|할 일)|이어서 .*(합니다|하겠습니다|씁니다|갑니다)' || exit 0
printf '%s' "$last" | grep -qE '기다|대기|답(을|이|변)|승인|확인 부탁|결정 (카드|요청)|카드를 올렸|hub_wait|백그라운드|CI|(작업자|워커)|(보고하|끝나|오|되|들어오|통과하)면|막혔|차단' && exit 0
jq -cn '{decision:"block",reason:"[keep-going] 마지막 문단에 다음 행동을 적고 멈췄다. 기다릴 신호(사용자 답·승인·작업자·CI)가 없으면 보고로 끝내지 말고 지금 그 행동을 실행한다. 정말 사람 판단이 필요하면 decide 카드를 올리고 무엇을 기다리는지 한 줄로 적은 뒤 멈춘다."}'
