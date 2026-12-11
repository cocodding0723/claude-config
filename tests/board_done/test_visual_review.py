"""시안 전달 검수 판정 훅(visual_review): astra 다른 세션 판정만 통과, NOT_MOCKUP 사유는 기록"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "claude", "hooks", "lib"))
HUB = tempfile.mkdtemp()
os.environ["LRM_HUB_DIR"] = HUB
import visual_review as vr  # noqa: E402

LINK = "https://claude.ai/artifact/abc-1"
OK = {"verdict": "pass", "reviewer_model": "gpt-6-astra", "author_model": "gpt-6-astra",
      "reviewer_session": "s2", "author_session": "s1", "items": [LINK, "/x/spine.png"]}


def review(**kw):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(dict(OK, **kw), f); f.close()
    return f.name


class VisualReviewTest(unittest.TestCase):
    def test_link_without_review_denied(self):
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(f"orca bot item comment 3 --text '시안 {LINK}'"))

    def test_multiline_command_checked(self):
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(f"cd /x\norca bot reply --text {LINK}"))

    def test_review_for_other_mockup_denied(self):
        why = vr.judge(f"VISUAL_REVIEW={review()} orca bot reply --text https://claude.ai/artifact/other")
        self.assertIn("items 에 없는", why)

    def test_text_file_stdin_scans_command(self):
        cmd = f"orca bot item comment 3 --text-file - <<'EOF'\n시안 {LINK}\nEOF"
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(cmd))

    def test_text_file_relative_to_cwd(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "n.md"), "w").write(f"시안 {LINK}")
        self.assertIn("VISUAL_REVIEW 없음", vr.judge("orca bot reply --text-file n.md", d))

    def test_equals_form_and_cat_substitution(self):
        self.assertIn("VISUAL_REVIEW 없음", vr.judge("orca bot item comment 3 --file=/a/spine.png"))
        d = tempfile.mkdtemp()
        open(os.path.join(d, "n.md"), "w").write(f"시안 {LINK}")
        self.assertIn("VISUAL_REVIEW 없음", vr.judge('orca bot reply --text "$(cat n.md)"', d))

    def test_piped_body_and_same_name_other_file(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "n.md"), "w").write(f"시안 {LINK}")
        self.assertIn("VISUAL_REVIEW 없음", vr.judge("cat n.md | orca bot reply --text-file -", d))
        self.assertIn("items 에 없는", vr.judge(f"VISUAL_REVIEW={review()} orca bot reply --text x --file /y/spine.png"))

    def test_global_option_and_shell_wrapper(self):
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(f"orca --json bot item comment 3 --text {LINK}"))
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(f'bash -c "orca bot reply --text {LINK}"'))

    def test_bad_items_denied_and_doc_line_only_first_link(self):
        self.assertIn("형식 오류", vr.judge(f"VISUAL_REVIEW={review(items=5)} orca bot reply --text {LINK}"))
        self.assertIn("VISUAL_REVIEW 없음", vr.judge(f"orca bot reply --text '변경 문서: {LINK} 시안 https://claude.ai/artifact/z'"))

    def test_unparsable_command_denied(self):
        self.assertIn("해석하지 못함", vr.judge(f"orca bot reply --text-file - <<'EOF'\nit's {LINK}\nEOF"))

    def test_astra_other_session_passes(self):
        self.assertEqual(vr.judge(f"VISUAL_REVIEW={review()} orca bot reply --text '시안 {LINK}'"), "")

    def test_self_review_denied(self):
        self.assertIn("deny", vr.judge(f"VISUAL_REVIEW={review(reviewer_session='s1', author_model='claude-opus')} orca bot reply --text {LINK}"))

    def test_non_astra_denied(self):
        why = vr.judge(f"VISUAL_REVIEW={review(reviewer_model='claude-sol')} orca bot reply --text {LINK}")
        self.assertIn("astra", why)

    def test_image_attachment_checked_capture_skipped(self):
        self.assertIn("VISUAL_REVIEW", vr.judge("orca bot item comment 3 --text x --file /a/spine.png"))
        self.assertEqual(vr.judge("orca bot item comment 3 --text x --file /a/screenshot-1.png"), "")

    def test_change_doc_and_other_commands_pass(self):
        self.assertEqual(vr.judge(f"orca bot item comment 3 --text '변경 문서: {LINK}'"), "")
        self.assertEqual(vr.judge(f"echo {LINK}"), "")

    def test_not_mockup_logged(self):
        self.assertEqual(vr.judge(f"NOT_MOCKUP='점검 문서' orca bot reply --text {LINK}"), "")
        self.assertIn("점검 문서", open(os.path.join(HUB, vr.SKIPS), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
