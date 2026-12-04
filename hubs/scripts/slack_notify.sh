#!/bin/bash
# 봇으로 채널 표(channel_table.py)의 종류별 채널에 글·파일 게시(스레드 답글·--update 는 원글 채널, --to-user 만 그 사람 DM). 토큰은 slack-bot.env(SLACK_BOT_TOKEN, SLACK_USER_ID)에서만 읽음, 출력 금지.
# 환경 변수 LRM_CHANNELS 로 표 경로 재정의(기본 ~/.config/lrm-hubs/slack-channels.json). 표·원글 채널을 모르면 DM 으로 되돌리지 않고 종료 코드 2.
# 보낸 메시지 ts·channel 은 slack-sent.jsonl 에 기록(slack_poll.sh 가 스레드 답글·반응 수집에 사용).
# --kind 를 주면 메시지 양식 A(hubs/docs/slack-format.md)를 검사하고, 종류별 색 띠(attachment)에 본문을 담아 보냄.
# --kind 없는 기존 호출은 검사·출력·페이로드 모두 불변. 파일 첨부 호출은 Slack API 한계로 색 띠 없음.
set -eu
. "$(dirname "$0")/lib/slack_off.sh"
lrm_slack_on || { echo "ok skipped=slack-off"; exit 0; }  # Slack 발송 차단(lib/slack_off.sh)
. "$(dirname "$0")/lib/py.sh"  # PY = 3.10 이상 python3 (launchd 짧은 PATH 의 3.9 방지)
# 설정: 파일 메시지 ts 조회(files.info). 파일 공유는 비동기라 바로 안 나올 수 있어 짧게 재시도. 환경 변수는 시험용 재정의
FILE_TS_TRIES="${LRM_FILE_TS_TRIES:-5}" FILE_TS_WAIT="${LRM_FILE_TS_WAIT:-1}"
CARD_ID_RE='^[a-z][a-z0-9]{1,15}-[a-z0-9]{1,12}(\.[0-9]{1,3})*$'  # 작업판 카드 id(예 lrm-q5o.2)
. "$(dirname "$0")/lib/chat.sh"; lrm_chat_route discord_notify.py "$@"  # CHAT=discord 면 여기서 넘김
usage() {
  cat <<'EOF'
사용: slack_notify.sh [--tag 허브] [--title 제목] [--thread TS] [--kind 종류 [--choices N] [--emoji-set 종류]] [--card 카드id] [--no-check] "메시지" [파일경로 …]
      파일을 여러 개 주면 메시지 하나에 묶어 올림. 출력은 'ok file_id=F1,F2'(준 순서). 하나라도 올리지 못하면 아무것도 게시하지 않음
      slack_notify.sh --kind decide --options '1=문구 => 고르면 달라지는 점,2=문구 => …' --recommend N --decision-id D-xxxx [--reversible 쉬움|보통|어려움] [--seq 3/9] $'제목\n배경: …\n용어: …'
      slack_notify.sh --kind todo --todo-id T-xxxx "할 일"
  --tag        관련 허브 태그(기록용)
  --title      기록용 제목(기본: 메시지 첫 줄)
  --thread     해당 ts 메시지의 스레드 답글로 게시(그 글이 올라간 채널에. 채널은 slack-sent.jsonl, 없으면 slack-inbox.jsonl 에서 찾고 둘 다 없으면 종료 코드 2)
  --broadcast  (--thread 전용) 스레드 답글을 DM 목록에도 보이게 함(reply_broadcast). 스레드 답글은 팔로우해야 알림이 오므로,
               사용자가 봐야 하는 글(결정 카드·확인 요청·완료 보고)에만 사용. 진행 보고에는 쓰지 않음
  --mention    (--thread 전용) 답글 알림 글 앞에 사용자를 부름(<@사용자>). 불린 스레드는 Slack 이 팔로우로 잡아 '스레드'·'내 활동'에 새 글이 뜸.
               부르지 않은 답글은 어느 스레드에 달렸는지 사용자가 알 수 없음(11-20). 보고 본문 답글에 쓰고 진행 줄·첨부에는 쓰지 않음
  --update     해당 ts 메시지(이 봇이 보낸 최상위 글)의 본문을 새 본문으로 고쳐 씀(chat.update). 새 글을 만들지 않고 sent 기록도 남기지 않음.
               --thread·파일·--options·--to-user 와 함께 못 씀. 출력 'ok <ts>'. 같은 본문으로 다시 불러도 결과가 같음
  --kind       decide|todo|done|progress|warn|doc. 첫 줄에 종류 이모지가 없으면 붙이고 양식 A 를 검사.
               종류별 색 띠(decide·todo 주황, warn 빨강, progress 파랑, done·doc 초록)에 본문을 담고 첫 줄을 굵게 함(이미 굵으면 그대로)
  --choices    2~4(--kind decide 전용). 메시지 끝에 '👉 답:' 이모지 안내 줄을 붙임(본문에 👉 줄이 있으면 생략)
  --emoji-set  custom(기본, :비서-a: 등)|std(표준 :a: :regional_indicator_c: 등). 안내 줄 이모지 종류
  --options    (--kind decide 전용) 버튼·번호 이모지로 고르는 카드(파일 첨부 시 카드를 먼저 올리고 파일은 그 스레드에 붙임). '번호=문구 => 고르면 달라지는 점' 을 쉼표로 이음(결과 칸 필수). 번호는 1부터 연속 2~4개, 문구 1~80자, 결과 1~100자.
               문구에 :이름:·👉·✅·❌·키캡은 못 씀(답 이모지로 오인). --thread 와 함께 쓰면 작업 스레드 안에 카드가 올라감(버튼으로 답. 스레드 답글의 이모지 반응은 수집 안 됨).
               선택지 줄(:one: 등, 결과 포함)·추천 줄·'👉 답:' 줄·결정 번호 줄을 도구가 붙임. 본문에는 제목·'배경:'·'용어:' 줄만 씀(본문 '👉 답:' 줄은 거부).
               카드 순서: 제목 → 배경 → 선택지(각 결과) → 추천(+본문 '이유:' 줄) → 용어 → 답 줄
  --recommend  (--options 필수) 추천 선택지 번호
  --decision-id (--options 필수) 결정 번호 D-영문·숫자 1~16자. 태그에서 만들지 않음(결정끼리 겹치면 답이 다른 결정에 붙음).
               최근 7일 안에 같은 번호로 보낸 카드가 있으면 stderr 경고(전송은 함)
  --reversible (--options 선택) 되돌리기 난이도 쉬움|보통|어려움
  --tier       (--options 선택) 결정 등급 auto|proceed|block(기본 block). proceed 는 카드를 보내되 추천안으로 먼저 진행(30분 안 다른 답 = 되돌림, '내가 볼게(멈춤)' 버튼 = 답 기다림). auto 는 카드 없이 추천안 진행으로 기록하고 'auto 번호 추천' 출력.
               허용 상한은 hubs/decide_tiers.tsv(되돌리기 값·결정 번호). 넘으면 미전송·종료 코드 2
  --needs-user (--options 선택) 범위·요구 해석이 갈려 사용자가 정해야 하는 카드. 자율주행(board-delegate autopilot) 중에도 자동 진행하지 않음
  --seq        (--options 선택) 순번/전체(예 3/9)
  --todo-id    (--kind todo 전용) 할 일 번호 T-영문·숫자 1~16자. 본문에 답 줄이 없으면 완료 안내 줄을 붙임
  --alive      주제(첫 줄) 아래에 봇 생존 줄('봇: 연결됨 · 마지막 수신 N분 전', bot_alive.py)을 넣음. 정기 점검·진행 메시지용
  --attached   (반복 가능) 같은 보고에서 따로 첨부하는 파일. 본문 경로 검사에서 이 파일의 경로는 첨부된 것으로 봄. 첫 번째 파일 인자도 같음
  --link-to    해당 ts 메시지의 Slack 링크(chat.getPermalink)를 본문 끝에 넣음. 조회 실패하면 링크 없이 전송
  --quote      해당 ts 메시지의 첫 줄 인용 + Slack 정식 링크(chat.getPermalink)를 본문 끝(참고 줄 앞)에 넣음. 링크 조회 실패하면 '원본: 링크 없음'(전송은 함).
               인용은 첫 줄만 40자 이내, 비밀·로컬 경로가 있으면 인용 없이 링크만. 링크가 든 메시지는 unfurl_links=true 로 보내 미리보기가 펼쳐지게 함
  --no-doc     (--kind decide 전용) 근거 문서 없는 결정임을 명시. decide 는 파일 인자·--attached 가 없으면 이게 있어야 보냄
  --to-user    받는 사람 Slack ID. 그 사람과의 DM 에 보냄(기본은 사용자 본인). doc-recipients.json 에 등록된 ID 만 허용.
               --options 결정 카드(--decision-id D-ASK…)는 보낼 수 있고 받는 사람의 버튼 답은 카드를 올린 허브·세션으로 감.
               할 일 카드·스레드·링크 옵션과 함께 못 씀. 보낸 기록에 to_user 로 남김. 문서 페이지(doc_browser.py)의 보내기가 씀
  --from       보낸 곳(스크립트 이름). 주면 자동 알림 하루 1회 판정(alert_dedup.py)을 거침: 같은 (보낸 곳·--tag·--kind·제목·--subject)는 현지 날짜당 1회,
               --state 가 바뀌면 다시 보냄. 막으면 'suppressed' 를 출력하고 종료 코드 0, alert-dedup.jsonl 에 기록. 안 주면 제한 없음.
               --thread·파일 첨부·--to-user·--todo-id 호출은 --from 이 있어도 제한하지 않음(사용자가 요청한 전송)
  --subject    (--from 전용) 같은 제목 안에서 대상을 가르는 값(예 pr-733). 기본은 제목
  --state      (--from 전용) 상태 이름(예 fail|pass). 같은 키에서 상태가 바뀌면 하루 안에도 다시 보냄. 기본은 --kind 값
  --card       작업판 카드 id(예 lrm-q5o.2). slack-sent.jsonl 기록에 "card" 칸으로 남김(답글을 카드에 붙이는 근거). 형식이 틀리면 미전송·종료 코드 2
  --no-check   양식 검사 생략(slack-sent.jsonl 에 unchecked:true 기록)
환경 변수: LRM_BTN_WARN=off 는 '버튼 없음' 경고를 끔(시험용). LRM_FORMAT=warn|strict|off (기본 warn). warn 은 위반해도 전송하고 stderr 경고, strict 는 위반 시 미전송·종료 코드 2
  --kind decide 는 본문 '배경:'·'용어:' 줄(낯선 말이 없으면 '용어: 없음')이 없거나 --options 에 선택지 결과가 없으면 --no-check·LRM_FORMAT 과 무관하게 미전송·종료 코드 2.
  --kind decide 는 결정이 2개 이상이거나 python3 검사가 실패하면 모드와 무관하게 미전송·종료 코드 2(결정 1건 = 메시지 1개). --no-check·off 로 우회하면 로그에 한 줄 남음
예:
  slack_notify.sh "빌드 완료"
  slack_notify.sh --tag ui-hub "결정1 A/B?" report.html
  slack_notify.sh --thread 1730790000.123456 "반영함"
  slack_notify.sh --kind done "알림 시각 통일"
  slack_notify.sh --kind decide --no-doc --choices 3 $'알림 시각 정하기\n배경: 알림 개편 중, 시각이 화면마다 달라 하나로 맞추려 함\n용어: 푸시 — 앱 밖 알림'
  slack_notify.sh --kind decide --no-doc --options '1=오전 9시 => 출근 전에 도착,2=오전 10시 => 업무 시작 뒤에 도착' --recommend 1 --decision-id D-0001 --seq 1/3 $'알림 시각\n배경: 알림 개편 중, 시각이 화면마다 달라 하나로 맞추려 함\n용어: 푸시 — 앱 밖 알림\n이유: 출근 시간대 열람률이 높음'
종료 코드: 0 성공, 1 API 실패, 2 설정·인자·양식 오류
파일 첨부 전송은 files.info 로 메시지 ts 를 조회해 기록함. 끝내 못 얻으면 ts 는 빈 값, "ts_pending":true 를 남기고 stderr 경고(전송은 성공).
본문·참고에 로컬 문서·이미지 경로(.html .png .jpg .gif .mp4 .pdf, 폴더 포함)가 있는데 같은 파일이 첨부로 오지 않거나 첨부가 비밀 파일(.env·키·인증서·~/.ssh 등)이면 미전송·종료 코드 2(--no-check 로도 못 풀림).
판정은 hub_report.py check-text 가 함(환경 변수 LRM_HUB_REPORT 로 경로 재정의). decide 카드(--options) 본문은 전송기와 같은 '- ' 줄 양식으로 정리함(hub_report.bullet_body).
EOF
}
die() { echo "$1" >&2; exit 2; }
CARD="" CARD_SET=0 BROADCAST=0 MENTION=0
ATTACHED=() LINK_TO="" QUOTE="" NO_DOC=0 TO_USER=""
FROM="" SUBJECT="" STATE="" DEDUP_RID=""
TAG="" TITLE="" THREAD="" UPDATE="" KIND="" NOCHECK=0 ALIVE=0CHOICES="" CHOICES_SET=0 EMOJISET=custom
# 번호 카드 인자. 값 검증은 FORM_PY opts 가 함. *_SET 은 빈 값으로 준 경우도 '준 것'으로 보기 위함
TIER=""
NEEDS_USER=0 OPTIONS="" OPT_SET=0 RECOMMEND="" REC_SET=0 REVERSIBLE="" REV_SET=0 DECISION_ID="" DID_SET=0 SEQ="" SEQ_SET=0 TODO_ID="" TID_SET=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --tag) TAG="${2:?--tag 값 필요}"; shift 2 ;;
    --update) UPDATE="${2:?--update 값 필요 — 고칠 메시지 ts}"; shift 2 ;;
    --title) TITLE="${2:?--title 값 필요}"; shift 2 ;;
    --thread) THREAD="${2:?--thread 값 필요}"; shift 2 ;;
    --broadcast) BROADCAST=1; shift ;;
    --mention) MENTION=1; shift ;;
    --kind) [ $# -ge 2 ] || die "--kind 값 필요 — decide|todo|done|progress|warn|doc 중 하나"; KIND="$2"; shift 2 ;;
    --choices) [ $# -ge 2 ] || die "--choices 값 필요 — 2~4 사이 숫자"; CHOICES="$2" CHOICES_SET=1; shift 2 ;;
    --emoji-set) [ $# -ge 2 ] || die "--emoji-set 값 필요 — custom|std 중 하나"; EMOJISET="$2"; shift 2 ;;
    --options) [ $# -ge 2 ] || die "--options 값 필요 — 예 '1=오전 9시,2=오전 10시'"; OPTIONS="$2" OPT_SET=1; shift 2 ;;
    --recommend) [ $# -ge 2 ] || die "--recommend 값 필요 — 선택지 번호"; RECOMMEND="$2" REC_SET=1; shift 2 ;;
    --reversible) [ $# -ge 2 ] || die "--reversible 값 필요 — 쉬움|보통|어려움"; REVERSIBLE="$2" REV_SET=1; shift 2 ;;
    --tier) [ $# -ge 2 ] || die "--tier 값 필요 — auto|proceed|block"; TIER="$2"; shift 2 ;;
    --needs-user) NEEDS_USER=1; shift ;;
    --decision-id) [ $# -ge 2 ] || die "--decision-id 값 필요 — 예 D-0001"; DECISION_ID="$2" DID_SET=1; shift 2 ;;
    --seq) [ $# -ge 2 ] || die "--seq 값 필요 — 예 3/9"; SEQ="$2" SEQ_SET=1; shift 2 ;;
    --todo-id) [ $# -ge 2 ] || die "--todo-id 값 필요 — 예 T-0001"; TODO_ID="$2" TID_SET=1; shift 2 ;;
    --attached) ATTACHED+=("${2:?--attached 값 필요}"); shift 2 ;;
    --link-to) LINK_TO="${2:?--link-to 값 필요}"; shift 2 ;;
    --quote) QUOTE="${2:?--quote 값 필요}"; shift 2 ;;
    --no-doc) NO_DOC=1; shift ;;
    --no-check) NOCHECK=1; shift ;;
    --from) [ $# -ge 2 ] || die "--from 값 필요 — 보낸 스크립트 이름"; FROM="$2"; shift 2 ;;
    --subject) [ $# -ge 2 ] || die "--subject 값 필요 — 예 pr-733"; SUBJECT="$2"; shift 2 ;;
    --state) [ $# -ge 2 ] || die "--state 값 필요 — 예 fail"; STATE="$2"; shift 2 ;;
    --alive) ALIVE=1; shift ;;
    --card) [ $# -ge 2 ] || die "--card 값 필요 — 작업판 카드 id(예 lrm-q5o.2)"; CARD="$2" CARD_SET=1; shift 2 ;;
    --to-user) [ $# -ge 2 ] || die "--to-user 값 필요 — 받는 사람 Slack ID"; TO_USER="$2"; shift 2 ;;
    --) shift; break ;;
    -*) echo "알 수 없는 옵션: $1 — --help 참고" >&2; exit 2 ;;
    *) break ;;
  esac
