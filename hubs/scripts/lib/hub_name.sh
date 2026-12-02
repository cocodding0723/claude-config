# 기능 허브 폴더 이름 규칙. 틀은 hub_name.tpl 한 곳(qa_fix.py 도 같은 파일을 읽음)
HUB_NAME_TPL_FILE="$(dirname "${BASH_SOURCE[0]}")/hub_name.tpl"
hub_name() { # $1 영문 작업명(slug) → 허브 폴더 이름
  local t
  t=$(tr -d '\n' < "$HUB_NAME_TPL_FILE") || return 1
  printf '%s' "${t//\{slug\}/$1}"
}
