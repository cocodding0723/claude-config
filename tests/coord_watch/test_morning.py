"""coord_watch morning: 깨울 장치 판정과 대상 목록 시험."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("LRM_HUB_DIR", tempfile.mkdtemp(prefix="cc-coordmorning-"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts"))
import coord_watch as cw  # noqa: E402

NOW = 1_795_600_000.0


def tx(rows):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(r) for r in rows))
    f.close()
    return f.name


def call(cmd):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}


USER = {"type": "user", "message": {"content": "진행"}}


class Waker(unittest.TestCase):
    def test_watch_pr_after_input(self):
        self.assertTrue(cw.waker_in(tx([USER, call("orca automations watch-pr o/r#1 --bot b")])))

    def test_new_input_resets(self):
        self.assertFalse(cw.waker_in(tx([call("orca automations watch-pr o/r#1"), USER, call("ls")])))

    def test_automation_names_epic(self):
        e = {"id": "t-e", "title": "[LRM-9] x", "labels": []}
        with mock.patch.object(cw.board_said, "transcripts", return_value=[]):
            self.assertTrue(cw.has_waker(e, "/ws", cw.Seen(1, 1, False), ["LRM-9 CI 리마인더"], {}))
            self.assertFalse(cw.has_waker(e, "/ws", cw.Seen(1, 1, False), ["다른 일"], {}))


class Morning(unittest.TestCase):
    def run_once(self, mins, autos):
        e = {"id": "t-e", "title": "[LRM-9] x", "status": "open", "labels": ["stage:build"]}
        ws = tempfile.mkdtemp()
        with mock.patch.object(cw, "open_epics", return_value=[e]), mock.patch.object(cw, "automation_keys", return_value=autos), \
                mock.patch.object(cw, "live_status", return_value={}), mock.patch.object(cw.flow, "coordinator_ws", return_value=ws), \
                mock.patch.object(cw.flow, "feature_hub", return_value="feat-x"), \
                mock.patch.object(cw, "seen_of", return_value=cw.Seen(NOW - mins * 60, 0, False)), \
                mock.patch.object(cw.board_said, "transcripts", return_value=[]), \
                mock.patch.object(cw.card_actions, "ws_terminals", return_value=[{"handle": "term_full-id"}]), \
                mock.patch.object(cw.card_actions, "deliver_ws", return_value=("sent",)) as d:
            return cw.morning(120, False, NOW), d

    def test_idle_without_waker_resumes_by_full_handle(self):
        (rc, res), d = self.run_once(300, [])
        self.assertEqual((rc, res["rows"][0]["terminal"], res["rows"][0]["sent"]), (0, "term_full-id", "sent"))
        self.assertEqual(d.call_args.kwargs["only"], {"term_full-id"})

    def test_recent_or_waiting_skipped(self):
        self.assertEqual(self.run_once(60, [])[0][1]["rows"], [])
        self.assertEqual(self.run_once(300, ["feat-x watch"])[0][1]["rows"], [])


if __name__ == "__main__":
    unittest.main()