done
[ $# -ge 1 ] || { usage >&2; exit 2; }
if [ "$CARD_SET" = 1 ]; then printf '%s' "$CARD" | grep -Eq "$CARD_ID_RE" || die "--card 형식 오류: $CARD — 작업판 카드 id(예 lrm-q5o.2)로 지정"; fi
export LRM_CARD="$CARD"
if [ -n "$UPDATE" ]; then
  printf '%s' "$UPDATE" | grep -Eq '^[0-9]{1,12}\.[0-9]{1,9}$' || die "--update 형식 오류 — Slack 메시지 ts(숫자.숫자)"
  [ -z "$THREAD$TO_USER" ] && [ "$OPT_SET" = 0 ] && [ $# -lt 2 ] || die "--update 는 본문만 고침 — --thread·--to-user·--options·파일 인자를 빼고 다시 부르세요"
fi
case "$KIND" in
  ""|decide|todo|done|progress|warn|doc) ;;
  *) die "알 수 없는 --kind: $KIND — decide|todo|done|progress|warn|doc 중 하나로 지정" ;;
esac
case "$EMOJISET" in
  custom|std) ;;
  *) die "알 수 없는 --emoji-set: $EMOJISET — custom|std 중 하나로 지정" ;;
esac
if [ "$CHOICES_SET" = 1 ]; then
  case "$CHOICES" in 2|3|4) ;; *) die "--choices 범위 오류: $CHOICES — 2~4 사이 숫자로 지정" ;; esac
  [ "$KIND" = decide ] || die "--choices 는 --kind decide 와만 사용 — --kind decide 를 함께 지정"
fi
if [ "$OPT_SET$REC_SET$REV_SET$DID_SET$SEQ_SET" != 00000 ]; then
  [ "$KIND" = decide ] || die "--options·--recommend·--reversible·--decision-id·--seq 는 --kind decide 와만 사용 — --kind decide 를 함께 지정"
  [ "$OPT_SET" = 1 ] || die "--recommend·--reversible·--decision-id·--seq 는 --options 와 함께 사용 — --options '1=문구,2=문구' 를 지정"
  [ "$CHOICES_SET" = 0 ] || die "--options 와 --choices 는 함께 쓸 수 없음 — 번호 카드는 --options 만 지정"
  [ "$REC_SET" = 1 ] || die "--recommend 필요 — 선택지 번호 중 하나(예 --recommend 1)"
  [ "$DID_SET" = 1 ] || die "--decision-id 필요 — 예 --decision-id D-0001(태그에서 만들지 않음: 결정끼리 번호가 겹칠 수 있음)"
