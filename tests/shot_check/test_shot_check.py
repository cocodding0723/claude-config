"""화면 변경 PR 비포·애프터 경고와 첨부 URL 미디어 인정."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "claude", "hooks", "lib"))
import shot_check as sc  # noqa: E402
import owner_gate as og  # noqa: E402

LRM = "Basakansoft/LoveRevolutionMaker"
UI = ["Assets/Game/UI/Shop/ShopView.cs", "Assets/Game/Shop.prefab"]


class ShotTest(unittest.TestCase):
    def test_screen_change_without_table_warns(self):
        self.assertTrue(sc.warn(LRM, UI, "## 요약"))

    def test_table_or_reason_passes(self):
        self.assertIsNone(sc.warn(LRM, UI, "| 비포 | 애프터 |\n|---|---|"))
        self.assertIsNone(sc.warn(LRM, UI, "캡처 없음: 에디터 미가동"))

    def test_other_repo_or_logic_only_passes(self):
        self.assertIsNone(sc.warn("cocodding0723/claude-config", UI, ""))
        self.assertIsNone(sc.warn(LRM, ["Assets/Game/Domain/Shop.cs"], ""))

    def test_attachment_url_is_media(self):
        url = "https://github.com/user-attachments/assets/0f3c2a1e-1234-4abc-9def-0123456789ab"
        self.assertTrue(og.MEDIA.search(url))


if __name__ == "__main__":
    unittest.main()
