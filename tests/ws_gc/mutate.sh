#!/usr/bin/env bash
# 변이 확인: ws_gc.sh 사본에 결함을 하나씩 심고 tests/ws_gc/run.sh 가 실패하는지 본다. 놓친 변이가 있으면 종료 코드 1.
# 원본은 바꾸지 않고 임시 사본(mktemp -d)에서만 실행함.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd -P)
SRC="$HERE/../../hubs/scripts/ws_gc.sh"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/cc-wsgc-mut.XXXXXX")
trap 'rm -rf "${WORK:?}"' EXIT
MISSED=0

mutant() { # id 설명 perl치환식
  local id="$1" desc="$2" expr="$3" out
  cp "$SRC" "$WORK/ws_gc.sh"; cp -R "$(dirname "$SRC")/lib" "$WORK/"; perl -0pi -e "$expr" "$WORK/ws_gc.sh"
  if cmp -s "$SRC" "$WORK/ws_gc.sh"; then echo "$id 변이 정의 오류: 사본이 바뀌지 않음" >&2; MISSED=1; return; fi
  out=$(GC_SCRIPT="$WORK/ws_gc.sh" bash "$HERE/run.sh" 2>&1); local rc=$?
  if [ "$rc" != 0 ]; then echo "검출 $id — $desc ($(printf '%s\n' "$out" | grep -c '^FAIL')건 실패)"; else echo "놓침 $id — $desc"; MISSED=1; fi
}