fi
if [ "$TID_SET" = 1 ] && [ "$KIND" != todo ]; then die "--todo-id 는 --kind todo 와만 사용 — --kind todo 를 함께 지정"; fi
# 폴러·대기 목록은 최상위 메시지의 반응만 읽음. 스레드 답글로 나간 카드는 답할 수 없으므로 미전송
# 결정 버튼 카드(--options)는 스레드 안에서도 버튼으로 답함. 할 일 번호 카드는 반응으로만 답하므로 스레드에 못 올림
if [ -n "$THREAD" ] && [ "$TID_SET" = 1 ]; then die "--thread 는 --todo-id 카드와 함께 쓸 수 없음 — 스레드 답글의 반응은 수집되지 않으므로 --thread 를 빼고 보내세요"; fi
if [ "$BROADCAST" = 1 ] && { [ -z "$THREAD" ] || [ -n "$UPDATE" ]; }; then die "--broadcast 는 --thread 와 함께 새 답글을 보낼 때만 사용 — --thread <스레드 ts> 를 함께 지정"; fi
[ "$BROADCAST" = 1 ] && export LRM_BROADCAST=1
if [ "$MENTION" = 1 ] && { [ -z "$THREAD" ] || [ -n "$UPDATE" ]; }; then die "--mention 은 --thread 와 함께 새 답글을 보낼 때만 사용 — --thread <스레드 ts> 를 함께 지정"; fi
# 결정은 근거 문서 첨부가 계약(hub_report.py 와 같음). 문서 없는 결정만 --no-doc 로 명시
if [ "$NO_DOC" = 1 ] && [ "$KIND" != decide ]; then die "--no-doc 는 --kind decide 와만 사용 — --kind decide 를 함께 지정"; fi
if [ "$KIND" = decide ] && [ "$NO_DOC" = 0 ] && [ $# -lt 2 ] && [ ${#ATTACHED[@]} -eq 0 ]; then
  die "decide 는 문서 첨부 필요 — 파일 경로를 마지막 인자로 주거나 --attached 로 알리고, 문서 없는 결정이면 --no-doc 를 명시(전송 안 함)"
fi
FILES=("${@:2}")
for a in ${FILES[@]+"${FILES[@]}"}; do
  [ "$OPT_SET" = 0 ] && [ ${#FILES[@]} -lt 2 ] || [ -f "$a" ] || die "첨부 파일 없음: $a — 경로 확인 뒤 다시 보내세요(카드도 보내지 않음)"
done
# 본문·참고의 로컬 경로가 첨부와 짝이 맞는지, 첨부가 비밀 파일이 아닌지. 검사 도구가 없거나 실패해도 미전송(닫힌 쪽으로)
HR="${LRM_HUB_REPORT:-$(dirname "$(readlink "$0" || echo "$0")")/hub_report.py}"
[ -f "$HR" ] || die "경로·첨부 검사 도구 없음: hub_report.py — 알림 스크립트와 같은 폴더에 설치 필요"
ATT=(); for a in ${FILES[@]+"${FILES[@]}"}; do ATT+=(--attached "$a"); done
for a in ${ATTACHED[@]+"${ATTACHED[@]}"}; do ATT+=(--attached "$a"); done
if ! CHK="$(printf '%s' "$1" | "$PY" -I "$HR" check-text --kind "$KIND" --hub-dir "$HOME/.config/lrm-hubs" ${ATT[@]+"${ATT[@]}"} 2>&1)"; then die "${CHK#오류: }"; fi
MENTIONS="$CHK"  # 결정 번호 언급 판정(link·warn 줄). 아래 전송 직전에 처리
# 결정 카드 필수 항목(배경·용어·선택지 결과). 경로 검사처럼 우회 불가. 규칙은 decide_card.py 한 곳
if [ "$KIND" = decide ]; then
  DC=(); [ "$OPT_SET" = 0 ] || DC=(--options "$OPTIONS"); [ "$DID_SET" = 0 ] || DC+=(--decision-id "$DECISION_ID")  # 번호 재사용(다른 질문)도 같은 검사에서 거부
  if ! CHK="$(printf '%s' "$1" | "$PY" -I "$HR" check-decide ${DC[@]+"${DC[@]}"} ${ATT[@]+"${ATT[@]}"} 2>&1)"; then die "${CHK#오류: }"; fi
  [ -z "$CHK" ] || echo "$CHK" >&2
fi
LRM_SCRIPT_DIR="$(dirname "$HR")"; export LRM_SCRIPT_DIR  # FORM_PY 가 decide_card 를 찾는 곳
if [ -n "$LINK_TO" ]; then printf '%s' "$LINK_TO" | grep -Eq '^[0-9]{1,12}\.[0-9]{1,9}$' || die "--link-to 형식 오류 — Slack 메시지 ts(숫자.숫자)"; fi
if [ -n "$QUOTE" ]; then printf '%s' "$QUOTE" | grep -Eq '^[0-9]{1,12}\.[0-9]{1,9}$' || die "--quote 형식 오류 — Slack 메시지 ts(숫자.숫자)"; fi
DIR="$HOME/.config/lrm-hubs"
ENV="$DIR/slack-bot.env"
RECIPIENTS="$DIR/doc-recipients.json"
SENT="$DIR/slack-sent.jsonl"
FMTLOG="$DIR/slack-format.log"
[ -f "$ENV" ] || { echo "slack-bot.env 없음 — 사용자 설정 필요" >&2; exit 2; }
. "$ENV"
: "${SLACK_BOT_TOKEN:?}" "${SLACK_USER_ID:?}"
# 다른 사람 DM 은 등록된 받는 사람만. 등록부 없음·미등록·카드/스레드 옵션 혼용은 미전송(닫힌 쪽으로)
if [ -n "$TO_USER" ]; then
  printf '%s' "$TO_USER" | grep -Eq '^[UW][A-Z0-9]{6,20}$' || die "--to-user 형식 오류 — Slack ID(U·W 로 시작, 영문 대문자·숫자)"
  # 팀원 질문 카드(사용자 12-04): --options 결정 카드만 허용, 번호는 D-ASK 로 시작해야 함.
  # 받는 사람의 버튼 답이 승인 기록(D-RDY·D-JST·D-SLK 등)으로 오인되지 않게 번호 머리를 고정. 할 일 카드·스레드·링크는 계속 금지
  if [ "$OPT_SET" = 1 ]; then
    case "$DECISION_ID" in D-ASK*) ;; *) die "--to-user 카드는 --decision-id 가 D-ASK 로 시작해야 함 — 예 D-ASK0001(팀원 답이 승인 기록과 섞이지 않게)" ;; esac
  fi
  [ "$TID_SET$CHOICES_SET" = 00 ] && [ -z "$THREAD$LINK_TO$QUOTE" ] && [ "$ALIVE" != 1 ] || die "--to-user 는 할 일 카드·이모지 선택지·스레드·링크·--alive 옵션과 함께 못 씀 — 일반 글·파일·--options 결정 카드(D-ASK 번호)만"
  "$PY" -I -c 'import sys,json
try: ids={r.get("slack_id") for r in json.load(open(sys.argv[1],encoding="utf-8")).get("recipients",[])}
except (OSError,ValueError,AttributeError): sys.exit(1)
sys.exit(0 if sys.argv[2] in ids else 1)' "$RECIPIENTS" "$TO_USER" || die "--to-user 미등록 — $RECIPIENTS 의 recipients 에 있는 ID 만 허용(파일 없음 포함)"
fi
export LRM_TO_USER="$TO_USER"
API="${SLACK_API_BASE:-https://slack.com/api}"  # SLACK_API_BASE: 시험용 주소 재정의
MSG="$1"
# 결정 카드 본문은 전송기와 같은 줄 양식(제목 + '- ' 배경). 직접 호출도 같은 모양으로 나가게 함
if [ "$OPT_SET" = 1 ]; then MSG="$(printf '%s' "$MSG" | "$PY" -I "$HR" bullet-body)" || die "카드 본문 정리 실패(전송 안 함) — hub_report.py 확인"; fi
# 생존 줄은 주제 아래에 둠(첫 줄 40자 검사·알림 미리보기는 주제 그대로). 조회 실패는 전송에 영향 없음
if [ "$ALIVE" = 1 ]; then
  ALIVE_LINE="$("$PY" "${LRM_BOT_ALIVE:-$(dirname "$(readlink "$0" || echo "$0")")/bot_alive.py}" 2>/dev/null || true)"
  if [ -n "$ALIVE_LINE" ]; then
    case "$MSG" in
      *$'\n'*) MSG="${MSG%%$'\n'*}"$'\n'"$ALIVE_LINE"$'\n'"${MSG#*$'\n'}" ;;
      *) MSG="$MSG"$'\n'"$ALIVE_LINE" ;;
    esac
  fi
fi

# --kind 종류 이모지. 첫 줄에 6종 중 하나(유니코드·치환 이름 모두)가 있으면 붙이지 않음. 붙인 이모지는 아래 치환표를 그대로 탐
kind_glyph() {
  case "$1" in
    decide) echo '🙋' ;; todo) echo '🛠️' ;; done) echo '✅' ;;
    progress) echo '🔄' ;; warn) echo '⚠️' ;; doc) echo '📄' ;;
  esac
}
has_kind_emoji() {
  local first="${1%%$'\n'*}" t
  for t in 🙋 🛠 ✅ 🔄 ⚠ 📄 :비서-선택해주세요: :raising_hand: :hammer_and_wrench: :비서-추천대로: :white_check_mark: \
    :비서-진행중: :arrows_counterclockwise: :비서-긴급: :warning: :비서-공유합니다: :page_facing_up:; do
    case "$first" in *"$t"*) return 0 ;; esac
  done
  return 1
}
if [ -n "$KIND" ] && ! has_kind_emoji "$MSG"; then MSG="$(kind_glyph "$KIND") $MSG"; fi

# todo 카드의 반응 표는 표준 이름(white_check_mark·x)만 읽음. 본문 ✅·❌ 를 강비서 이름으로 바꾸면 사용자가 누른 반응이 완료·보류로 안 읽히므로 표준 이름으로 둠
OK_NAME=':비서-추천대로:' NO_NAME=':비서-보류:'
if [ "$KIND" = todo ]; then OK_NAME=':white_check_mark:' NO_NAME=':x:'; fi

# 기본 이모지 → 워크스페이스 강비서 이모지
# 줄머리(공백·'•' 불릿 뒤 포함) ✅ 는 완료 표시라 :white_check_mark:, 줄 중간 ✅ 는 반응 선택지라 :비서-추천대로:(todo 는 위 OK_NAME).
# 기존 호출자 불변 원칙의 명시적 예외: --kind 없는 호출에도 줄머리 ✅ 규칙을 적용함
MSG="$(printf '%s' "$MSG" | sed -e 's/🅰️/:비서-a:/g' -e 's/🅱️/:비서-b:/g' -e 's/^\([[:blank:]]*\)✅/\1:white_check_mark:/' -e 's/^\([[:blank:]]*• *\)✅/\1:white_check_mark:/' -e "s/✅/$OK_NAME/g" -e "s/❌/$NO_NAME/g" -e 's/🙋/:비서-선택해주세요:/g' -e 's/📄/:비서-공유합니다:/g' -e 's/🔄/:비서-진행중:/g' -e 's/⚠️/:비서-긴급:/g')"
# 🅲·🅳 는 변형 선택자(VS16) 유무 둘 다 처리. 대응 이모지(:비서-c:·:비서-d:) 존재 미확인이라 --kind 지정 시에만 치환, 기존 호출은 원문 유지
if [ -n "$KIND" ]; then
  MSG="$(printf '%s' "$MSG" | sed -e 's/🅲️/:비서-c:/g' -e 's/🅲/:비서-c:/g' -e 's/🅳️/:비서-d:/g' -e 's/🅳/:비서-d:/g')"
fi

