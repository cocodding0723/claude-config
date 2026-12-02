"""코드 영향 분석(code_impact): 임시 git 저장소로 바뀐 타입·참조 종류·이름공간 오탐 제거·직렬화 GUID·시험 배지·캐시·겹치는 파일."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hubs", "scripts"))
import code_impact as ci  # noqa: E402

GUID = "0123456789abcdef0123456789abcdef"


def sh(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


def put(repo, path, text):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


class Impact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        r = cls.repo = cls.tmp.name
        sh(r, "init", "-q", "-b", "dev")
        put(r, "Assets/Game/Game.asmdef", '{"name": "Game.Core"}')
        put(r, "Assets/Game/Mail/Mail.cs", "namespace Game.Mail\n{\n    public class Mail { }\n}\n")
        put(r, "Assets/Game/Mail/Mail.cs.meta", f"fileFormatVersion: 2\nguid: {GUID}\n")
        put(r, "Assets/Game/Box/Box.cs", "using Game.Mail;\nnamespace Game.Box\n{\n    public class Box\n    {\n        void Run() { var m = new Mail(); }\n    }\n}\n")
        put(r, "Assets/Game/Box/Scope.cs", "using Game.Mail;\nnamespace Game.Box\n{\n    public class Scope { void C(B b) { b.Register<Mail>(Lifetime.Scoped); } }\n}\n")
        put(r, "Assets/Other/Fake.cs", "namespace Other\n{\n    public class Fake { Mail m; }\n}\n")  # 다른 이름공간의 같은 이름: 오탐
        put(r, "Assets/Tests/MailTests.cs", "using Game.Mail;\nnamespace T\n{\n    class MailTests { Mail m; }\n}\n")
        put(r, "Assets/UI/MailView.prefab", f"m_Script: {{fileID: 11500000, guid: {GUID}, type: 3}}\n")
        sh(r, "add", "-A")
        sh(r, "commit", "-qm", "base")
        sh(r, "checkout", "-qb", "feat")
        put(r, "Assets/Game/Mail/Mail.cs", "namespace Game.Mail\n{\n    public class Mail { public int Count; }\n}\n")
        sh(r, "commit", "-qam", "우편 개수 추가")
        sh(r, "checkout", "-qb", "other", "dev")
        put(r, "Assets/Game/Mail/Mail.cs", "namespace Game.Mail\n{\n    public class Mail { public int Other; }\n}\n")
        sh(r, "commit", "-qam", "다른 기능")
        cls.res = ci.analyze(r, "dev", "feat")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def node(self, nid):
        return next(n for n in self.res["nodes"] if n["id"] == nid)

    def test_changed_type_and_assembly(self):
        mail = self.node("Mail")
        self.assertEqual((mail["level"], mail["asm"]), (0, "Game.Core"))
        self.assertTrue(mail["tested"], "Tests 폴더의 참조가 시험 배지")

    def test_edges_by_kind_and_namespace_filter(self):
        kinds = {(e["from"], e["kind"]) for e in self.res["edges"] if e["to"] == "Mail"}
        self.assertIn(("Box", "call"), kinds)
        self.assertIn(("Scope", "di"), kinds)
        self.assertNotIn("Fake", {e["from"] for e in self.res["edges"]}, "using 없는 다른 이름공간은 뺌")
        self.assertTrue(any(r.startswith("Assets/Game/Box/Box.cs:6") for r in self.node("Mail")["refs"]), "참조 줄 파일:줄")

    def test_serialized_guid_and_risks(self):
        self.assertIn({"from": "Assets/UI/MailView.prefab", "to": "Mail", "kind": "guid"}, self.res["edges"])
        self.assertTrue(any("직렬화" in r for r in ci.risks(self.res)))
        self.assertTrue(any("시험이 없다" in r for r in ci.risks(self.res)), "시험 없는 1단계 영향(Box·Scope)")

    def test_cache_overlap_hunks(self):
        with tempfile.TemporaryDirectory() as cache:
            a = ci.cached(self.repo, "dev", "feat", 1, cache)
            self.assertEqual(len(os.listdir(cache)), 1)
            self.assertEqual(ci.cached(self.repo, "dev", "feat", 1, cache), a)
        self.assertEqual(ci.overlaps(self.repo, "dev", self.res["files"], ["other"]), {"other": ["Assets/Game/Mail/Mail.cs"]})
        hk = ci.hunks(self.repo, self.res["base"], self.res["head"], "Assets/Game/Mail/Mail.cs")
        self.assertIn(("+", "    public class Mail { public int Count; }"), hk[0]["after"])
        self.assertEqual(ci.last_subject(self.repo, self.res["base"], self.res["head"], "Assets/Game/Mail/Mail.cs"), "우편 개수 추가")
        with self.assertRaises(LookupError):
            ci.analyze(self.repo, "dev", "없는-브랜치")


if __name__ == "__main__":
    unittest.main()
