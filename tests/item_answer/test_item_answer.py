import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import item_answer as ia  # noqa: E402


def run(argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = ia.main(argv, **kw)
    return rc, out.getvalue(), err.getvalue()


class HubOf(unittest.TestCase):
    def test_cases(self):
        for title, hub in [("[feat-mailbox] 보상 — 결정", "feat-mailbox"), ("  [feat-a.b_c] x", "feat-a.b_c"),
                           ("[lrm-hub] x", ""), ("보상 [feat-x]", ""), ("", "")]:
            self.assertEqual(ia.hub_of(title), hub, title)


class NewTitle(unittest.TestCase):
    """12-07 쉬운 말 제목: 허브는 설명 참고 칸에서 찾고 옛 제목도 그대로 됨"""

    def test_hub_from_item_description(self):
        got = []
        desc = "참고\n- 허브: feat-mailbox\n- 주제: card:lrm-1"
        rc, _, _ = run(["send", "--title", "우편함: 보상 표 결정 필요", "--item", "241", "--text", "2번"],
                       deliver=lambda h, t: got.append(h) or ("sent", 1, [], 1), describe=lambda i: desc)
        self.assertEqual((rc, got), (0, ["feat-mailbox"]))

    def test_old_title_still_wins_without_lookup(self):
        got = []
        rc, _, _ = run(["send", "--title", "[feat-a] x", "--item", "1", "--text", "y"],
                       deliver=lambda h, t: got.append(h) or ("sent", 1, [], 1), describe=lambda i: self.fail("조회 안 함"))
        self.assertEqual(got, ["feat-a"])

    def test_no_marker_anywhere_exit_2(self):
        rc, _, _ = run(["send", "--title", "우편함: x", "--item", "1", "--text", "y"],
                       deliver=lambda h, t: self.fail("보내면 안 됨"), describe=lambda i: "참고\n- 허브: hook-approval")
        self.assertEqual(rc, 2)


class Send(unittest.TestCase):
    def test_sent_to_title_hub(self):
        got = []
        rc, out, _ = run(["send", "--title", "[feat-mailbox] 보상 — 결정", "--item", "241", "--decision", "D-0031", "--text", "2번\n으로"],
                         deliver=lambda h, t: got.append((h, t)) or ("sent", 1, [], 1))
        self.assertEqual(rc, 0)
        self.assertEqual(got, [("feat-mailbox", "사용자 답(봇 항목 #241, 결정 D-0031): 2번 으로")])
        self.assertIn("sent", out)

    def test_failed_and_blocked_exit_1(self):
        for st in ("failed", "blocked", "unknown"):
            rc, _, err = run(["send", "--hub", "feat-x", "--text", "ok"], deliver=lambda h, t, s=st: (s, 1, ["c"], 1))
            self.assertEqual(rc, 1, st)
            self.assertIn("직접 답하도록", err)

    def test_unknown_hub_exit_2_without_send(self):
        called = []
        for argv in (["send", "--title", "[lrm] x", "--text", "a"], ["send", "--hub", "feat-x", "--text", "  "]):
            rc, _, _ = run(argv, deliver=lambda h, t: called.append(1))
            self.assertEqual(rc, 2)
        self.assertEqual(called, [])

    def test_dry_run_does_not_send(self):
        rc, out, _ = run(["send", "--hub", "feat-x", "--text", "a", "--dry-run", "--json"], deliver=lambda h, t: 1 / 0)
        self.assertEqual(rc, 0)
        self.assertIn('"dry_run"', out)


class Terminal(unittest.TestCase):
    def test_from_output_full_id(self):
        out = "hub=/w/coord-feat-x-hub size=1M terminal=term_ab12-cd34 submitted=1"
        self.assertEqual(run(["terminal", "--hub", "feat-x", "--output", out], find=lambda: 1 / 0)[1].strip(), "term_ab12-cd34")

    def test_fallback_newest_full_id(self):
        terms = [{"handle": "term_old", "lastOutputAt": 1}, {"handle": "ab12", "lastOutputAt": 9}, {"handle": "term_new", "lastOutputAt": 5}]
        self.assertEqual(run(["terminal", "--hub", "feat-x"], find=lambda: terms)[1].strip(), "term_new")

    def test_none_exit_1(self):
        for found in (None, []):
            rc, out, _ = run(["terminal", "--hub", "feat-x"], find=lambda f=found: f)
            self.assertEqual((rc, out.strip()), (1, ""))



class NoDouble(unittest.TestCase):
    """12-10 #453: relay 가 이미 보낸 답은 손 전달이 또 보내지 않음"""

    def setUp(self):
        import json
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("LRM_HUB_DIR")
        os.environ["LRM_HUB_DIR"] = self.tmp.name
        with open(os.path.join(self.tmp.name, "item-relay.json"), "w") as f:
            json.dump({"sent": [{"item": "453", "text": "2번으로"}]}, f)

    def tearDown(self):
        os.environ.pop("LRM_HUB_DIR") if self.old is None else os.environ.update(LRM_HUB_DIR=self.old)
        self.tmp.cleanup()

    def test_skip_then_force(self):
        got = []
        dl = lambda h, t: got.append(t) or ("sent", 1, [], 1)  # noqa: E731
        rc, out, _ = run(["send", "--hub", "feat-a", "--item", "453", "--text", "2번으로"], deliver=dl)
        self.assertEqual((rc, got), (0, []))
        self.assertIn("이미 자동 전달됨", out)
        rc, _, _ = run(["send", "--hub", "feat-a", "--item", "453", "--text", "2번으로", "--force"], deliver=dl)
        self.assertEqual((rc, len(got)), (0, 1))


if __name__ == "__main__":
    unittest.main()