# 양식 A 검사·안내 줄 부착용 파이썬. 모든 정규식은 여기에만 둠. 구간 제거는 길이를 유지해 줄 위치를 보존함
#   check  <종류> <안내줄부착예정 0|1>: "수준<TAB>코드<TAB>메시지" 줄 출력. reject 는 위반(strict 에서 거부), warn 은 경고만, hard 는 모드와 무관하게 거부(decide 다중 결정)
#   attach <안내줄>: 본문에 '👉 답:' 줄이 없으면 마지막 '참고:' 줄 앞(없으면 맨 끝)에 안내 줄을 끼워 출력
#   opts <추천> <되돌리기> <결정번호> <순번> <할일번호>: 표준입력(--options 값)과 함께 검증해 기록용 JSON 출력. 각 인자는 '=값'(줌)|''(안 줌). 틀리면 종료 코드 2
#   card <JSON>: 번호 카드·할 일 줄을 붙여 출력. 본문 '👉 답:' 줄과 --options 가 겹치면 종료 코드 2
#   payload <종류> <채널> <스레드>: 표준입력 본문으로 chat.postMessage JSON 출력(종류가 색 표에 있으면 색 띠)
#   dup <sent 파일> <결정번호>: 최근 7일 안에 같은 결정 번호로 보낸 기록이 있으면 stderr 경고(종료 코드 항상 0)
# 검사 제외 구간: 코드 블록·인라인 코드·URL, 마지막 '참고:' 줄 이후(티켓·커밋 번호 허용, 첫 줄 제외). 결정 개수는 예외로 '참고:' 줄 자체만 빼고 그 뒤도 셈
read -r -d '' FORM_PY <<'PYEOF' || true
import json, os, re, sys, time, unicodedata
sys.path.insert(0, os.environ.get("LRM_SCRIPT_DIR", ""))
import decide_card
import board_cards  # 제목 기준·번호 판정식은 board_cards 한 곳(board_slack 과 공유). 설치본 decide_card 는 복사본이라 여기 두지 않음

RX = {
    "fence": re.compile(r"```.*?```", re.S),
    "inline": re.compile(r"`[^`\n]*`"),
    "url": re.compile(r"https?://\S+"),
    "ref": re.compile(r"^[ \t]*(?:[•\-*][ \t]*)?참고[ \t]*:", re.M),
    "code": re.compile(r"(?<!\w):[\w+\-]{1,40}:(?!\w)"),
    "ticket": board_cards.TICKET_RX,
    "hex": board_cards.HEX_RX,
    "bold": re.compile(r"(?<![\w*])\*(?!\s)[^*\n]+?(?<!\s)\*(?![0-9A-Za-z_*])"),
    "answer": re.compile(r"^[ \t]*(?:👉|:point_right:)[ \t]*답[ \t]*:", re.M),
    # 결정 제목 줄 판정(규칙 고정). 줄머리 접두 = 인용 >·불릿 •-*·· 반복(굵게 * 포함)·머리글 #·대괄호 [. 번호 = ①-⑳·1.·1)·(1)·1️⃣·1번
    #   head_a: 접두 뒤 '결정' + [-#]? + 번호(①-⑳ 또는 1~2자리 숫자 + 선택 '번', 뒤가 [).:\]*]·공백·줄 끝). '결정 2026-11-01' 같은 날짜·수량은 제외
    #   head_b: 번호 머리 바로 뒤의 '결정'. 줄 중간의 번호 뒤 '결정'은 선택지 문구('② 결정 변경')라 세지 않음
    #   mid_a : 줄 중간 '결정 N' — 앞이 글자가 아니고 뒤가 [).:*] 일 때만. 확실하지 않은 신호라 거부 없이 경고만
    #   접두의 '*' 는 반복 한 곳에서만 먹음(굵게 '**' 도 포함). 뒤에 '\**' 를 또 두면 겹쳐 시간이 제곱으로 늘어남
    "head_a": re.compile(r"^[ \t]*(?:(?:>|[•\-*·#\[])[ \t]*)*결정[ \t]*[-#]?[ \t]*(?P<n>[①-⑳]|\d{1,2}(?![0-9]))(?:번)?(?=[).:*\]\s]|$)", re.M),
    "head_b": re.compile(r"^[ \t]*(?:(?:>|[•\-*·])[ \t]*)*(?P<n>[①-⑳]|\d{1,2}(?:[.)]|번)|\(\d{1,2}\)|\d{1,2}\uFE0F?\u20E3)[ \t]*\**[ \t]*결정", re.M),
    "mid_a": re.compile(r"(?<![0-9A-Za-z_가-힣])결정[ \t]*[-#]?[ \t]*(?P<n>[①-⑳]|\d{1,2}(?![0-9])(?=[).:*]))"),
    # 선택지 문구에 있으면 답 이모지·답 줄로 오인되는 것: :이름:·👉·✅·❌·키캡 숫자
    "opt_fake": re.compile(r"(?<!\w):[\w+\-]{1,40}:(?!\w)|👉|✅|❌|[0-9#*]️?⃣"),
    "decision_id": re.compile(r"D-[0-9A-Za-z]{1,16}", re.A),
    "todo_id": re.compile(r"T-[0-9A-Za-z]{1,16}", re.A),
    "seq": re.compile(r"([0-9]{1,3})/([0-9]{1,3})", re.A),
    "opt_line": re.compile(r"^[ \t]*(?::(?:one|two|three|four):|[1-4]️?⃣)", re.M),
}
# --kind 별 색 띠. 색 값은 여기에만 둠(bash 3.2 는 연관 배열이 없어 파이썬 dict 사용)
KIND_COLOR = {
    "decide": "#F2994A", "todo": "#F2994A",
    "warn": "#EB5757",
    "progress": "#2F80ED",
    "done": "#27AE60", "doc": "#27AE60",
}
# 번호 카드 이모지. 이름은 slack_poll.sh 의 PICK_EMOJI 와 같아야 함
OPT_EMOJI = {1: ":one:", 2: ":two:", 3: ":three:", 4: ":four:"}
OPT_TEXT_MAX = 80
DUP_DAYS = 7  # 같은 결정 번호 재사용을 경고하는 기간
REVERSIBLE = ("쉬움", "보통", "어려움")
# 줄을 새로 만들거나 글 방향을 뒤집어 가짜 선택지·답 줄처럼 보이게 하는 문자. 깨진 UTF-8 이 바뀐 U+FFFD 도 거부
BAD_CATS = ("Cc", "Cs", "Co", "Cn", "Zl", "Zp")
BAD_CHARS = frozenset("‪‫‬‭‮⁦⁧⁨⁩‎‏؜�")
TODO_GUIDE = "👉 답: 끝나면 :white_check_mark: (또는 :hammer_and_wrench:) · 보류는 :x:"

def num_key(token):
    """번호 표기 → 정수. ①→1, '2.'·'(2)'·'2번'·키캡 → 2"""
    if token and "①" <= token[0] <= "⑳":
        return ord(token[0]) - ord("①") + 1
    digits = re.search(r"\d+", token)
    return int(digits.group(0)) if digits else None

def scrub(msg):
    for key in ("fence", "inline", "url"):
        msg = RX[key].sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), msg)
    return msg

def count_decisions(scan):
    """(확실한 결정 수, 줄 중간에서만 보인 다른 번호 수). 수 = max(답 줄 수, 줄머리 결정 번호 종류 수)
    '참고:' 줄 이후는 답 줄만 세고, 표(| 시작) 줄은 번호 판정에서 제외. 같은 번호의 반복 참조는 1개"""
    pos = ref_start(scan)
    body = scan if pos is None else scan[:pos]
    heads, mids = set(), set()
    for ln in body.split("\n"):
        if ln.lstrip().startswith("|"):
            continue
        m = RX["head_a"].match(ln) or RX["head_b"].match(ln)
        if m:
            heads.add(num_key(m.group("n")))
        for x in RX["mid_a"].finditer(ln, m.end() if m else 0):
            mids.add(num_key(x.group("n")))
    return max(len(RX["answer"].findall(scan)), len(heads)), len((heads | mids) - heads)

def ref_start(scan):
    """마지막 '참고:' 줄의 시작 위치. 첫 줄은 주제라 제외, 없으면 None"""
    pos = [m.start() for m in RX["ref"].finditer(scan) if m.start() > 0]
    return pos[-1] if pos else None

def check_form(msg, kind, guided):
    out = []
    msg = unicodedata.normalize("NFC", msg)
    head_len = board_cards.title_len(msg)  # 세는 방식·상한은 board_cards 한 곳(board_slack 도 공유)
    if head_len > board_cards.TITLE_MAX:
        out.append(("reject", "title-len", "첫 줄이 %d자(최대 %d) — 주제를 짧게 줄이고 세부는 '• 무엇:' 줄로 옮기세요" % (head_len, board_cards.TITLE_MAX)))
    scan = scrub(msg)
    pos = ref_start(scan)
    body = scan if pos is None else scan[:pos]
    for key, label in (("ticket", "티켓 번호"), ("hex", "커밋 번호로 보이는 값")):
        hits = list(dict.fromkeys(x.group(0) for x in RX[key].finditer(body)))
        if hits:
            out.append(("reject", key, "본문에 %s %s — 맨 아래 '참고:' 줄로 옮기세요" % (label, ", ".join(hits[:3]))))
    if kind in ("decide", "todo") and not guided and not RX["answer"].search(body):
        out.append(("reject", "no-answer", "결정·할 일인데 '👉 답:' 줄이 없음 — '👉 답: …' 줄을 쓰거나 --kind decide --choices N 으로 안내 줄을 붙이세요"))
    if kind == "decide":
        count, extra = count_decisions(scan)
        if count > 1:
            out.append(("hard", "multi", "결정이 %d개임(전송 안 함) — 1건씩 따로 보내세요. 예: --kind decide 로 '결정 1 주제'와 '결정 2 주제'를 각각 한 번씩 호출" % count))
        elif extra > 0:
            out.append(("warn", "mid-decide", "줄 중간에 다른 번호의 '결정 N' 이 있음 — 결정이 2건 이상이면 1건씩 따로 보내세요(참조라면 무시)"))
    # 첫 줄(제목)은 도구가 굵게 하므로 세지 않음
    n = len(RX["bold"].findall(scan.split("\n", 1)[1] if "\n" in scan else ""))
    if n > 1:
        out.append(("warn", "bold", "굵게가 %d곳 — 메시지당 1곳으로 줄이세요" % n))
    # 줄 가독성(' / ' 이은 줄 거부, 가운뎃점 나열 경고)은 board_cards 한 곳. 제목·표·답 줄은 그쪽에서 제외
    gaps = board_cards.text_gaps(msg, skip_first=True)
    for level, code, tag in (("reject", "line", "hard"), ("warn", "line-dot", "warn")):
        hit = [g for g in gaps if g[2] == level]
        if hit:
            out.append((tag, code, board_cards.gap_message(hit, msg)))
    return out

