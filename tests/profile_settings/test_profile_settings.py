"""계정 프로필 설정 정본화(12-16 항목 776): 정본 + Orca 훅 + 덮어쓰기."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "claude", "hooks", "lib"))
import profile_settings as ps  # noqa: E402

CANON = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"command": "~/.claude/hooks/a.sh"}]}]}}
ORCA = {"command": "/x/.orca/agent-hooks/claude-hook.sh"}


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.prof = os.path.join(self.d, "p", "abcdef1234", "home")
        os.makedirs(self.prof)
        self.ov = os.path.join(self.d, "ov")
        self.canon = os.path.join(self.d, "canon.json")
        json.dump(CANON, open(self.canon, "w"))
        self.env = mock.patch.dict(os.environ, {"CLAUDE_PROFILES_DIR": os.path.join(self.d, "p"), "CLAUDE_CANON": self.canon,
                                                "PROFILE_OVERRIDES": self.ov})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, data):
        json.dump(data, open(os.path.join(self.prof, "settings.json"), "w"))

    def read(self):
        return json.load(open(os.path.join(self.prof, "settings.json")))

    def test_drift_detected_and_synced_keeping_orca_hook(self):
        self.write({"model": "sonnet", "hooks": {"Stop": [{"hooks": [ORCA]}]}})
        self.assertEqual(ps.check(quiet=True), 1)
        ps.sync(dry=False)
        got = self.read()
        self.assertEqual(got["model"], "opus")
        cmds = [h["command"] for g in got["hooks"]["Stop"] for h in g["hooks"]]
        self.assertIn(ORCA["command"], cmds)
        self.assertIn("~/.claude/hooks/a.sh", cmds)
        self.assertEqual(ps.check(quiet=True), 0)

    def test_keep_moves_field_to_override(self):
        self.write({"model": "sonnet", "tui": {"x": 1}, "hooks": CANON["hooks"]})
        self.assertEqual(ps.keep("abcdef12", ["tui"]), 0)
        ps.sync(dry=False)
        got = self.read()
        self.assertEqual(got["tui"], {"x": 1})
        self.assertEqual(got["model"], "opus")
        self.assertEqual(ps.keep("abcdef12", ["hooks"]), 2)

    def test_dry_run_writes_nothing(self):
        self.write({"model": "sonnet"})
        ps.sync(dry=True)
        self.assertEqual(self.read(), {"model": "sonnet"})


if __name__ == "__main__":
    unittest.main()
