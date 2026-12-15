"""work_rank.py 시험. 가짜 Jira 와 임시 캐시만 씀"""
import os
import sys
import tempfile
import unittest
import unittest.mock

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "hubs", "scripts"))
import work_rank as wr  # noqa: E402

ACTIVE = [{"state": "active", "startDate": "2026-12-15T01:00:00.000Z"}]


def issue(key, labels=(), kind="Task", sprint=None):
    return {"key": key, "fields": {"labels": list(labels), "issuetype": {"name": kind}, wr.SPRINT_FIELD: sprint}}


class FakeJira:
    def __init__(self, issues=None, fail=False):
        self.issues, self.fail, self.calls = issues or [], fail, 0

    def search(self, jql, fields, expand="", limit=100):
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return self.issues


class RankTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.d.name, "c.json")

    def tearDown(self):
        self.d.cleanup()

    def test_issue_rank(self):
        self.assertEqual(wr.issue_rank(issue("LRM-1", ["우선"])), 1)
        self.assertEqual(wr.issue_rank(issue("LRM-1", kind="Bug"), dev_broken=True), 1)
        self.assertEqual(wr.issue_rank(issue("LRM-1", kind="Bug")), 3)
        self.assertEqual(wr.issue_rank(issue("LRM-2", sprint=ACTIVE)), 2)
        # 우선순위 칸은 보지 않음
        self.assertEqual(wr.issue_rank({"key": "LRM-3", "fields": {"priority": {"name": "Highest"}}}), 3)

    def test_refresh_and_rank_by_key(self):
        jira = FakeJira([issue("LRM-1", ["우선"]), issue("LRM-2", sprint=ACTIVE)])
        sp = os.path.join(self.d.name, "sprint-start")
        self.assertTrue(wr.refresh(jira, self.path, now=100, sprint_path=sp, broken=False))
        data = wr.load(self.path)
        self.assertEqual(data["sprint"], "20261215")
        with open(sp) as f:
            self.assertEqual(f.read().strip(), "20261215")
        self.assertEqual(wr.rank("/ws/sprint-20261215/fix-lrm-1-boot", data), 1)
        self.assertEqual(wr.rank("refactor/LRM-2-x", data), 2)
        self.assertEqual(wr.rank("refactor/LRM-9-x", {"ranks": {"LRM-9": 3}}), 4)
        self.assertEqual(wr.rank("feat_LRM-1_boot", data), 1)
        self.assertEqual(wr.rank("XLRM-1 LRM-12", data), 0)

    def test_sprint_start_local_date(self):
        os.environ["TZ"] = "Asia/Seoul"
        import time
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(os.environ.pop, "TZ")
        sp = [{"state": "active", "startDate": "2026-12-14T23:00:00.000Z"}]
        self.assertEqual(wr.sprint_start([issue("LRM-1", sprint=sp)]), "20261215")

    def test_jira_down_keeps_last(self):
        wr.refresh(FakeJira([issue("LRM-2", sprint=ACTIVE)]), self.path, now=100, sprint_path=os.path.join(self.d.name, "s"), broken=False)
        self.assertFalse(wr.refresh(FakeJira(fail=True), self.path, now=200))
        data = wr.load(self.path)
        self.assertEqual(data["ranks"], {"LRM-2": 2})
        self.assertEqual(data["tried"], 200)

    def test_cached_skips_when_locked(self):
        import fcntl
        fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(os.close, fd)
        with unittest.mock.patch.object(wr, "refresh") as r:
            self.assertEqual(wr.cached(self.path, now=1e9), {"ranks": {}})
            r.assert_not_called()

    def test_dev_broken_fix_branch_first(self):
        data = {"ranks": {"LRM-4": 2}, "dev_broken": True}
        self.assertEqual(wr.rank("fix/compile-error", data, fallback=False), 1)
        self.assertEqual(wr.rank("feat/LRM-4-x", data), 2)
        self.assertEqual(wr.rank("fix/compile-error", {"ranks": {}}), 3)

    def test_dev_broken_signal(self):
        class R:
            def __init__(self, out):
                self.stdout = out
        self.assertTrue(wr.dev_broken(lambda *a, **k: R('[{"conclusion":"failure"}]')))
        self.assertFalse(wr.dev_broken(lambda *a, **k: R('[{"conclusion":"success"}]')))
        self.assertFalse(wr.dev_broken(lambda *a, **k: R("not json")))

    def test_branch_fallback(self):
        data = {"ranks": {}}
        self.assertEqual(wr.rank("/ws/x refactor/LRM-9-old", data), 4)
        self.assertEqual(wr.rank("/ws/x chore/ci-cache", data), 3)
        self.assertEqual(wr.rank("memprobe", data), 0)
        self.assertEqual(wr.rank("/ws/x refactor/LRM-9-old", data, fallback=False), 0)

    def test_live_hotfix_first(self):
        data = {"ranks": {"LRM-5": 3}}
        self.assertEqual(wr.rank("hotfix/LRM-5-crash", data, stage_of=lambda: "live"), 1)
        self.assertEqual(wr.rank("hotfix/LRM-5-crash", data, stage_of=lambda: "dev"), 3)

    def test_stage_table(self):
        p = os.path.join(self.d.name, "s.tsv")
        with open(p, "w") as f:
            f.write("#project\tstage\nlrm\tlive\n")
        self.assertEqual(wr.stage("lrm", p), "live")
        self.assertEqual(wr.stage("other", p), "dev")
        self.assertEqual(wr.stage("lrm"), "dev")  # 저장소 표


class OverrideGuardTest(unittest.TestCase):
    def test_bot_cannot_issue_override_label(self):
        import qa_jira
        self.assertEqual(qa_jira.OVERRIDE_LABEL, wr.OVERRIDE_LABEL)
        j = qa_jira.Jira({"base": "x", "project": "LRM", "issue_type": "작업"}, "a", "b", opener=lambda *a, **k: 1 / 0)
        with self.assertRaises(qa_jira.JiraError):
            j.create("t", "d", "Medium", labels=[wr.OVERRIDE_LABEL])


if __name__ == "__main__":
    unittest.main()