def move_ref_text(msg):
    """본문의 티켓·커밋 번호를 쉬운 말로 바꾸고 맨 아래 '참고:' 줄로 이동. (새 글, 옮긴 번호 목록).
    치환·참고 줄 조립은 board_slack.move_refs 한 곳. 이미 '참고:' 줄이 있으면 새 줄 없이 그 줄 끝에 합침"""
    import board_slack
    scan = scrub(msg)
    pos = ref_start(scan)
    head, tail = (msg, "") if pos is None else (msg[:pos], msg[pos:])
    # move_refs 는 줄 단위라 여러 줄 코드 블록을 못 알아봄 → 블록을 한 줄 표식으로 가렸다 되돌림
    fences = []
    def mask(m):
        fences.append(m.group(0))
        return "\x01%d\x01" % (len(fences) - 1)
    lines = RX["fence"].sub(mask, head.rstrip("\n")).split("\n")
    moved = board_slack.move_refs(lines)
    if len(moved) == len(lines):
        return msg, []
    body, ref_line = moved[:-1], moved[-1]
    body = [re.sub("\x01(\\d+)\x01", lambda m: fences[int(m.group(1))], ln) for ln in body]
    labeled = ref_line[len(board_slack.REF_HEAD):].strip().split(board_slack.REF_SEP)
    items = [x.split(" = ")[-1] for x in labeled]
    if not tail:
        return "\n".join(body) + "\n\n" + ref_line, items
    fresh = [lab for lab, raw in zip(labeled, items) if raw not in tail]  # 참고 줄에 이미 있는 번호는 다시 안 적음
    first, nl, rest = tail.partition("\n")
    if fresh:
        first = first.rstrip() + ("" if first.rstrip().endswith(":") else " ·") + " " + board_slack.REF_SEP.join(fresh)
    return "\n".join(body) + head[len(head.rstrip("\n")):] + first + nl + rest, items

def attach_guide(msg, guide):
    scan = scrub(msg)
    pos = ref_start(scan)
    if RX["answer"].search(scan if pos is None else scan[:pos]):
        return msg
    if pos is None:
        return msg.rstrip("\n") + "\n\n" + guide
    return msg[:pos].rstrip("\n") + "\n\n" + guide + "\n\n" + msg[pos:].lstrip("\n")

def bold_title(msg):
    """첫 줄을 *굵게*. 첫 줄에 '*' 가 이미 있으면 중복·깨짐을 막으려 그대로 둠"""
    first, sep, rest = msg.partition("\n")
    if "*" in first or not first.strip():
        return msg
    return "*" + first.strip() + "*" + sep + rest

SECTION_MAX = 3000  # Block Kit section text 상한
BUTTON_TEXT_MAX = 75  # 버튼 글자 상한

def buttons(spec):
    """번호 카드 → actions 블록. 추천은 primary, 끝에 '직접 입력'. value 는 '결정번호|번호'(slack_socket.py 가 해석)"""
    did, rec = spec["decision_id"], spec["recommended"]
    els = []
    for n in sorted(int(k) for k in spec["options"]):
        text = "%d. %s" % (n, spec["options"][str(n)])
        b = {"type": "button", "action_id": "pick_%d" % n, "value": "%s|%d" % (did, n),
             "text": {"type": "plain_text", "text": text[:BUTTON_TEXT_MAX], "emoji": True}}
        if n == rec:
            b["style"] = "primary"
        els.append(b)
    els.append({"type": "button", "action_id": "custom", "value": "%s|custom" % did,
                "text": {"type": "plain_text", "text": "직접 입력", "emoji": True}})
    if spec.get("hold"):  # proceed 카드: 먼저 진행을 멈추고 사람 답을 기다리게 함(slack_socket.py 가 답으로 치지 않음)
        els.append({"type": "button", "action_id": "hold", "value": "%s|hold" % did, "style": "danger",
                    "text": {"type": "plain_text", "text": "내가 볼게(멈춤)", "emoji": True}})
    return {"type": "actions", "block_id": "lrm_decide:%s" % did, "elements": els}

def revert_rows():
    """결정 등급 묶음 보고(decide_tier.py digest)가 환경으로 넘긴 되돌리기 줄. 없거나 틀리면 빈 목록"""
    try:
        rows = json.loads(os.environ.get("LRM_REVERT_ROWS") or "[]")
    except ValueError:
        return []
    return [r for r in rows if isinstance(r, dict) and RX["decision_id"].fullmatch(str(r.get("decision_id") or ""))
            and isinstance(r.get("options"), dict) and r["options"]][:REVERT_MAX]

REVERT_MAX = 20  # Slack 메시지 블록 50개 상한 안

def revert_block(row):
    """묶음 보고 한 줄의 되돌리기 버튼. block_id·value 는 결정 카드 버튼과 같은 꼴이라 slack_socket.py 가 평소 답으로 처리"""
    did = row["decision_id"]
    els = [{"type": "button", "action_id": "pick_%s" % n, "value": "%s|%s" % (did, n),
            "text": {"type": "plain_text", "text": ("되돌리기 %s. %s · %s" % (n, t, row.get("line", "")))[:BUTTON_TEXT_MAX], "emoji": True}}
           for n, t in sorted(row["options"].items())]
    return {"type": "actions", "block_id": "lrm_decide:%s" % did, "elements": els}

def build_payload(msg, kind, channel, thread, card="", unfurl="", broadcast="", mention=""):
    """chat.postMessage 본문 JSON. kind 가 색 표에 있으면 attachment 색 띠에 본문을 담고, 알림 미리보기용 text 에는 제목만 둠.
    번호 카드(card 에 options)면 색 띠 안을 section + 버튼 블록으로 바꿈. 이모지 답 줄은 버튼이 안 될 때를 위해 남김"""
    body = {"channel": channel, "text": msg}
    if unfurl == "1":  # 정식 링크가 든 메시지만 미리보기를 펼침
        body["unfurl_links"] = True
        body["unfurl_media"] = True
    spec = json.loads(card) if card else {}
    if kind in KIND_COLOR:
        title = msg.split("\n", 1)[0].replace("*", "").strip()
        body["text"] = title
        att = {"color": KIND_COLOR[kind], "text": bold_title(msg), "fallback": title, "mrkdwn_in": ["text"]}
        if "options" in spec:
            att = {"color": KIND_COLOR[kind], "fallback": title, "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": bold_title(msg)[:SECTION_MAX]}}, buttons(spec)]}
        rows = revert_rows()
        if rows and "options" not in spec:
            att = {"color": KIND_COLOR[kind], "fallback": title, "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": bold_title(msg)[:SECTION_MAX]}}] + [revert_block(r) for r in rows]}
        body["attachments"] = [att]
    if thread:
        body["thread_ts"] = thread
        if broadcast == "1":  # 스레드 답글은 팔로우해야 알림이 옴. DM 목록에도 보이게
            body["reply_broadcast"] = True
        if mention:  # 색 띠 안에서 부르면 알림이 안 가므로 알림 글(text)에 둠
            body["text"] = "<@%s> %s" % (mention, body["text"])
    return json.dumps(body)

def given(arg):
    """bash 가 '=값'(줌) 또는 ''(안 줌)으로 넘긴 인자. 안 줬으면 None"""
    return arg[1:] if arg.startswith("=") else None

def parse_card(raw, rec, rev, did, seq, tid):
    """번호 카드·할 일 번호 인자를 검증해 보낸 기록에 더할 dict 반환. 틀리면 ValueError(원인 — 조치)"""
    rec, rev, did, seq, tid = map(given, (rec, rev, did, seq, tid))
    if tid is not None:
        if not RX["todo_id"].fullmatch(tid):
            raise ValueError("--todo-id 형식 오류: T-영문·숫자 1~16자 — 예 T-0001")
        return {"todo_id": tid}
    opts, outcomes = {}, {}
    for n, text, result in decide_card.options(raw):  # 분리 규칙은 decide_card 한 곳
        if n in opts:
            raise ValueError("--options 번호 중복: %s — 번호마다 한 번씩만 쓰세요" % n)
        if any(unicodedata.category(c) in BAD_CATS or c in BAD_CHARS for c in text):
            raise ValueError("--options 문구에 줄바꿈·제어 문자가 있음(%s번) — 한 줄 문구로 쓰세요" % n)
        if RX["opt_fake"].search(text):
            raise ValueError("--options 문구에 이모지 이름(:이름:)·👉·✅·❌·키캡이 있음(%s번) — 답 이모지·답 줄로 오인되므로 글자로만 쓰세요" % n)
        if not text:
            raise ValueError("--options 문구 없음(%s번) — 번호마다 문구를 쓰세요" % n)
        if len(text) > OPT_TEXT_MAX:
            raise ValueError("--options 문구가 %d자(%s번, 최대 %d) — 줄이세요" % (len(text), n, OPT_TEXT_MAX))
        opts[n] = text
        if result:
            outcomes[n] = result
    if not 2 <= len(opts) <= 4 or set(opts) != {str(i) for i in range(1, len(opts) + 1)}:
        raise ValueError("--options 범위 오류: 번호는 1부터 빠짐없이 2~4개 — 예 '1=가,2=나,3=다'")
    if rec not in opts:
        raise ValueError("--recommend 범위 오류: %s — 선택지 번호(1~%d) 중 하나로 지정" % (rec, len(opts)))
    if not RX["decision_id"].fullmatch(did or ""):
        raise ValueError("--decision-id 형식 오류: D-영문·숫자 1~16자 — 예 D-0001")
    out = {"decision_id": did, "options": opts, "recommended": int(rec)}
    if outcomes:
        out["outcomes"] = outcomes
    if rev is not None:
        if rev not in REVERSIBLE:
            raise ValueError("--reversible 값 오류: %s — 쉬움|보통|어려움 중 하나" % rev)
        out["reversible"] = rev
    if seq is not None:
        m = RX["seq"].fullmatch(seq)
        if not m or not 1 <= int(m.group(1)) <= int(m.group(2)):
            raise ValueError("--seq 형식 오류: 순번/전체(1 ≤ 순번 ≤ 전체 ≤ 999) — 예 3/9")
        out["seq"] = seq
    return out

THREAD_ANSWER = "👉 답: 아래 버튼으로 고르기"

