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


if __name__ == "__main__":
    unittest.main()
