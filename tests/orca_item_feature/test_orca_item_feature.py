"""기능 허브 항목 묶음 시험: 주제(기능당 하나)·닫힌 기능 항목 처리. orca 호출은 가짜 함수로 바꿈."""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hubs", "scripts"))
import orca_item as oi  # noqa: E402


def rep(kind="info", hub="feat-mail", **kw):
    return {"kind": kind, "hub": hub, "text": "작업 진행", **kw}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        env = mock.patch.dict(os.environ, {"LRM_HUB_DIR": self.dir.name})
        env.start()
        self.addCleanup(env.stop)
        self.added, self.comments, self.status = [], [], {}

        def add(title, description="", stream="main"):
            self.added.append(title)
            return f"N{len(self.added)}"

        for name, fn in {"add": add, "comment": lambda iid, text, files=(): self.comments.append((iid, text)),
                         "status_of": lambda iid: self.status.get(iid, "in-progress"),
                         "run": lambda args: {}, "mobile_view": lambda r: ([], r["text"]),
                         "plain_title": lambda r, first: first}.items():
            p = mock.patch.object(oi, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def put(self, topic, iid):
        with oi._locked_map("main") as m:
            m[topic] = iid

    def topics(self):
        with oi._locked_map("main") as m:
            return dict(m)


class TopicTest(Base):
    def test_feature_hub_one_topic_per_feature(self):
        self.assertEqual(oi.topic_of(rep(card="lrm-1.2")), "hub:feat-mail")
        self.assertEqual(oi.topic_of(rep(task="t9")), "hub:feat-mail")
        self.assertEqual(oi.topic_of(rep(topic="approval:D-1")), "approval:D-1")
        self.assertEqual(oi.topic_of(rep(hub="ops", card="lrm-1")), "card:lrm-1")

    def test_reports_share_one_item_old_card_items_kept(self):
        self.put("card:lrm-1.2", "OLD")
        oi.deliver(rep(card="lrm-1.2"))
        oi.deliver(rep(task="t9"))
        self.assertEqual(len(self.added), 1)
        self.assertEqual(self.topics(), {"card:lrm-1.2": "OLD", "hub:feat-mail": "N1"})

    def test_close_feature_closes_hub_item(self):
        self.put("hub:feat-mail", "H")
        self.put("card:lrm-1.2", "C")
        self.assertEqual(oi.close_feature("lrm-1", "main", "feat-mail"), 2)


class ClosedTest(Base):
    def test_report_after_close_feature_comments_closed_item(self):
        self.put("hub:feat-mail", "H")
        oi.close_feature("lrm-1", "main", "feat-mail")
        self.status["H"] = "done"
        self.assertEqual(oi.deliver(rep(card="lrm-1.3")), "H")
        self.assertEqual(self.added, [])
        self.assertEqual(self.comments[-1][0], "H")

    def test_closed_item_error_falls_back_to_comment(self):
        self.put("hub:feat-mail", "H")
        self.status["H"] = "done"
        with mock.patch.object(oi, "_deliver", side_effect=oi.ItemError("closed")):
            self.assertEqual(oi.deliver(rep()), "H")
        self.assertEqual(self.added, [])

    def test_decide_on_closed_feature_opens_new_item(self):
        self.put("hub:feat-mail", "H")
        self.status["H"] = "done"
        with mock.patch.object(oi, "_deliver", lambda r, stream: oi.ensure(oi.topic_of(r), "결정", stream)):
            self.assertEqual(oi.deliver(rep(kind="decide")), "N1")


if __name__ == "__main__":
    unittest.main()