def build_card(msg, spec, threaded=False):
    """검사를 마친 본문에 카드 줄을 붙여 (본문, 경고 목록) 반환. 카드의 답 줄은 1개여야 해서 본문 답 줄은 ValueError.
    선택지·추천·답 줄은 마지막 '참고:' 줄 앞(없으면 끝). 번호 줄은 메시지 맨 끝 = 참고 블록 끝('참고:' 줄 뒤에 다른 줄이 더 있어도 그 뒤. 없으면 '참고:' 줄을 새로 만듦)"""
    terms, why = "", ""
    if "options" in spec:  # 용어·이유 줄은 추천 줄 뒤로 옮김(배경 → 선택지 → 추천 → 용어 순)
        msg, terms, why = decide_card.take_lines(msg)
    scan = scrub(msg)
    pos = ref_start(scan)
    has_answer = RX["answer"].search(scan)
    warns, block = [], []
    if "options" in spec:
        if has_answer:
            raise ValueError("거부: --options 카드 본문에 '👉 답:' 줄이 있음(전송 안 함) — 답 줄은 도구가 만듦. 본문에는 제목과 배경만 쓰세요")
        if RX["opt_line"].search(scan if pos is None else scan[:pos]):
            warns.append("경고: 본문 줄 머리에 선택지 이모지(:one: 등)가 있음 — --options 가 선택지 줄을 만들므로 본문에는 배경만 쓰세요")
        nums = sorted(int(k) for k in spec["options"])
        outcomes = spec.get("outcomes", {})
        for n in nums:
            block.append("%s %s" % (OPT_EMOJI[n], spec["options"][str(n)]))
            if str(n) in outcomes:
                block.append("    ↳ 고르면: %s" % outcomes[str(n)])
        rec = ":star: 추천: %s" % OPT_EMOJI[spec["recommended"]]
        block.append(rec + (" · 이유: %s" % why if why else "") + (" · 되돌리기: %s" % spec["reversible"] if "reversible" in spec else ""))
        if terms:
            block.append(terms)
        # 스레드 답글의 이모지 반응은 수집되지 않음. 스레드 안 카드는 버튼으로만 답하게 안내
        block.append(THREAD_ANSWER if threaded else "👉 답: %s 중 하나 · :white_check_mark: 추천대로 · :x: 보류" % " ".join(OPT_EMOJI[n] for n in nums))
        ref = "결정 %s" % spec["decision_id"] + (" · %s" % spec["seq"] if "seq" in spec else "")
    else:
        if not has_answer:
            block = [TODO_GUIDE]
        ref = "할 일 %s" % spec["todo_id"]
    out = msg
    if block:
        guide = "\n".join(block)
        out = msg.rstrip("\n") + "\n\n" + guide if pos is None else msg[:pos].rstrip("\n") + "\n\n" + guide + "\n\n" + msg[pos:].lstrip("\n")
    out = out.rstrip("\n") + ("\n\n참고: " + ref if pos is None else "\n" + ref)
    if "options" in spec and len(out) + 2 > SECTION_MAX:  # 넘으면 블록이 잘려 답 줄·참고가 사라지므로 미전송(+2 = 제목 굵게 표식)
        raise ValueError("카드 본문이 %d자(최대 %d, 전송 안 함) — 배경·용어·선택지 결과를 줄이세요" % (len(out), SECTION_MAX))
    return out, warns

def recent_dup(path, did):
    """최근 DUP_DAYS 일 안에 같은 결정 번호로 보낸 기록 수. 파일이 없거나 깨진 줄은 무시"""
    since, n = time.time() - DUP_DAYS * 86400, 0
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                at = r.get("at") if isinstance(r, dict) else None
                if r.get("decision_id") == did and isinstance(at, (int, float)) and not isinstance(at, bool) and at >= since:
                    n += 1
    except OSError:
        pass
    return n

data = sys.stdin.buffer.read().decode("utf-8", "replace")
if sys.argv[1] == "dup":
    if recent_dup(sys.argv[2], sys.argv[3]):
        sys.stderr.buffer.write(("경고: --decision-id %s 로 최근 %d일 안에 보낸 카드가 있음(전송함) — 메인 전달문 '결정 %s = …' 이 어느 카드의 답인지 구분되지 않으니 번호를 새로 정하세요\n" % (sys.argv[3], DUP_DAYS, sys.argv[3])).encode("utf-8"))
elif sys.argv[1] == "refs":
    out, items = move_ref_text(data)
    if items:
        sys.stderr.buffer.write(("참고 줄로 옮김: %s\n" % ", ".join(items)).encode("utf-8"))
    sys.stdout.buffer.write(out.encode("utf-8"))
elif sys.argv[1] == "check":
    for lvl, code, text in check_form(data, sys.argv[2], sys.argv[3] == "1"):
        sys.stdout.buffer.write(("%s\t%s\t%s\n" % (lvl, code, text)).encode("utf-8"))
elif sys.argv[1] == "payload":
    sys.stdout.buffer.write(build_payload(data, *sys.argv[2:9]).encode("utf-8"))
elif sys.argv[1] in ("opts", "card"):
    try:
        if sys.argv[1] == "opts":
            out, warns = json.dumps(parse_card(data, *sys.argv[2:7]), ensure_ascii=False), []
        else:
            out, warns = build_card(data, json.loads(sys.argv[2]), bool(sys.argv[3:] and sys.argv[3]))
    except ValueError as e:
        sys.stderr.buffer.write(("%s\n" % e).encode("utf-8"))
        sys.exit(2)
    sys.stderr.buffer.write("".join(w + "\n" for w in warns).encode("utf-8"))
    sys.stdout.buffer.write(out.encode("utf-8"))
else:
    sys.stdout.buffer.write(attach_guide(data, sys.argv[2]).encode("utf-8"))
PYEOF
check_form() { printf '%s' "$1" | "$PY" -c "$FORM_PY" check "$2" "$3"; }
attach_guide() { printf '%s' "$1" | "$PY" -c "$FORM_PY" attach "$2"; }
setv() { if [ "$1" = 1 ]; then printf '=%s' "$2"; fi; }  # opts 인자: 준 값은 '=값', 안 준 값은 ''

# 번호 카드·할 일 번호 검증. 틀리거나 검사가 실패하면 모드·우회와 무관하게 미전송(카드 줄 없이 보내면 답을 해석할 수 없음)
CARD_JSON=""
if [ "$OPT_SET" = 1 ] || [ "$TID_SET" = 1 ]; then
  CARD_JSON="$(printf '%s' "$OPTIONS" | "$PY" -c "$FORM_PY" opts "$(setv "$REC_SET" "$RECOMMEND")" "$(setv "$REV_SET" "$REVERSIBLE")" \
    "$(setv "$DID_SET" "$DECISION_ID")" "$(setv "$SEQ_SET" "$SEQ")" "$(setv "$TID_SET" "$TODO_ID")")" \
    || { rc=$?; [ "$rc" = 2 ] || echo "카드 인자 검사 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내세요" >&2; exit 2; }
fi
# 버튼은 --options 카드에만 붙음. --options 없는 결정 카드는 이모지 반응뿐이라 사용자가 스레드에 글로 답하게 됨
if [ "$KIND" = decide ] && [ "$OPT_SET" = 0 ] && [ "${LRM_BTN_WARN:-on}" != off ]; then
  echo "경고: 선택지 버튼 없음(전송함) — --options '1=문구,2=문구' --recommend N --decision-id D-xxxx 로 보내야 버튼이 붙음(지금은 이모지 반응·스레드 글로만 답 가능)" >&2
fi
# 같은 결정 번호 재사용은 경고만(재전송일 수 있음). 검사 실패·기록 없음은 전송에 영향 없음
if [ "$OPT_SET" = 1 ]; then "$PY" -c "$FORM_PY" dup "$SENT" "$DECISION_ID" < /dev/null || true; fi
GUIDED=0  # 답 줄을 도구가 붙이면 no-answer 검사 생략
if [ "$CHOICES_SET" = 1 ] || [ -n "$CARD_JSON" ]; then GUIDED=1; fi

# 결정 메시지 끝의 이모지 답 안내 줄. --choices N 만큼 A.. 나열, 추천대로·보류는 항상 붙임. 이름은 slack_poll.sh 반응표와 일치해야 함
guide_line() {
  local a b c d ok no g
  if [ "$EMOJISET" = std ]; then
    a=:a: b=:b: c=:regional_indicator_c: d=:regional_indicator_d: ok=:white_check_mark: no=:x:
  else
    a=:비서-a: b=:비서-b: c=:비서-c: d=:비서-d: ok=:비서-추천대로: no=:비서-보류:
  fi
  g="👉 답: $a A · $b B"
  if [ "$CHOICES" -ge 3 ]; then g="$g · $c C"; fi
  if [ "$CHOICES" -ge 4 ]; then g="$g · $d D"; fi
  printf '%s' "$g · $ok 추천대로 · $no 보류"
}

# 집계 로그 1줄(시각, 종류, 위반 코드 또는 ok, 모드, 태그). 본문·제목은 기록하지 않음. 쓰기 실패는 전송에 영향 없음
log_format() {
  local tag="${TAG:--}"; tag="${tag//[$'\t\r\n']/ }"; tag="$(printf '%s' "$tag" | LC_ALL=C tr -d '\000-\010\013-\037\177')"; tag="${tag:0:40}"
  ( umask 077; printf '%s\t%s\t%s\t%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$1" "$2" "$3" "$tag" >> "$FMTLOG" ) 2>/dev/null || true
  chmod 600 "$FMTLOG" 2>/dev/null || true
}

if [ -n "$KIND" ] && [ "$NOCHECK" = 0 ]; then
  MODE="${LRM_FORMAT:-warn}"
  case "$MODE" in warn|strict|off) ;; *) die "LRM_FORMAT 값 오류: $MODE — warn|strict|off 중 하나로 지정" ;; esac
  if [ "$MODE" != off ]; then
    FORM_N=0 HARD_N=0 FORM_CODES="" FORM_OUT="" HARD_TXT=""
    # 본문 번호는 거부하지 않고 '참고:' 줄로 옮긴 글을 검사·전송. 실패하면 원문 그대로 검사(번호 위반은 기존대로 보고)
    if MOVED="$(printf '%s' "$MSG" | "$PY" -c "$FORM_PY" refs)"; then MSG="$MOVED"; else echo "참고 줄 이동 실패 — 원문 그대로 검사" >&2; fi
    if ! FORM_OUT="$(check_form "$MSG" "$KIND" "$GUIDED")"; then
      # decide 는 다중 결정 검사를 건너뛰면 안 되므로 warn 이어도 미전송. 다른 kind 는 warn 에서 검사 없이 전송
      if [ "$MODE" = strict ] || [ "$KIND" = decide ]; then
        log_format "$KIND" check-fail "$MODE"
        die "양식 검사 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내거나 --no-check 로 우회"
      fi
      echo "양식 검사 실패 — 검사 없이 전송" >&2
      FORM_OUT="" FORM_CODES="check-fail"
    fi
    while IFS=$'\t' read -r lvl code text; do
      [ -n "$code" ] || continue
      FORM_CODES="$FORM_CODES${FORM_CODES:+,}$code"
      if [ "$lvl" = reject ]; then FORM_N=$((FORM_N + 1)); fi
      if [ "$lvl" = hard ]; then HARD_N=$((HARD_N + 1)); fi
      if [ "$lvl" = hard ]; then HARD_TXT="$HARD_TXT${HARD_TXT:+$'\n'}거부: $text"  # 다른 위반 뒤에 마지막 줄로 출력
      elif [ "$lvl" = reject ] && [ "$MODE" = strict ]; then echo "거부: $text" >&2
      else echo "경고: $text" >&2; fi
    done <<< "$FORM_OUT"
    [ -z "$HARD_TXT" ] || echo "$HARD_TXT" >&2
    log_format "$KIND" "${FORM_CODES:-ok}" "$MODE"
    [ "$HARD_N" -eq 0 ] || exit 2  # 결정 다중은 warn 이어도 미전송
    if [ "$FORM_N" -gt 0 ]; then
      if [ "$MODE" = strict ]; then echo "양식 위반 ${FORM_N}건(전송 안 함) — 고치거나 --no-check 로 우회" >&2; exit 2; fi
      echo "양식 위반 ${FORM_N}건(전송함)" >&2
    fi
  fi
