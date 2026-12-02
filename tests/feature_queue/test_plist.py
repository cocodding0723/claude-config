"""launchd 파일(ai.lrm.featurequeue.plist) 시험: 형식·Label·--once·간격이 스크립트 정책값과 같음"""
import os
import plistlib
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
PLIST = os.path.join(ROOT, "hubs", "launchd", "ai.lrm.featurequeue.plist")
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
import feature_queue  # noqa: E402


class PlistTest(unittest.TestCase):
    def setUp(self):
        with open(PLIST, "rb") as f:
            self.p = plistlib.load(f)

    def test_label_and_args(self):
        self.assertEqual(self.p["Label"], "ai.lrm.featurequeue")
        self.assertEqual(self.p["ProgramArguments"], ["__PYTHON3__", "__HOME__/.config/lrm-hubs/feature_queue.py", "--once"])

    def test_interval_matches_policy(self):
        self.assertEqual(self.p["StartInterval"], feature_queue.INTERVAL_SEC)

    def test_log_path(self):
        self.assertTrue(self.p["StandardOutPath"].endswith("/feature-queue.log"))
        self.assertEqual(self.p["StandardOutPath"], self.p["StandardErrorPath"])


if __name__ == "__main__":
    unittest.main()
