#!/usr/bin/env bash
set -u
G="$(cd "$(dirname "$0")/../.." && pwd)/claude/bin/mcp-gate"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0; ok(){ echo "ok - $1"; }; ng(){ echo "not ok - $1"; fail=1; }
mkdir -p "$T/u/ProjectSettings" "$T/f" "$T/n"; touch "$T/u/ProjectSettings/ProjectVersion.txt" "$T/f/pubspec.yaml"
for d in u f n; do git -C "$T/$d" init -q; done
[ "$(cd "$T/u" && "$G" unity -- echo up)" = up ] && ok "unity 폴더에서 실행" || ng "unity 폴더에서 실행"
(cd "$T/n" && "$G" unity -- echo up 2>/dev/null); [ $? = 3 ] && ok "unity 아님 3" || ng "unity 아님 3"
[ "$(cd "$T/f" && "$G" flutter -- echo up)" = up ] && ok "flutter 폴더에서 실행" || ng "flutter 폴더에서 실행"
(cd "$T/u" && "$G" flutter -- echo up 2>/dev/null); [ $? = 3 ] && ok "flutter 아님 3" || ng "flutter 아님 3"
"$G" 2>/dev/null; [ $? = 2 ] && ok "인자 없음 2" || ng "인자 없음 2"
exit $fail
