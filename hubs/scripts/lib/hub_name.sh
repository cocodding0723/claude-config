# 기능 허브 폴더 이름 규칙. 틀은 hub_name.tpl 한 곳
HUB_NAME_TPL_FILE="$(dirname "${BASH_SOURCE[0]}")/hub_name.tpl"
hub_name() { # $1 영문 작업명(slug) → 허브 폴더 이름
  local t
  t=$(tr -d '\n' < "$HUB_NAME_TPL_FILE") || return 1
  printf '%s' "${t//\{slug\}/$1}"
}
hub_slug() { # $1 허브 폴더 이름 → slug. 틀에 안 맞으면 빈 값·종료 1
  local t pre suf
  t=$(tr -d '\n' < "$HUB_NAME_TPL_FILE") || return 1
  pre=${t%%\{slug\}*} suf=${t#*\{slug\}}
  case "$1" in "$pre"?*"$suf") ;; *) return 1 ;; esac
  local s=${1#"$pre"}; printf '%s' "${s%"$suf"}"
}