mutant M1 "미커밋 변경 검사 제거(조건 2)"        's/\[ "\$N_REAL" -gt 0 \]/[ "\$N_REAL" -gt 99999 ]/'
mutant M2 "기본 모드를 --apply 로 변경(dry-run 무삭제)" 's/APPLY=0 DAYS=/APPLY=1 DAYS=/'
mutant M3 "살아 있는 터미널 검사 제거"          's/grep -Fxq -- "\$p" "\$TMP\/live" && \{ REASON=live; return 1; \}//'
mutant M4 "PR OPEN 검사 제거"                    's/then REASON=pr_open; DETAIL="\$PR_LABEL"; return 1; fi/then :; fi/'
mutant M5 "워커 목록이 비면 터미널 줄을 워커로 읽는 awk(NR==FNR)로 되돌림" 's/FILENAME == ARGV\[1\]/NR==FNR/'
mutant M6 "HEAD 가 원격에 있는지 검사 제거(병합된 PR 뒤 미push 커밋)" 's/(rev-list --count HEAD --not --remotes 2>\/dev\/null \|\| echo 1\)" )!= 0 \]; then(\s+head_sha)/$1== 99 ]; then$2/'
mutant M7 "gitignore 파일 판정 제거" 's/&& ignored_entries "\$p" \| awk -v MODE_=ignored "\$CLASSIFY_AWK"; \}/; }/'
mutant M8 "잠금 제거(동시 실행 허용)" 's/if \[ -z "\$\{WS_GC_LOCKED:-\}" \]; then/if false; then/'
mutant M9 "보관 내용 대조(cmp) 제거" 's/cmp -s "\$src" "\$dest\/\$e" \|\|/true ||/'
mutant M10 "추적 파일 수정에도 부산물(.meta·SDF) 예외 적용" 's/(    else if \(q ~ ENVIRON\["LZ"\] && xy)/    else if (q ~ ENVIRON["NZ"]) print "N\\t" q\n$1/'
mutant M11 "캐시 폴더 안을 목록 방식으로 되돌림(생성 목록 밖도 버림, .kt·.mp4 놓침)" 's/\{ print "!" \$0 \}\x27/\/\\.(cs|meta|asset|json)\$\/ { print "!" \$0 }\x27/'
mutant M12 "서브모듈 안 분류 생략(상위 판정만)" 's/\( TMP="\$TMP\/sub"; mkdir -p "\$TMP" && classify_changes "\$sp" && /( true && /'
mutant M13 "PR 닫힘 정리: OPEN PR 검사 제거" 's/length > 0 and all\(\.\[\]; \.state != "OPEN"\)/length > 0/'
mutant M14 "PR 닫힘 정리: HEAD 가 PR 마지막 커밋 안인지 검사 제거(PR 뒤 새 커밋)" 's/then git -C "\$p" merge-base --is-ancestor HEAD "\$oid" 2>\/dev\/null; return; fi/then return 0; fi/'
mutant M17 "PR 닫힘 정리: GitHub 비교 status 검사 제거(diverged 도 통과)" 's/\[ "\$st" = ahead \] \|\| \[ "\$st" = identical \]/[ -n "\$st" ]/'
mutant M15 "PR 닫힘 정리: 강제 삭제 전 보관본 재대조 제거" 's/    verify_full "\$p" "\$dest" \|\| return 1\n    log "RM_RETRY_FORCE PR/    log "RM_RETRY_FORCE PR/'
mutant M16 "PR 닫힘 정리: 보관 상한 검사 제거" 's/if \[ "\$bytes" -gt /if [ "\$bytes" -lt 0 ] \&\& [ 1 -gt /'
mutant S1 "병합 PR 판정: 열린 PR 검사 제거" 's/type == "array" and all\(\.\[\]; \.state != "open"\)/type == "array"/'
mutant S2 "병합 PR 판정: 기본 브랜치로의 병합 검사 제거(통합 브랜치까지만 병합)" 's/\*\) continue ;; esac\n    head_in_commit/*) ;; esac\n    head_in_commit/'
mutant S3 "병합 PR 판정: HEAD 가 PR 마지막 커밋 안인지 검사 제거" 's/head_in_commit "\$p" "\$oid" && \{ LOCAL_MERGED_INTO="#/true \&\& { LOCAL_MERGED_INTO="#/'
mutant S4 "병합 PR 판정: 병합 안 하고 닫은 PR 도 통과" 's/select\(\.merged_at != null\)/select(true)/'
mutant S5 "병합 PR 판정: 소스 수정 보존 제거" 's/ \|\| \[ "\$CLEANUP_REASON" = merged_pr \]; \}/; }/'
mutant L1 "꺼낸 시험: 저장 여부 확인 제거(저장 안 한 시험도 버림)" 's/grep -q "\^\$blob " "\$TMP\/suite_objs\.txt"/true/'
mutant L2 "빌드 폴더 전체를 산출물로(손으로 쓴 소스도 버림)" 's/build\/\(\(bin\|obj\)\/\|\[\^\/\]\+\\\.\(csproj\|trx\)\$\)/build\//'
mutant H1 "마무리 목록 밖 허브도 정리" 's/closed_hub "\$p" \|\|/true ||/'
mutant H2 "마무리 허브의 창 검사 제거" 's/if grep -Fxq -- "\$p" "\$TMP\/terms.tsv.paths" \|\| grep -Fxq -- "\$p" "\$TMP\/live_workers"; then/if false; then/'
mutant H3 "마무리 허브 삭제 뒤 목록 제거 생략" 's/\[ "\$CLEANUP_REASON" = hub_closed \] && ! closed_hub_clear/[ "\$CLEANUP_REASON" = hub_closed ] \&\& false/'
mutant H4 "parentWorktreeId 하위 검사 제거" 's/\(\$all\[\] \| select\(\.parentWorktreeId == \$wt.id\) \| \.id\)/(empty)/'
mutant H5 "마무리 허브의 하위 보존 제거" 's/\[ "\$kids" -gt 0 \]/[ "\$hub" = 0 ] \&\& [ "\$kids" -gt 0 ]/'
mutant H6 "마무리 뒤 활동·커밋 검사 제거" 's/if \[ "\$last_ms" -gt \$\(\(reopen_after \* 1000\)\) \] \|\| \[ "\$last_c" -gt "\$reopen_after" \]; then/if false; then/'
mutant H7 "마무리 뒤 활동 유예 제거" 's/CLOSED_AT \+ CFG_HUB_REOPEN_GRACE_MIN \* 60/CLOSED_AT/'
exit "$MISSED"
