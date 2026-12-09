"""봇 항목 페이지 모음 시험. 가짜 orca 로 events 120개(50씩 3페이지), owner 승인은 마지막 페이지."""
import os
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claude", "hooks", "lib"))
import approval_request as areq  # noqa: E402
import bot_merge  # noqa: E402
import orca_item  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
after = a[a.index("--after") + 1] if "--after" in a else None
ev = [{"id": f"e{i}", "kind": "commented", "actor": {"kind": "bot", "botId": "b1"}, "data": {"text": "진행 중"}} for i in range(119)]
ev.append({"id": "e119", "kind": "commented", "actor": {"kind": "owner"}, "data": {"text": "병합"}})
start = 0 if after is None else int(after[1:]) + 1
page = ev[start:start + 50]
item = {"owner": {"botId": "b1"}, "title": "PR 병합 승인(#1712)", "description": None, "links": []}
cur = page[-1]["id"] if page else after
print(json.dumps({"result": {"item": item, "events": page, "nextCursor": cur}}))
'''


class PagesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.bin = os.path.join(self.dir, "orca")
        with open(self.bin, "w") as f:
            f.write(FAKE)
        os.chmod(self.bin, stat.S_IRWXU)

    def test_collects_all_pages(self):
        it = orca_item.show("453", orca=self.bin)
        self.assertEqual(len(it["events"]), 120)
        self.assertEqual(it["events"][-1]["id"], "e119")

    def test_owner_approval_on_last_page(self):
        old = os.environ["PATH"]
        os.environ["PATH"] = self.dir + os.pathsep + old
        try:
            it = bot_merge.load("453")
        finally:
            os.environ["PATH"] = old
        self.assertTrue(bot_merge.owner_approved(it, "merge"))

    def test_approval_request_show_reads_last_page(self):
        os.environ["ORCA_BIN"] = self.bin
        try:
            it = areq._show("453")
        finally:
            del os.environ["ORCA_BIN"]
        self.assertEqual(it["events"][-1]["data"]["text"], "병합")

    def test_failure_is_none(self):
        self.assertIsNone(orca_item.show("1", orca=os.path.join(self.dir, "none")))


if __name__ == "__main__":
    unittest.main()