fi

# 우회 기록: decide 의 --no-check·LRM_FORMAT=off 는 허용하되 한 줄 남김(본문 없음). 다중 결정 검사를 건너뛴 흔적용
if [ "$KIND" = decide ]; then
  if [ "$NOCHECK" = 1 ]; then log_format "$KIND" bypass-no-check no-check
  elif [ "${LRM_FORMAT:-warn}" = off ]; then log_format "$KIND" bypass-off off; fi
fi

# 검사 뒤에 안내 줄 부착. 치환을 이미 마쳤으므로 안내 줄의 이모지 이름은 다시 치환되지 않음
if [ "$CHOICES_SET" = 1 ]; then
  if GUIDED="$(attach_guide "$MSG" "$(guide_line)")"; then
    MSG="$GUIDED"
  else
    [ "${LRM_FORMAT:-warn}" != strict ] || die "안내 줄 부착 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내거나 --choices 없이 '👉 답:' 줄을 직접 작성"
    echo "안내 줄 부착 실패 — 안내 줄 없이 전송" >&2
  fi
fi
# 번호 카드·할 일 줄도 검사 뒤에 부착(선택지 문구의 '결정'을 결정 개수로 세지 않음). 실패하면 미전송
if [ -n "$CARD_JSON" ]; then
  CARDED="$(printf '%s' "$MSG" | "$PY" -c "$FORM_PY" card "$CARD_JSON" "$THREAD")" \
    || { rc=$?; [ "$rc" = 2 ] || echo "카드 줄 부착 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내세요" >&2; exit 2; }
  MSG="$CARDED"
fi

[ -n "$TITLE" ] || TITLE="${MSG%%$'\n'*}"
# 결정 등급: 상한 검사(표 한 곳)와 auto 기록은 decide_tier.py. auto 면 카드 없이 끝냄. 도구가 없으면 block 만 허용
if { [ -n "$TIER" ] || [ "$NEEDS_USER" = 1 ]; } && [ "$OPT_SET" = 0 ]; then die "--tier·--needs-user 는 --options 카드와만 사용 — --options 를 함께 지정"; fi
if [ "$OPT_SET" = 1 ] && [ "$KIND" = decide ]; then
  DT="$(dirname "$HR")/decide_tier.py"
  if [ -f "$DT" ]; then
    TOUT="$("$PY" -I "$DT" gate --tier "${TIER:-block}" --card-json "$CARD_JSON" --title "${1%%$'\n'*}" --tag "$TAG" --hub-dir "$DIR" \
      $([ "$NEEDS_USER" = 1 ] && echo --needs-user))" || exit $?
    case "$TOUT" in
      auto\ *) echo "$TOUT"; exit 0 ;;
      proceed) CARD_JSON="$(printf '%s' "$CARD_JSON" | "$PY" -I -c 'import sys,json;d=json.load(sys.stdin);d["hold"]=True;print(json.dumps(d,ensure_ascii=False))')" ;;
    esac
  elif [ "${TIER:-block}" != block ]; then
    die "결정 등급 도구 없음: decide_tier.py — --tier 를 빼고 보내세요"
  fi
fi
# 자동 알림 하루 1회 판정(--from 을 준 호출만). 사용자가 요청한 전송(스레드·파일·--to-user·할 일)은 거치지 않음.
# 판정 도구가 실패하면 보냄(알림을 잃지 않는 쪽). 보낸 뒤 실패하면 종료 때 예약을 되돌림
if [ -n "$FROM" ] && [ -z "$THREAD" ] && [ $# -lt 2 ] && [ -z "$TO_USER" ] && [ "$TID_SET" = 0 ]; then
  AD="${LRM_ALERT_DEDUP:-$(dirname "$HR")/alert_dedup.py}"
  if [ -f "$AD" ] && ADOUT="$("$PY" -I "$AD" check --dir "$DIR" --from "$FROM" --hub "$TAG" --kind "${KIND:-text}" --title "$TITLE" --subject "$SUBJECT" --state "$STATE" 2>/dev/null)"; then
    case "$ADOUT" in
      suppress) echo "suppressed"; exit 0 ;;
      "send "*) DEDUP_RID="${ADOUT#send }"; [ "$DEDUP_RID" != "-" ] || DEDUP_RID="" ;;
    esac
  fi
  dedup_undo() { rc=$?; if [ "$rc" -ne 0 ] && [ -n "$DEDUP_RID" ]; then "$PY" -I "$AD" rollback --dir "$DIR" --rid "$DEDUP_RID" >/dev/null 2>&1 || true; fi; }
  trap dedup_undo EXIT
fi
# 보낼 채널 결정. 새 글은 채널 표(종류별), 스레드 답글·--update 는 원글이 올라간 채널(sent 기록), --to-user 만 그 사람 DM.
# 표를 못 읽거나 원글 채널을 모르면 DM 으로 되돌리지 않고 미전송(종료 코드 2)
CT="${LRM_CHANNEL_TABLE:-$(dirname "$(readlink "$0" || echo "$0")")/channel_table.py}"
# ts 가 올라간 채널. 이 스크립트가 보낸 글은 sent 기록, 사용자가 쓴 글(그 스레드에 답하는 경우)은 수신함(inbox)의 ts·parent_ts 로 찾음.
# 파일마다 가장 최근 기록이 우선, sent 가 inbox 보다 먼저. 어디에도 없으면 빈 값
sent_channel() {
  "$PY" -I -c 'import sys,json
ch=""
for path in sys.argv[2:]:
    try:
        for line in open(path,encoding="utf-8"):
            try: r=json.loads(line)
            except ValueError: continue
            if isinstance(r,dict) and sys.argv[1] in (r.get("ts"),r.get("parent_ts")) and r.get("channel"): ch=r["channel"]
    except OSError: pass
    if ch: break
print(ch)' "$1" "$SENT" "$DIR/slack-inbox.jsonl" 2>/dev/null || true
}
if [ -n "$TO_USER" ]; then
  CH=$(curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" -d "users=$TO_USER" $API/conversations.open | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["channel"]["id"])')
elif [ -n "$THREAD$UPDATE" ]; then
  CH="$(sent_channel "${THREAD:-$UPDATE}")"
  [ -n "$CH" ] || die "원글 채널을 모름: ts ${THREAD:-$UPDATE} 가 slack-sent.jsonl·slack-inbox.jsonl 에 없음 — 봇이 보낸 글이나 수신한 글의 ts 를 쓰거나, 새 글로 보내세요"
else
  [ -f "$CT" ] || die "채널 표 도구 없음: channel_table.py — 알림 스크립트와 같은 폴더에 설치 필요"
  CH="$(LRM_CHANNELS="${LRM_CHANNELS:-$DIR/slack-channels.json}" "$PY" -I "$CT" resolve --kind "${KIND:-}")" || exit 2  # 원인·조치는 표 도구가 stderr 로 출력
fi
# 다른 메시지로 가는 링크(--link-to)·원본 인용(--quote). 링크는 chat.getPermalink 정식 주소만 씀(손수 만든 주소 금지). 조회 실패는 링크만 생략(전송은 계속)
# 대상 글은 다른 채널(예: 결정 카드는 decide 채널)에 있을 수 있어 sent 기록의 채널을 먼저 씀. 기록이 없으면 보내는 채널
UNFURL=""
chan_of() { local c; c="$(sent_channel "$1")"; printf '%s' "${c:-$CH}"; }
permalink_of() {
  curl -s -G -H "Authorization: Bearer $SLACK_BOT_TOKEN" --data-urlencode "channel=$(chan_of "$1")" --data-urlencode "message_ts=$1" $API/chat.getPermalink \
    | "$PY" -c 'import sys,json;d=json.load(sys.stdin);print(d["permalink"] if d.get("ok") else "")' 2>/dev/null || true
}
# 원본 첫 줄(최상위 메시지만 조회됨). 조회 실패·비밀·로컬 경로가 있으면 빈 값
quote_of() {
  curl -s -G -H "Authorization: Bearer $SLACK_BOT_TOKEN" --data-urlencode "channel=$(chan_of "$1")" --data-urlencode "latest=$1" --data-urlencode "oldest=$1" \
    --data-urlencode "inclusive=true" --data-urlencode "limit=1" $API/conversations.history \
    | "$PY" -I -c '
import sys, json
sys.path.insert(0, sys.argv[1])
import hub_report as h
d = json.load(sys.stdin)
t = ((d.get("messages") or [{}])[0].get("text") or "") if d.get("ok") else ""
t = " ".join(t.split("\n", 1)[0].split())
t = "".join(c for c in t if c not in "<>|*`\"")
if h.has_secret(t) or h.local_paths(t):  # 자르기 전 전체 줄로 검사(경계에서 잘려 비밀이 못 알아보게 되는 것 방지)
    t = ""
elif len(t) > 40:
    t = t[:39] + "…"
print(t, end="")' "$(dirname "$HR")" 2>/dev/null || true
}
# 본문 끝(마지막 '참고:' 줄 앞, 없으면 끝)에 한 줄을 끼움
add_ref_line() {
  MSG="$(printf '%s' "$MSG" | "$PY" -c '
import sys
lines = sys.stdin.read().split("\n")
idx = max((i for i, l in enumerate(lines) if l.lstrip().startswith("참고:")), default=len(lines))
while idx > 0 and lines[idx - 1] == "":
    idx -= 1
tail = lines[idx:] if idx < len(lines) else []
print("\n".join(lines[:idx] + ["", sys.argv[1]] + ([""] + tail if tail else [])), end="")' "$1")"
}
if [ -n "$LINK_TO" ]; then
  LINK="$(permalink_of "$LINK_TO")"
  if [ -n "$LINK" ]; then add_ref_line "<$LINK|결정 카드 열기>"; UNFURL=1
  else echo "경고: 링크 조회 실패 — 링크 없이 전송" >&2; fi
fi
# 본문이 언급한 결정 번호: 열린 카드는 정식 링크를 끝에 붙이고, 이미 답한 결정을 '대기'로 쓰면 경고(전송은 계속)
REFS=""
while IFS=$'\t' read -r MK MA MB; do
  case "$MK" in
    link)
      [ "$MA" != "$LINK_TO" ] || continue
      LINK="$(permalink_of "$MA")"
      if [ -n "$LINK" ]; then REFS="${REFS:+$REFS$'\n'}<$LINK|$MB 결정 카드 열기>"; UNFURL=1
      else echo "경고: $MB 카드 링크 조회 실패 — 링크 없이 전송" >&2; fi ;;
    warn) echo "경고: $MA" >&2 ;;
  esac
