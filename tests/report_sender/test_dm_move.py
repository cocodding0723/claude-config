"""옛 DM 주제 스레드를 채널 표의 채널로 옮기는 시험. 가짜 전송 스크립트만 씀."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "hubs", "scripts")
FAKE = os.path.join(HERE, "fake_notify.py")
OLD = "1690000000.000001"
WORK = "C0WORKCHAN1"


class DmMoveTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = self.p = lambda n: os.path.join(self.dir.name, n)  # noqa: E731
        with open(p("channels.json"), "w") as f:
            json.dump({"channels": {"work": WORK}, "kinds": {"progress": "work"}, "default": "work"}, f)
        with open(p("channel"), "w") as f:
            f.write(WORK)
        self.env = {**os.environ, "LRM_HUB_DIR": self.dir.name, "LRM_REPORT_OUTBOX": p("box.jsonl"), "LRM_REPORT_STATE": p("state.json"),
                    "LRM_REPORT_NOTIFY": FAKE, "LRM_LEDGER": p("ledger.tsv"), "LRM_LEDGER_STATE": p("sync.json"),
                    "LRM_REPORT_SENT": p("sent.jsonl"), "LRM_REPORT_LOG": p("log.txt"), "LRM_CHANNELS": p("channels.json"),
                    "FAKE_DIR": self.dir.name}

    def state(self, topics):
        with open(self.p("state.json"), "w") as f:
            json.dump({"topics": topics, "reports": {}, "warned": {}, "bad": {}, "card_warn": {}, "boards": {}}, f)

    def send(self, text="진행 보고", ok=True):
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "hub_report.py"), "add", "--hub", "x-hub", "--task", "없음",
                            "--kind", "info", "--text", text], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "report_sender.py"), "--once"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        with open(self.p("state.json")) as f:
            return json.load(f)["topics"]

    def test_dm_topic_reopens_in_channel(self):
        self.state({"hub:x-hub": {"ts": OLD, "channel": "D0OLDDM01"}})
        topics = self.send()
        self.assertEqual(topics["hub:x-hub"]["channel"], WORK)
        self.assertNotEqual(topics["hub:x-hub"]["ts"], OLD)
        with open(self.p("calls.jsonl")) as f:
            calls = [json.loads(ln)["args"] for ln in f]
        self.assertNotIn(OLD, json.dumps(calls), "옛 DM 스레드에 답글을 달면 안 됨")

    def test_shared_topics_follow_new_parent(self):
        self.state({"card:lrm-a1": {"ts": OLD, "channel": "D0OLDDM01"},
                    "hub:x-hub": {"ts": OLD, "channel": "D0OLDDM01", "shared": "lrm-a1"},
                    "card:lrm-a1.2": {"ts": OLD, "channel": "D0OLDDM01", "shared": "lrm-a1"}})
        topics = self.send()
        new = topics["card:lrm-a1"]["ts"]
        self.assertNotEqual(new, OLD)
        self.assertEqual({t["ts"] for t in topics.values()}, {new})
        self.assertEqual({t["channel"] for t in topics.values()}, {WORK})

    def test_channel_topic_untouched(self):
        self.state({"hub:x-hub": {"ts": OLD, "channel": WORK}})
        self.assertEqual(self.send()["hub:x-hub"]["ts"], OLD)

    def test_send_failure_keeps_old_topic(self):
        self.state({"hub:x-hub": {"ts": OLD, "channel": "D0OLDDM01"}})
        open(self.p("fail.all"), "w").write("1")
        self.assertEqual(self.send(ok=False)["hub:x-hub"], {"ts": OLD, "channel": "D0OLDDM01"})


if __name__ == "__main__":
    unittest.main()
