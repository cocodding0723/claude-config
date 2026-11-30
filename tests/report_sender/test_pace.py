"""연속 게시 간격: 새 글 사이는 PACE_S 이상, 고쳐 쓰기는 기다리지 않음, 회차 예산은 넘기지 않음."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hubs", "scripts"))
import report_sender as rs  # noqa: E402


class PaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old = rs.PACE_S
        rs.PACE_S = 0.3
        rs._last_call[0] = 0.0

    def tearDown(self) -> None:
        rs.PACE_S = self.old

    def test_second_post_waits(self) -> None:
        far = time.monotonic() + 10
        rs.pace(far)
        t = time.monotonic()
        rs.pace(far)
        self.assertGreaterEqual(time.monotonic() - t, 0.25)

    def test_wait_capped_by_deadline(self) -> None:
        rs.pace(time.monotonic() + 10)
        t = time.monotonic()
        rs.pace(time.monotonic() + 0.05)
        self.assertLess(time.monotonic() - t, 0.2)


if __name__ == "__main__":
    unittest.main()