done <<< "$MENTIONS"
[ -z "$REFS" ] || add_ref_line "$REFS"
if [ -n "$QUOTE" ]; then
  LINK="$(permalink_of "$QUOTE")"
  if [ -n "$LINK" ]; then
    Q="$(quote_of "$QUOTE")"
    if [ -n "$Q" ]; then add_ref_line "\"$Q\" <$LINK|원본>"; else add_ref_line "<$LINK|원본>"; fi
    UNFURL=1
  else
    add_ref_line "원본: 링크 없음"; echo "경고: --quote 링크 조회 실패 — '링크 없음' 표시로 전송" >&2
  fi
fi
# 본문에 Slack 메시지 링크가 직접 든 호출(진행 목록 DM 등)도 미리보기를 펼침
case "$MSG" in *.slack.com/archives/*) UNFURL=1 ;; esac

# 응답 JSON 을 받아 ok/에러 출력 + 성공 시 sent 기록. ts 는 postMessage 만 제공, 파일 업로드는 file_id 로 남김.
# form_kind(--kind 지정 시), unchecked(--no-check 시), 카드 필드(decision_id·options·recommended·reversible·seq 또는 todo_id)는
# 해당할 때만 기록해 기존 레코드 모양을 유지함. 카드 필드가 없는 기록은 폴러가 옵션 없는 옛 카드로 읽음
record() {
  "$PY" -c '
import sys,json,time,os
d=json.load(sys.stdin); sent,ch,title,tag,thread,kind,fkind,unchecked,card=sys.argv[1:10]
if not d.get("ok"):
    print(d.get("error")); sys.exit(1)
rec={"at":int(time.time()),"channel":ch,"ts":d.get("ts",""),"thread_ts":thread,"kind":kind,"title":title[:200],"tag":tag}
if fkind: rec["form_kind"]=fkind
if unchecked=="1": rec["unchecked"]=True
if os.environ.get("LRM_TO_USER"): rec["to_user"]=os.environ["LRM_TO_USER"]
if os.environ.get("LRM_CARD"): rec["card"]=os.environ["LRM_CARD"]
if os.environ.get("LRM_BROADCAST")=="1" and thread: rec["broadcast"]=True
if card: rec.update(json.loads(card))
if kind=="file":
    rec["ts"]=os.environ.get("LRM_FILE_TS","")
    if not rec["ts"]: rec["ts_pending"]=True
# 묶음이어도 파일마다 한 줄. 전송기의 응답 유실 복구가 경로로 찾음
pairs=[a.split("=",1) for a in sys.argv[10:]]
rows=[{**rec,"file_id":i,"path":p} for i,p in pairs] if kind=="file" else [rec]
with open(sent,"a",encoding="utf-8") as f: f.write("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows))
print("ok file_id=" + ",".join(i for i,_ in pairs) if kind=="file" else "ok " + rec["ts"])
' "$SENT" "$CH" "$TITLE" "$TAG" "$THREAD" "$1" "$KIND" "$NOCHECK" "${2-$CARD_JSON}" "${@:3}"
}

# 텍스트 게시. 번호 카드면 색 띠 안에 버튼 블록이 들어감
post_text() {
  local who=""; [ "$MENTION" = 0 ] || who="$SLACK_USER_ID"
  PAYLOAD="$(printf '%s' "$MSG" | "$PY" -c "$FORM_PY" payload "$KIND" "$CH" "$THREAD" "$CARD_JSON" "$UNFURL" "$BROADCAST" "$who")" \
    || die "페이로드 생성 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내세요"
  curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" -H 'Content-Type: application/json' \
    -d "$PAYLOAD" $API/chat.postMessage | record text
}
# 파일 공유 메시지 ts 조회. completeUploadExternal 응답에는 ts 가 없어 files.info 의 shares 에서 해당 채널 것을 읽음
file_ts() {
  local i R T
  for ((i = 1; i <= FILE_TS_TRIES; i++)); do
    R=$(curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" -d "file=$1" $API/files.info) || R=""
    T=$(printf '%s' "$R" | "$PY" -c '
import sys,json
try: d=json.load(sys.stdin)
except ValueError: sys.exit(0)
sh=d.get("file",{}).get("shares",{}) if d.get("ok") else {}
for kind in ("private","public"):
    for m in sh.get(kind,{}).get(sys.argv[1],[]):
        if m.get("ts"): print(m["ts"]); sys.exit(0)' "$CH" 2>/dev/null) || T=""
    [ -z "$T" ] || { echo "$T"; return 0; }
    [ "$i" -ge "$FILE_TS_TRIES" ] || sleep "$FILE_TS_WAIT"
  done
  return 1
}
# 파일 묶음 업로드. 인자: 본문, 스레드 ts, 기록에 붙일 카드 필드(카드 본체가 따로 있으면 빈 값), 경로 …
# 전부 올린 뒤 완료 호출을 한 번만 해 메시지 하나로 게시함. 중간 실패는 완료 호출 전이라 채널에 남는 것이 없음
upload_files() {
  local BODY="$1" TH="$2" REC="$3" F R U ID N L DONE FIRST="" PAIRS=() ITEMS=()
  shift 3
  for F in "$@"; do
    N=$(basename "$F"); L=$(stat -f %z "$F") || return 1
    R=$(curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" --data-urlencode "filename=$N" -d "length=$L" $API/files.getUploadURLExternal) || return 1
    U=$(echo "$R" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["upload_url"])') || return 1
    ID=$(echo "$R" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["file_id"])') || return 1
    curl -s -o /dev/null -F "file=@$F" "$U" || return 1
    [ -n "$FIRST" ] || FIRST="$ID"
    PAIRS+=("$ID=$F"); ITEMS+=("$ID=$N")
  done
  DONE=$(curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" -H 'Content-Type: application/json' \
    -d "$("$PY" -c '
import json,sys
items=[a.split("=",1) for a in sys.argv[4:]]
b={"files":[{"id":i,"title":n} for i,n in items],"channel_id":sys.argv[1],"initial_comment":sys.argv[2]}
if sys.argv[3]: b["thread_ts"]=sys.argv[3]
print(json.dumps(b))' "$CH" "$BODY" "$TH" "${ITEMS[@]}")" \
    $API/files.completeUploadExternal) || DONE=""
  LRM_FILE_TS=""; export LRM_FILE_TS
  if printf '%s' "$DONE" | grep -q '"ok" *: *true'; then
    LRM_FILE_TS="$(file_ts "$FIRST")" || echo "경고: 파일 메시지 ts 조회 실패 — 기록에 ts_pending 표시(스레드 답글을 카드에 못 붙일 수 있음)" >&2
  fi
  printf '%s' "$DONE" | record file "$REC" "${PAIRS[@]}"
}

# 기존 글 본문 교체. 같은 채널(DM)의 최상위 글만 대상. 기록은 새로 남기지 않음(ts 는 그대로)
update_text() {
  PAYLOAD="$(printf '%s' "$MSG" | "$PY" -c "$FORM_PY" payload "$KIND" "$CH" "" "$CARD_JSON" "$UNFURL" | "$PY" -c 'import sys,json;b=json.load(sys.stdin);b["ts"]=sys.argv[1];print(json.dumps(b))' "$UPDATE")" \
    || die "페이로드 생성 실패(전송 안 함) — python3 동작 확인 뒤 다시 보내세요"
  curl -s -H "Authorization: Bearer $SLACK_BOT_TOKEN" -H 'Content-Type: application/json' -d "$PAYLOAD" $API/chat.update \
    | "$PY" -c 'import sys,json;d=json.load(sys.stdin)
if not d.get("ok"): print(d.get("error")); sys.exit(1)
print("ok " + d.get("ts", ""))'
}

if [ -n "$UPDATE" ]; then
  update_text
elif [ $# -ge 2 ] && [ "$OPT_SET" = 1 ]; then
  # 파일 업로드 메시지에는 버튼 블록을 달 수 없음(Slack API 한계). 버튼 카드를 먼저 올리고 파일은 그 스레드에 붙임.
  # 카드가 최상위 메시지면 버튼·반응·스레드 글 답이 모두 카드 ts 에 묶임. 카드가 스레드 안이면 파일도 같은 스레드에(답글의 답글은 없음)
  OUT="$(post_text)" || { echo "$OUT"; exit 1; }
  echo "$OUT"
  case "$OUT" in "ok "?*) ;; *) exit 1 ;; esac
  LABEL="$(basename "$2")"; [ ${#FILES[@]} -lt 2 ] || LABEL="${#FILES[@]}개"
  FOUT="$(upload_files "첨부: $LABEL" "${THREAD:-${OUT#ok }}" "" "${FILES[@]}")" || true
  case "$FOUT" in ok*) ;; *) echo "경고: 카드는 보냈지만 파일 첨부 실패(${FOUT:-응답 없음}) — 파일을 따로 보내세요" >&2 ;; esac
elif [ $# -ge 2 ]; then
  upload_files "$MSG" "$THREAD" "$CARD_JSON" "${FILES[@]}"
else
  post_text
fi
