# 입력: -s 로 [저장소 설정 기본값, Orca 계정 프로필 settings.json]. hooks 만 바꾸고 다른 항목은 그대로 둠.
# 같은 사건에 저장소가 가진 스크립트(인자 포함)는 matcher·감싼 명령이 달라도 옛 형태로 보고 저장소 것으로 갈음함.
# Orca 훅과 저장소에 없는 훅은 남김
def name:
  ((.command // "") | split(" ") | map(select(. != ""))) as $w
  | ([range(0; $w | length) | select($w[.] | test("\\.(sh|py)$"))] | last) as $i
  | if $i == null then ($w | join(" ")) else ([$w[$i] | split("/") | last] + $w[$i + 1:] | join(" ")) end;
def orca: (.command // "") | contains(".orca/agent-hooks");
def dd: reduce .[] as $x ([]; if index([$x]) then . else . + [$x] end);

(.[0].hooks // {}) as $base | .[1] as $cur | ($cur.hooks // {}) as $old
| $cur + { hooks: (
    reduce ((($base | keys_unsorted) + ($old | keys_unsorted)) | dd[]) as $e ({};
      ([($base[$e] // [])[].hooks[] | name]) as $mine
      | [($old[$e] // [])[]
          | .hooks |= map(select(orca or (name as $n | $mine | index([$n]) == null)))
          | select(.hooks | length > 0)] as $kept
      | (($base[$e] // []) + $kept) as $out
      | if ($out | length) > 0 then .[$e] = $out else . end)
  ) }
