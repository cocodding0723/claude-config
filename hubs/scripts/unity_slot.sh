#!/bin/bash
# Unity 동시 실행 슬롯. 자리 수는 배정 때마다 남은 메모리·CPU 유휴율·메모리 free %·최근 스왑으로 계산(1~6, unity_res.py allow). LRM_UNITY_SLOTS 를 주면 그 고정값(되돌리기 수단). 실행 중 자리는 뺏지 않음. 대기 순서는 등급(user > sprint(현재 스프린트) > focus > maint > nightly)+대기 시간 가산(unity_res.py pick). 11-16 에 1개로 줄인 것은 예전 맥(48GB) 메모리 사고 때문. 11-25 새 맥(M5 Max 18코어·64GB)에서 스왑 0·CPU 유휴 35~49%(순간 8%)를 재고 2개로 올림. 호출은 unity-run 경유
# 사용 중 수 = 트리에 Unity 가 떠 있거나 받은 지 유예(LRM_SLOT_GRACE_S, 기본 180초) 안인 자리 + 슬롯 밖 Unity(open·직접 실행·래퍼가 죽어 남은 에디터, 12-09)(unity_res.py busy). 래퍼만 살아 있는 자리는 세지 않음. 죽은 소유자의 자리·대기표는 reap 이 치움
# 사용: unity_slot.sh acquire <작업이름>   → 슬롯 번호 출력(블록)
#       등급: LRM_SLOT_TIER=user|sprint|focus|maint|nightly. LRM_SLOT_PRIORITY=1 은 user. 없으면 현재 스프린트(작업 폴더·브랜치의 sprint-<시작일>) > 프로젝트 등급 표. 실행 중 슬롯은 뺏지 않음
#       unity_slot.sh release <슬롯번호>
#       unity_slot.sh status
set -u
# 설치본은 ~/.config/lrm-hubs 의 링크. 형제 파일은 링크를 푼 원본 폴더에서 찾음(unity_res.py 가 설치 목록에 없어 allow 실패 → 자리 1 고정이던 원인, 12-02)
SRC="$0"; while [ -L "$SRC" ]; do T=$(readlink "$SRC"); case "$T" in /*) SRC="$T" ;; *) SRC="$(dirname "$SRC")/$T" ;; esac; done
HERE=$(cd "$(dirname "$SRC")" && pwd -P)
ROOT="${LRM_UNITY_SLOT_DIR:-/tmp/lrm-unity-slots}"
RES="${LRM_UNITY_RES:-$HERE/unity_res.py}"
# 자리 번호 범위. 고정값이 없으면 동적 상한(unity_res.py SLOT_MAX 와 같게)
# 6: 12-03 15:40 실측 CPU 유휴 52%·메모리 여유 68%·Unity 1개 약 4.7GB·4개 중 2개 사용. 되돌리기: LRM_UNITY_SLOTS=4
CAP="${LRM_UNITY_SLOTS:-6}"
# 자리 번호는 상한의 2배까지. Unity 없이 쥔 자리(래퍼 대기)는 세지 않으므로 번호가 모자라지 않게
NUMS=$((CAP * 2))
mkdir -p "$ROOT/queue"

alive() { [ -n "$1" ] && kill -0 "$1" 2>/dev/null; }
# 조회 실패 시 예전처럼 자리 폴더 수
active() { python3 "$RES" busy "$ROOT" 2>/dev/null || ls -d "$ROOT"/slot-* 2>/dev/null | wc -l | tr -d ' '; }

# 서브모듈을 안 받은 작업 공간에서 에디터를 열면 컴파일 오류(12-02 5곳). 실행 직전, 에디터가 안 떠 있는 Unity 프로젝트의 빈 서브모듈을 받음.
# 받기가 실패해도 슬롯 배정은 막지 않고 경고만 남김
init_submodules() {
  local running p
  running=$(ps -axo command= 2>/dev/null | grep -F 'Unity.app/Contents/MacOS/Unity' | grep -v -F grep)
  for p in ${LRM_UNITY_PROJECT_GLOBS:-$HOME/orca/workspaces/*/* $HOME/orca/*}; do
    [ -d "$p/Assets" ] && [ -f "$p/.gitmodules" ] || continue
    git -C "$p" submodule status 2>/dev/null | grep -q '^-' || continue
    printf '%s\n' "$running" | grep -qiE -- "-projectPath[= ]\"?${p//./\\.}(\"| |$)" && continue
    if git -C "$p" submodule update --init --recursive -q 2>"$ROOT/submodule.err"; then
      echo "빈 서브모듈 받음: $p" >&2
    else
      echo "경고: 서브모듈 받기 실패 $p — $(head -1 "$ROOT/submodule.err"). 조치: git -C '$p' submodule update --init --recursive" >&2
    fi
  done
}

editors() {
  local pid
  ps -axo pid=,comm= 2>/dev/null | grep -E '/Unity\.app/Contents/MacOS/Unity$' | while read -r pid _; do ps -o command= -p "$pid" 2>/dev/null; done
}

# 강제 종료(kill·kill -9)된 에디터가 남긴 Temp/__Backupscenes 가 있으면 다음 실행 때 "Recovering Scene Backups" 창이 떠 사람 손을 기다림(12-02).
# 실행 직전, 에디터가 떠 있지 않은 프로젝트의 백업만 지움. 떠 있는 에디터는 실행 중에도 이 폴더에 씀
clean_backups() {
  local running d proj
  # 실행 파일이 Unity 인 줄만. unity-run 래퍼 명령줄에도 같은 경로·-projectPath 가 있어 래퍼를 에디터로 오인, 실행·종료 직후 자기 프로젝트 백업을 못 지움(12-16)
  running=$(editors)
  for d in ${LRM_UNITY_BACKUP_GLOBS:-$HOME/orca/workspaces/*/*/Temp/__Backupscenes $HOME/orca/*/Temp/__Backupscenes}; do
    [ -d "$d" ] || continue
    proj=${d%/Temp/__Backupscenes}
    printf '%s\n' "$running" | grep -qiE -- "-projectPath[= ]\"?${proj//./\\.}(\"| |$)" && continue
    rm -rf -- "${d:?}" && echo "남은 장면 백업 정리: $proj" >&2
  done
}

reap() {
  for d in "$ROOT"/slot-*; do
    [ -d "$d" ] || continue
    pid=$(cat "$d/pid" 2>/dev/null)
    # child: unity-run 이 기록한 Unity pid. 래퍼가 kill -9 로 죽어도 Unity 가 살아 있으면 유지
    alive "$pid" || alive "$(cat "$d/child" 2>/dev/null)" || rm -rf -- "${d:?}"
  done
  for q in "$ROOT"/queue/*; do
    [ -f "$q" ] || continue
    alive "$(head -1 "$q" | cut -d' ' -f1)" || rm -f -- "$q"
  done
}

case "${1:-}" in
  acquire)
    name="${2:?작업 이름 필요}"
    owner="${LRM_SLOT_OWNER_PID:-$PPID}"
    tier=$(python3 "$RES" tier "$name" 2>/dev/null) || tier=maint
    ticket="$ROOT/queue/$(date +%s)-$$"
    printf '%s %s\n%s %s\n' "$owner" "$name" "$tier" "$(date +%s)" > "$ticket"
    while :; do
      reap
      # 소유자가 죽어 표가 회수되면 대기 종료. 고아 대기 루프 방지
      [ -f "$ticket" ] || { echo "오류: 소유 pid $owner 종료로 대기표 회수. 다시 실행" >&2; exit 3; }
      first=$(python3 "$RES" pick "$ROOT/queue" 2>/dev/null) || first=$(ls "$ROOT/queue" | sort | head -1)
      # 슬롯 밖 Unity 는 처음 볼 때 사건(unity_outside)으로 남김. 기록 실패는 배정을 막지 않음
      python3 "$RES" outside "$ROOT" --record >/dev/null 2>&1
      used=$(active)
      MAX=$(python3 "$RES" allow "$used" 2>"$ROOT/allow.err") || { MAX=1; echo "경고: 자리 계산 실패로 1개만 허용($(head -1 "$ROOT/allow.err")). 조치: $RES 확인" >&2; }
      if [ "$ROOT/queue/$first" = "$ticket" ] && [ "$used" -lt "$MAX" ]; then
        for i in $(seq 1 "$NUMS"); do
          if mkdir "$ROOT/slot-$i" 2>/dev/null; then
            echo "$owner" > "$ROOT/slot-$i/pid"
            echo "$name" > "$ROOT/slot-$i/name"
            echo "$tier" > "$ROOT/slot-$i/tier"
            date '+%F %T' > "$ROOT/slot-$i/since"
            rm -f -- "$ticket"
            clean_backups
            init_submodules
            echo "$i"; exit 0
          fi
        done
      fi
      # 반납 즉시 다음 작업이 받게 짧게. 12-15 5초 → 1초
      sleep "${LRM_SLOT_POLL:-1}"
    done ;;
  release)
    # 종료 직후에도 정리. SIGTERM 종료(rc 143)도 백업을 남김(12-15 gramma 실측), Hub 로 여는 다음 실행 전에 지워야 창이 안 뜸
    n="${2:?슬롯 번호 필요}"; rm -rf -- "${ROOT:?}/slot-$n"; clean_backups; echo "slot-$n 해제" ;;
  status)
    reap
    used=$(active)
    w=$(python3 "$RES" why "$used" 2>/dev/null || printf '?\t조회 실패')
    echo "허용: ${w%%$'\t'*}개 (${LRM_UNITY_SLOTS:+고정 }상한 $CAP, 실사용 $used)"
    echo "근거: ${w#*$'\t'}"
    for i in $(seq 1 "$NUMS"); do
      d="$ROOT/slot-$i"
      [ "$i" -gt "$CAP" ] && [ ! -d "$d" ] && continue
      [ -d "$d" ] && echo "slot-$i 사용 중: $(cat "$d/name") (pid $(cat "$d/pid"), $(cat "$d/since"))" || echo "slot-$i 비어 있음"
    done
    python3 "$RES" outside "$ROOT" 2>/dev/null | while IFS=$'\t' read -r p proj; do echo "슬롯 밖: pid $p · $proj"; done
    echo "대기: $(ls "$ROOT/queue" | wc -l | tr -d ' ')개"
    for q in $(ls "$ROOT/queue" | sort); do echo "  - $(head -1 "$ROOT/queue/$q" | cut -d' ' -f2-) [$(sed -n 2p "$ROOT/queue/$q" | cut -d' ' -f1)]"; done ;;
  *) echo "usage: $0 acquire <name> | release <n> | status"; exit 2 ;;
esac
