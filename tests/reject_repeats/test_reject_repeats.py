"""reject_repeats.count: 같은 카드·같은 이유·창 안만 반복으로 셈"""
import importlib.util
import json
import os
import unittest

P = os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts", "reject_repeats.py")
spec = importlib.util.spec_from_file_location("rr", P)
rr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rr)


def rec(at, card="c1", cause="범위 밖 파일 1개: a", kind="merge_reject", source="board-merge-check"):
    return json.dumps({"at": f"2026-12-09T{at}+00:00", "kind": kind, "cause": cause, "source": source, "card": card})


class T(unittest.TestCase):
    def test_counts(self):
        lines = [rec("01:00:00"), rec("01:05:00"), rec("01:20:00"),  # 2번째만 반복(3번째는 15분 뒤)
                 rec("01:21:00", card="c2"), rec("01:21:30", cause="다름"),
                 rec("01:22:00", source="board-merge"), "깨진 줄"]
        r = rr.count(lines)
        self.assertEqual(r["rejects"], 5)
        self.assertEqual(r["repeats"], 1)

    def test_since(self):
        self.assertEqual(rr.count([rec("01:00:00"), rec("01:01:00")], since="2026-12-10")["rejects"], 0)


if __name__ == "__main__":
    unittest.main()
