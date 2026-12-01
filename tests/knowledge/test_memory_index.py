"""memory_index.py 시험. 임시 메모리 폴더만 씀."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "knowledge", "bin", "memory_index.py")


def mem(d, name, desc, typ="feedback"):
    with open(os.path.join(d, name + ".md"), "w", encoding="utf-8") as f:
        f.write(f'---\nname: {name}\ndescription: "{desc}"\nmetadata:\n  type: {typ}\n---\n본문\n')


class MemoryIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "main", "Repo")
        os.makedirs(self.repo)
        key = "".join(c if c.isalnum() and c.isascii() else "-" for c in os.path.realpath(self.repo))
        self.mdir = os.path.join(self.tmp, "proj", key, "memory")
        os.makedirs(self.mdir)
        mem(self.mdir, "sheet-write-whole-rows", "시트에 쓸 때 행 전체")
        mem(self.mdir, "orca-worker-rule", "워커 작업 공간 규칙", "project")
        mem(self.mdir, "misc-thing", "아무 주제 아님 xyz")
        open(os.path.join(self.mdir, "MEMORY.md"), "w").write("# idx\n")
        self.out = os.path.join(self.tmp, "out.md")

    def run_cli(self, *extra):
        return subprocess.run([sys.executable, SCRIPT, "--repo", self.repo, "--projects", os.path.join(self.tmp, "proj"), "--out", self.out, *extra],
                              capture_output=True, text=True)

    def test_분류와_미분류(self):
        r = self.run_cli("--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["counts"]["tools/gsheet"], 1)
        self.assertEqual(res["counts"]["tools/orca"], 1)
        self.assertEqual(res["counts"]["미분류"], 1)

    def test_원본은_링크로만(self):
        self.run_cli()
        text = open(self.out, encoding="utf-8").read()
        self.assertIn(os.path.join(self.mdir, "sheet-write-whole-rows.md"), text)
        self.assertNotIn("본문", text)
        self.assertNotIn("MEMORY", text.split("\n", 1)[1].replace("메모리", ""))

    def test_메모리_폴더_없으면_종료2(self):
        r = subprocess.run([sys.executable, SCRIPT, "--repo", "/nope", "--projects", os.path.join(self.tmp, "proj"), "--out", self.out],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("메모리 폴더 없음", r.stderr)


if __name__ == "__main__":
    unittest.main()
