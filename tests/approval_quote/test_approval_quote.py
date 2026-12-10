"""병합 뒤 승인 인용: 관문이 확인한 줄만 그대로 옮김(추측 없음). gh 는 부르지 않음."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts"))
import approval_quote as aq  # noqa: E402

LINE = '승인 인용: "PR #5 병합할까? → 병합" (항목 9)'


class MainTest(unittest.TestCase):
    def setUp(self):
        self.posted = []

    def fake_gh(self, a, comments=()):
        return json.dumps(list(comments), ensure_ascii=False) if a[1] == "view" else self.posted.append(a) or ""

    def test_line_posted_verbatim(self):
        with mock.patch.object(aq, "gh", side_effect=self.fake_gh):
            self.assertEqual(aq.main(["O/R#5", "--line", LINE]), 0)
        self.assertEqual(self.posted[0][-1], LINE)

    def test_no_line_posts_nothing(self):
        """관문 밖 병합: 추측 인용·'못 찾음' 댓글 없음(통계가 가짜 인용을 세지 않음)"""
        with mock.patch.object(aq, "gh", side_effect=self.fake_gh) as g:
            self.assertEqual(aq.main(["O/R#5"]), 0)
        self.assertEqual(g.call_count, 0)

    def test_existing_line_skipped(self):
        with mock.patch.object(aq, "gh", side_effect=lambda a: self.fake_gh(a, [LINE])):
            self.assertEqual(aq.main(["O/R#5", "--line", LINE]), 0)
        self.assertEqual(self.posted, [])

    def test_post_failure_returns_1_without_other_comment(self):
        """게시 실패는 종료 1 뿐, 다른 댓글·재시도 목록 없음(원문은 병합 커밋 본문에 남음)"""
        def g(a):
            if a[1] == "view":
                return "[]"
            raise OSError("네트워크")
        with mock.patch.object(aq, "gh", side_effect=g):
            self.assertEqual(aq.main(["O/R#5", "--line", LINE]), 1)

    def test_bad_args(self):
        self.assertEqual(aq.main(["nope"]), 2)
        self.assertEqual(aq.main(["O/R#5", "--line", "아무 말"]), 2)


if __name__ == "__main__":
    unittest.main()
