"""Claude·Codex 진입점이 같은 지식 색인을 가리키고 Codex 상한 안인지 확인."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INDEX = "~/.claude/knowledge/README.md"
CODEX_MAX = 32 * 1024  # Codex project_doc_max_bytes 기본값


class EntrypointTest(unittest.TestCase):
    def read(self, p):
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return f.read()

    def test_둘_다_같은_색인을_가리킴(self):
        self.assertIn(INDEX, self.read("claude/CLAUDE.md"))
        self.assertIn(INDEX, self.read("codex/AGENTS.tail.md"))

    def test_Codex_AGENTS_는_상한_안(self):
        size = len((self.read("claude/CLAUDE.md") + "\n" + self.read("codex/AGENTS.tail.md")).encode())
        self.assertLess(size, CODEX_MAX)

    def test_설치_표에_지식_폴더_링크(self):
        self.assertIn("knowledge\t.claude/knowledge\tlink", self.read("links.tsv"))


if __name__ == "__main__":
    unittest.main()
