#!/usr/bin/env bash
# worker-start-guard 시험: 조회는 WSG_FIXTURE 로 대체.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P); H="$HERE/../../claude/hooks/worker-start-guard.sh"
PASS=0 FAIL=0
SB=$(mktemp -d); trap 'rm -rf "$SB"' EXIT
cat > "$SB/fx.json" <<'J'
{"orchestration worker-list --terminal-state active --limit 100":{"workers":[{"dispatchId":"ctx_live","liveness":"live","workspace":"r::/w/drum"},{"dispatchId":"ctx_old","liveness":"exited","workspace":"r::/w/old"},{"dispatchId":"ctx_done","state":"succeeded","liveness":"live","terminal":"t_done","workspace":"r::/w/game2"}]},
 "orchestration worker-list --terminal-state retained --limit 100":{"workers":[]},
 "worktree ps --since 1d":{"worktrees":[{"path":"/w/bots/dev","bot":"개발짱짱짱","repo":"Bots"},{"path":"/w/drum","displayName":"Drum","branch":"refs/heads/fix/a","repo":"LoveRevolutionMaker","bot":"개발짱짱짱"},{"path":"/w/design","bot":"설계구조짱짱짱","repo":"LoveRevolutionMaker"},{"path":"/w/game2","repo":"LoveRevolutionMaker"},{"path":"/w/cc","repo":"claude-config","repoId":"cc1"},{"path":"/w/ccfix","branch":"refs/heads/fix/a","repo":"claude-config"}]},
 "bot item show 771":{"item":{"links":[{"kind":"dispatch","ref":"ctx_a","latest":"ctx_live"}]}},
 "bot item show 6":{"item":{"links":[{"kind":"dispatch","ref":"ctx_done","latest":"ctx_done"}]}},
 "bot item show 5":{"item":{"links":[{"kind":"dispatch","ref":"ctx_old","latest":"ctx_old"}]}}}
J
run() { local out; out=$(jq -cn --arg c "$1" --arg d "$2" '{tool_input:{command:$c},cwd:$d}' | WSG_FIXTURE="$SB/fx.json" WSG_HOUR="${3:-12}" bash "$H" 2>/dev/null); [ -z "$out" ] && { echo pass; return; }; printf '%s' "$out" | jq -r '.hookSpecificOutput | .permissionDecision // "warn"'; }
exp() { local got; got=$(run "$2" "$3" "${5:-12}"); [ "$got" = "$4" ] && { PASS=$((PASS+1)); echo "PASS  $1"; } || { FAIL=$((FAIL+1)); echo "FAIL  $1 — 기대 $4, 실제 $got"; }; }
W='orca orchestration worker-start --agent claude'
exp "다른 명령 통과" 'ls -la' /w/bots/dev pass
exp "살아 있는 작업자가 있는 항목 거부" "$W --item 771 --worktree current --spec x" /w/design deny
exp "명세 첫머리 항목 번호도 거부" "$W --worktree current --spec '항목 771 후속'" /w/design deny
exp "끝난 작업자만 있는 항목 통과" "$W --item 5 --worktree current --spec x" /w/design pass
exp "살아 있는 작업자의 브랜치 거부" "$W --worktree branch:fix/a --spec x" /w/design deny
exp "코드 안 고치는 봇의 게임 저장소 새 작업 공간 거부" "$W --repo name:LoveRevolutionMaker --worktree new-child --spec 고침" /w/bots/dev deny
exp "같은 경우 읽기 전용 명세 통과" "$W --repo name:LoveRevolutionMaker --worktree new-child --spec '[읽기 전용] 조사'" /w/bots/dev pass
exp "담당 봇은 통과" "$W --worktree new-child --spec 고침" /w/design pass
exp "코드 안 고치는 봇도 claude-config 는 통과" "$W --repo name:claude-config --worktree new-child --spec 고침" /w/bots/dev pass
exp "야간은 경고만" "$W --repo name:LoveRevolutionMaker --worktree new-child --spec 고침" /w/bots/dev warn 3
exp "HANDOFF_OK 는 경고만" "HANDOFF_OK=급함 $W --item 771 --worktree current --spec x" /w/design warn
exp "worker_start.sh 경유도 거부" "hubs/scripts/worker_start.sh --role build -- --item 771 --worktree current --spec x" /w/design deny
exp "한 명령 둘째 worker-start 도 검사" "$W --item 771 --worktree current --spec a; $W --item 5 --worktree current --spec b" /w/design deny
exp "path: 대상 저장소로 담당 판단(Bots cwd → 게임 작업 공간)" "$W --worktree path:/w/game2 --spec 고침" /w/bots/dev deny
exp "path: 대상이 claude-config 면 통과" "$W --worktree path:/w/cc --spec 고침" /w/drum pass
exp "여러 줄·구분자 든 명세도 검사" "$W --item 771 --worktree current --spec \"1. 수정; a | b
2. 시험\"" /w/design deny
exp "줄 이음 명령도 검사" "$W \\
 --item 771 --worktree current --spec x" /w/design deny
