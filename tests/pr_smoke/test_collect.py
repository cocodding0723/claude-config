#!/usr/bin/env python3
"""pr_smoke_collect 시험: 로컬 날짜 거르기·건너뜀 판정·영역·입구 경로·점검 항목 읽기(본문 절·표·체크리스트 문서)."""
import json
import os
import unittest

import helpers
import pr_smoke_collect as col
import pr_smoke_core as core
import qa_policy

BODY = """## 요약
- 요약 줄은 항목 아님
## 유저·QA 가 보는 변화
| 상황 | dev | 이 PR |
|---|---|---|
| 상점 칸 색 | 데이터 색 | 테마 색 |
## 확인
- [ ] 매점을 열면 칸이 보인다
1. 구매 버튼을 누른다
## 리뷰 포인트
- 이건 아님
"""


class Collect(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        os.environ["LRM_PR_SMOKE_NOW"] = "1765263600"  # 2025-12-09 16:00 KST 근처. day 는 인자로 줌
        self.addCleanup(os.environ.pop, "LRM_PR_SMOKE_NOW", None)

    def run_day(self, prs, docs=None, day="2026-12-09"):
        gh = helpers.FakeGh(prs, docs)
        res = col.run(self.root, day, gh)
        with open(res["path"], encoding="utf-8") as f:
            return gh, res, json.load(f)["scenarios"]

    def test_filters_by_local_day(self):
        # 12-09 16:00Z 는 KST 12-10 01:00 → 12-09 회차에서 빠짐. 12-08 16:00Z 는 KST 12-09 01:00 → 포함
        prs = [helpers.pr(1, "2026-12-08T16:00:00Z"), helpers.pr(2, "2026-12-09T16:00:00Z"), helpers.pr(3, "2026-12-09T05:00:00Z")]
        if col.local_day("2026-12-08T16:00:00Z") != "2026-12-09":
            self.skipTest("KST 가 아닌 시간대")
        gh, res, scen = self.run_day(prs)
        self.assertEqual([s["pr"] for s in scen], [1, 3])
        self.assertEqual(gh.calls[0][3], "2026-12-08")  # 하루 앞부터 검색

    def test_skip_when_only_docs(self):
        _, _, scen = self.run_day([helpers.pr(1, files=("docs/a.md", "Tools/x.py", "README.md"))])
        self.assertEqual(scen[0]["route"], col.SKIP)

    def test_area_and_explore_without_entry_cmd(self):
        _, res, scen = self.run_day([helpers.pr(1, files=("Assets/Game/Shop/A.cs", "Assets/Game/Shop/B.cs", "Assets/Story/C.cs"))])
        self.assertEqual((scen[0]["area"], scen[0]["entry"], scen[0]["route"]), ("매점", "shop", col.EXPLORE))
        self.assertEqual(res["routes"][col.EXPLORE], 1)

    def test_entry_route_when_entry_cmd_set(self):
        helpers.edit_policy(self.root, entry_cmd="am start --es lrm_entry {entry}")
        _, _, scen = self.run_day([helpers.pr(1)])
        self.assertEqual(scen[0]["route"], col.ENTRY)

    def test_default_area_has_no_entry(self):
        _, _, scen = self.run_day([helpers.pr(1, files=("Assets/Other/X.cs",))])
        self.assertEqual((scen[0]["area"], scen[0]["entry"]), ("메인 화면", ""))

    def test_items_from_qa_sections_only(self):
        _, _, scen = self.run_day([helpers.pr(1, body=BODY)])
        self.assertEqual(scen[0]["items"], ["상점 칸 색 · 데이터 색 · 테마 색", "매점을 열면 칸이 보인다", "구매 버튼을 누른다"])

    def test_items_from_checklist_doc_and_cap(self):
        doc = "# 매점 점검\n" + "".join(f"- 항목 {i}\n" for i in range(30))
        prs = [helpers.pr(1, files=("Assets/Game/Shop/A.cs", "docs/qa-checklist/shop.md"))]
        _, _, scen = self.run_day(prs, {"docs/qa-checklist/shop.md": doc})
        self.assertEqual(len(scen[0]["items"]), 12)
        self.assertEqual(scen[0]["items"][0], "항목 0")

    def test_unreadable_doc_keeps_body_items(self):
        prs = [helpers.pr(1, body=BODY, files=("Assets/Game/Shop/A.cs", "docs/qa-checklist/x.md"))]
        _, _, scen = self.run_day(prs, {})
        self.assertEqual(len(scen[0]["items"]), 3)

    def test_bad_day_rejected(self):
        with self.assertRaises(ValueError):
            col.run(self.root, "12-09", helpers.FakeGh([]))

    def test_bad_device_row(self):
        helpers.edit_policy(self.root, device="R3:S24:maybe")
        with self.assertRaises(qa_policy.PolicyError):
            core.Policy(core.policy_path(self.root))

    def test_cli_policy_missing_exits_1(self):
        os.remove(os.path.join(self.root, "pr-smoke.tsv"))
        os.environ["LRM_HUB_DIR"] = self.root
        self.addCleanup(os.environ.pop, "LRM_HUB_DIR", None)
        self.assertEqual(col.main(["--day", "2026-12-09"]), 1)


if __name__ == "__main__":
    unittest.main()
