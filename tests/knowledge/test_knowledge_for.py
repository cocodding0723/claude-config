"""knowledge_for.py 시험. 작업판 대신 --labels 와 가짜 bd 를 씀."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KDIR = os.path.join(ROOT, "knowledge")
CLI = os.path.join(KDIR, "bin", "knowledge-for")
sys.path.insert(0, os.path.join(KDIR, "bin"))
import knowledge_for as kf  # noqa: E402


def run(*args, env=None):
    e = dict(os.environ, KNOWLEDGE_HOME="/K", **(env or {}))
    return subprocess.run([CLI, *args], capture_output=True, text=True, env=e)


class KnowledgeForTest(unittest.TestCase):
    def test_label_로_주제와_경로(self):
        r = run("--labels", "stage:build,file:Assets/Game/SceneView/Main/Foo.cs,project:lrm", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertIn("design-code/mvp", res["topics"])
        self.assertIn("tools/unity", res["topics"])
        self.assertIn("tools/jira", res["topics"])
        self.assertIn("/K/design-code/mvp.md", res["paths"])
        self.assertEqual(res["paths"][0], "/K/README.md")
        self.assertEqual(len(res["paths"]), len(set(res["paths"])))

    def test_경로만_출력하고_본문은_없음(self):
        r = run("--labels", "stage:design")
        for line in r.stdout.strip().split("\n"):
            self.assertTrue(line.startswith("/K/"), line)

    def test_파일_접두는_대소문자_무시(self):
        self.assertIn("tools/gsheet", kf.match_topics(["file:tools/Game-Data/x.json"], kf.read_tsv(os.path.join(KDIR, "card-map.tsv"), 3)))

    def test_표의_주제는_모두_topics_에_있음(self):
        topics = {r[0] for r in kf.read_tsv(os.path.join(KDIR, "topics.tsv"), 1)}
        for kind, _, ts in kf.read_tsv(os.path.join(KDIR, "card-map.tsv"), 3):
            for t in ts.split(","):
                self.assertIn(t, topics, f"{kind}: {t}")
        for t, files in ((r[0], r[1]) for r in kf.read_tsv(os.path.join(KDIR, "topics.tsv"), 2)):
            for f in files.split(","):
                if not f.startswith("visual-design/feedback"):
                    self.assertTrue(os.path.exists(os.path.join(KDIR, f)), f"{t}: {f}")

    def test_카드_조회_가짜_bd(self):
        d = tempfile.mkdtemp()
        bd = os.path.join(d, "bd")
        with open(bd, "w") as f:
            f.write('#!/bin/sh\n[ "$2" = ok ] && echo \'[{"labels":["stage:verify"]}]\' && exit 0\necho "no issue" >&2; exit 1\n')
        os.chmod(bd, 0o755)
        r = run("ok", "--json", env={"BOARD_BD": bd, "BOARD_DIR": d})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("tools/unity", json.loads(r.stdout)["topics"])
        r = run("missing", env={"BOARD_BD": bd, "BOARD_DIR": d})
        self.assertEqual(r.returncode, 3)
        self.assertIn("조회 실패", r.stderr)

    def test_인자_없으면_종료2(self):
        self.assertEqual(run().returncode, 2)


if __name__ == "__main__":
    unittest.main()