exp "--repo path: 선택자 해석" "$W --repo path:/p/LoveRevolutionMaker --worktree new-child --spec 고침" /w/bots/dev deny
exp "--repo id: 선택자 해석(claude-config 통과)" "$W --repo id:cc1 --worktree new-child --spec 고침" /w/bots/dev pass
exp "같은 이름 브랜치는 저장소로 가름(claude-config 쪽은 작업자 없음)" "$W --repo name:claude-config --worktree branch:fix/a --spec '[읽기 전용]'" /w/design pass
exp "스크립트 읽기는 통과" "cat ~/.config/lrm-hubs/worker_start.sh" /w/drum pass
exp "--help 는 통과" "orca orchestration worker-start --help" /w/drum pass
exp "앞줄 명령 뒤 줄의 worker-start 검사" "cd /x
$W --item 771 --worktree current --spec x" /w/design deny
exp "뒷줄 명령이 current 값에 붙지 않음" "$W --repo name:LoveRevolutionMaker --worktree current
echo done" /w/bots/dev pass
exp "명령 치환 안도 검사" "out=\$($W --item 771 --worktree current --spec x)" /w/design deny
exp "timeout 앞말도 검사" "timeout 60 $W --item 771 --worktree current --spec x" /w/design deny
exp "주석 다음 줄도 검사" "cd /x # 이동
$W --item 771 --worktree current --spec x" /w/design deny
exp "단어 중간 #는 주석 아님" "$W --task-title fix#12 --item 771 --worktree current" /w/design deny
exp "--repo 없이 다른 저장소 branch: 도 검사" "$W --worktree branch:fix/a --spec 고침" /w/bots/dev deny
exp "따옴표 안 #는 주석 아님" "$W --spec \"#3 수정\" --item 771 --worktree current" /w/design deny
exp "이스케이프 따옴표 든 명세도 검사" "$W --spec \"버튼 \\\"확인; 취소\\\" 고침\" --item 771 --worktree current" /w/design deny
exp "따옴표 사유 HANDOFF_OK 는 경고만" "HANDOFF_OK=\"긴급; 오너 지시\" $W --item 771 --worktree current --spec x" /w/design warn
exp "명세의 야간 글자만으로는 안 풀림" "$W --item 771 --worktree current --spec '야간 스모크 실패 수정'" /w/design deny
exp "[야간 자율] 표시는 경고만" "$W --item 771 --worktree current --spec '[야간 자율] 수정'" /w/design warn
exp "읽기 전용 글자만으로는 담당 검사 안 풀림" "$W --repo name:LoveRevolutionMaker --worktree new-child --spec '필드를 읽기 전용 프로퍼티로'" /w/bots/dev deny
exp "변수 대상은 거부" "P=/w/drum; $W --worktree path:\$P --spec 고침" /w/design deny
exp "따옴표 안 치환은 경고" "out=\"\$($W --item 771 --worktree current --spec x)\"" /w/design warn
exp "히어독 본문 홀수 따옴표가 뒤 명령을 삼키지 않음" "cat > s.md <<'EOF'
don't
EOF
$W --item 771 --worktree current --spec x" /w/design deny
exp "히어독 본문 예시는 기동 아님(경고만)" "cat > s.md <<'EOF'
$W --item 771
EOF" /w/design warn
exp "변수 항목은 거부" "N=771; $W --item \$N --worktree current --spec x" /w/design deny
exp "끝 슬래시 path: 도 중복 검사" "$W --worktree path:/w/drum/ --spec '[읽기 전용]'" /w/design deny
exp "명세 첫머리 항목만 대상" "$W --worktree current --spec '항목 5 수정, 항목 771 참고'" /w/design pass
exp "--repo path: 는 작업 공간 저장소로" "$W --repo path:/w/game2 --worktree new-child --spec 고침" /w/bots/dev deny
exp "끝났지만 열린 작업자는 중복 아님" "$W --item 6 --worktree current --spec x" /w/design pass
exp "--item=771 형식도 검사" "$W --item=771 --worktree current --spec x" /w/design deny
exp "id: 선택자도 중복 검사" "$W --worktree id:r::/w/drum --spec '[읽기 전용]'" /w/design deny
exp "name: 선택자도 중복 검사" "$W --worktree name:Drum --spec '[읽기 전용]'" /w/design deny
exp "못 푸는 선택자는 거부" "$W --worktree issue:12 --spec x" /w/design deny
printf '\n결과: PASS %d, FAIL %d\n' "$PASS" "$FAIL"; [ "$FAIL" -eq 0 ]
