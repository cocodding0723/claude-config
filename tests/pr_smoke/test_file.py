#!/usr/bin/env python3
"""pr_smoke_file 시험: off·dry·on, 라벨(no-auto)·상위 에픽 아닌 표 값 전달, 증상 변환, 큐 줄 형식(qa_fix 가 읽는 키), 재실행 중복 없음, 발급 실패 기록."""
import json
import os
import unittest

import helpers
import pr_smoke_core as core
import pr_smoke_file as pfile
import qa_fix


class FakeJira:
    def __init__(self, fail=False):
        self.created, self.attached, self.fail = [], [], fail

    def create(self, title, description, priority, labels=None):
        if self.fail:
            raise ConnectionError("x")
        self.created.append({"title": title, "description": description, "priority": priority, "labels": labels})
        return f"LRM-{900 + len(self.created)}"

    def attach(self, key, name, data):
        self.attached.append((key, name))


def fail_verdict(pr=7, kinds=("crash",), area="매점"):
    dev = {"device": "S24", "verdict": "fail", "kinds": list(kinds), "why": ["튕김(2026-12-09 23:10:05)"], "excerpt": ["E/AndroidRuntime: x"],
           "files": {"video": "video.mp4"}, "seed": pr, "route": "explore", "started": "2026-12-09 23:10:00"}
    ok = {"device": "A42", "verdict": "pass", "kinds": [], "why": [], "excerpt": [], "files": {}}
    return {"pr": pr, "title": "매점 칸", "url": "https://example.invalid/pull/7", "area": area, "entry": "shop", "route": "explore",
            "verdict": "fail", "devices": [dev, ok], "items": []}


class File(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.day = "2026-12-09"
        self.path = core.day_dir(self.root, self.day)
        passed = dict(fail_verdict(8), verdict="pass")
        core.write_json(os.path.join(self.path, "verdicts.json"), {"day": self.day, "verdicts": [fail_verdict(), passed]})

    def queue(self):
        try:
            with open(os.path.join(self.root, "qa", qa_fix.QUEUE)) as f:
                return [json.loads(ln) for ln in f]
        except OSError:
            return []

    def test_off_does_nothing(self):
        res = pfile.run(self.root, self.day, core.OFF, FakeJira())
        self.assertEqual(res["filed"], [])
        self.assertFalse(os.path.exists(os.path.join(self.path, "filed.json")))

    def test_dry_records_without_issue_or_queue(self):
        jira = FakeJira()
        res = pfile.run(self.root, self.day, core.DRY, jira)
        self.assertEqual(res["filed"], [{"pr": 7, "key": None, "state": "would_file", "queued": None}])
        self.assertEqual(jira.created, [])
        self.assertEqual(self.queue(), [])

    def test_on_files_with_labels_and_queues(self):
        jira = FakeJira()
        res = pfile.run(self.root, self.day, core.ON, jira)
        self.assertEqual(res["filed"][0]["key"], "LRM-901")
        made = jira.created[0]
        self.assertEqual(made["labels"], ["pr-smoke", "no-auto"])
        self.assertIn("#7", made["title"])
        self.assertIn("monkey -p com.basakansoft.loverevolutionmaker.dev -s 7", made["description"])
        q = self.queue()
        self.assertEqual(len(q), 1)
        self.assertEqual((q[0]["key"], q[0]["symptoms"], q[0]["area"], q[0]["pr"]), ("LRM-901", ["crash"], "매점", 7))
        self.assertTrue(qa_fix.KEY_RE.match(q[0]["key"]))

    def test_rerun_does_not_refile(self):
        jira = FakeJira()
        pfile.run(self.root, self.day, core.ON, jira)
        pfile.run(self.root, self.day, core.ON, jira)
        self.assertEqual(len(jira.created), 1)
        self.assertEqual(len(self.queue()), 1)

    def test_dry_then_on_files(self):
        jira = FakeJira()
        pfile.run(self.root, self.day, core.DRY, jira)
        pfile.run(self.root, self.day, core.ON, jira)
        self.assertEqual(len(jira.created), 1)

    def test_issue_failure_recorded_and_retried(self):
        res = pfile.run(self.root, self.day, core.ON, FakeJira(fail=True))
        self.assertEqual(res["filed"][0]["state"], "issue_failed")
        self.assertEqual(self.queue(), [])
        jira = FakeJira()
        pfile.run(self.root, self.day, core.ON, jira)
        self.assertEqual(len(jira.created), 1)

    def test_symptom_mapping_for_anr_and_screen(self):
        pol = core.Policy(core.policy_path(self.root))
        syms, kinds = pfile.symptoms(pol, fail_verdict(kinds=("anr", "screen")))
        self.assertEqual(syms, ["freeze", "display"])

    def test_attach_only_small_compressed_clip(self):
        clip = os.path.join(self.path, "report", "videos", core.clip_name(7, "S24"))
        os.makedirs(os.path.dirname(clip))
        with open(clip, "wb") as f:
            f.write(b"0" * 1024)
        jira = FakeJira()
        pfile.run(self.root, self.day, core.ON, jira)
        self.assertEqual(jira.attached, [("LRM-901", "pr7-S24.mp4")])


if __name__ == "__main__":
    unittest.main()
